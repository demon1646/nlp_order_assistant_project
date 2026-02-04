from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from typing import List, Optional

from app.database import get_db
from app.auth.router import get_current_admin
from app.models import Category, ActivityLog
from pydantic import BaseModel

router = APIRouter(prefix="/categories", tags=["categories"])


# Pydantic модели
class CategoryCreate(BaseModel):
    name: str
    description: Optional[str] = None
    parent_id: Optional[int] = None


class CategoryUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    parent_id: Optional[int] = None
    is_active: Optional[bool] = None


class CategoryResponse(BaseModel):
    id: int
    name: str
    description: Optional[str]
    parent_id: Optional[int]
    is_active: bool

    class Config:
        from_attributes = True


class CategoryWithProducts(CategoryResponse):
    products_count: int
    subcategories: List['CategoryResponse'] = []


# Эндпоинты
@router.get("/", response_model=List[CategoryResponse])
async def get_categories(
        active_only: bool = True,
        include_products_count: bool = False,
        db: Session = Depends(get_db)
):
    """Получить список категорий"""
    query = db.query(Category)

    if active_only:
        query = query.filter(Category.is_active == True)

    categories = query.order_by(Category.name).all()

    if include_products_count:
        result = []
        for cat in categories:
            cat_dict = CategoryResponse.from_orm(cat).dict()
            cat_dict['products_count'] = len(cat.products)
            cat_dict['subcategories'] = [
                CategoryResponse.from_orm(sub).dict()
                for sub in cat.subcategories
                if not active_only or sub.is_active
            ]
            result.append(cat_dict)
        return result

    return categories


@router.get("/{category_id}", response_model=CategoryWithProducts)
async def get_category(category_id: int, db: Session = Depends(get_db)):
    """Получить информацию о категории"""
    category = db.query(Category).filter(Category.id == category_id).first()
    if not category:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Category not found"
        )

    # Получаем количество товаров
    products_count = len(category.products)

    # Получаем подкатегории
    subcategories = [
        CategoryResponse.from_orm(sub).dict()
        for sub in category.subcategories
        if sub.is_active
    ]

    return {
        **CategoryResponse.from_orm(category).dict(),
        "products_count": products_count,
        "subcategories": subcategories
    }


@router.post("/", response_model=CategoryResponse)
async def create_category(
        category_data: CategoryCreate,
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Создать новую категорию (только для админов)"""
    # Проверяем родительскую категорию если указана
    if category_data.parent_id:
        parent = db.query(Category).filter(Category.id == category_data.parent_id).first()
        if not parent:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Parent category not found"
            )

    # Проверяем уникальность имени в рамках родительской категории
    existing = db.query(Category).filter(
        Category.name == category_data.name,
        Category.parent_id == category_data.parent_id
    ).first()

    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Category with this name already exists"
        )

    category = Category(
        name=category_data.name,
        description=category_data.description,
        parent_id=category_data.parent_id
    )

    db.add(category)
    db.commit()
    db.refresh(category)

    # Логируем создание
    log = ActivityLog(
        user_id=admin.id,
        action="category_created",
        details={"category_id": category.id, "category_name": category.name}
    )
    db.add(log)
    db.commit()

    return category


@router.put("/{category_id}", response_model=CategoryResponse)
async def update_category(
        category_id: int,
        category_data: CategoryUpdate,
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Обновить категорию (только для админов)"""
    category = db.query(Category).filter(Category.id == category_id).first()
    if not category:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Category not found"
        )

    # Проверяем чтобы категория не стала родителем самой себе
    if category_data.parent_id == category.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Category cannot be parent of itself"
        )

    # Проверяем родительскую категорию если указана
    if category_data.parent_id:
        parent = db.query(Category).filter(Category.id == category_data.parent_id).first()
        if not parent:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Parent category not found"
            )

    # Обновляем поля
    update_data = category_data.dict(exclude_unset=True)
    for field, value in update_data.items():
        setattr(category, field, value)

    db.commit()
    db.refresh(category)

    # Логируем обновление
    log = ActivityLog(
        user_id=admin.id,
        action="category_updated",
        details={"category_id": category.id}
    )
    db.add(log)
    db.commit()

    return category


@router.delete("/{category_id}")
async def delete_category(
        category_id: int,
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Удалить категорию (только для админов)"""
    category = db.query(Category).filter(Category.id == category_id).first()
    if not category:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Category not found"
        )

    # Проверяем есть ли товары в категории
    if category.products:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete category with products"
        )

    # Проверяем есть ли подкатегории
    if category.subcategories:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete category with subcategories"
        )

    # Логируем удаление
    log = ActivityLog(
        user_id=admin.id,
        action="category_deleted",
        details={"category_id": category.id, "category_name": category.name}
    )
    db.add(log)

    db.delete(category)
    db.commit()

    return {"message": "Category deleted successfully"}