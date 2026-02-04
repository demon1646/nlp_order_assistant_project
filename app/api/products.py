from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File, Form
from sqlalchemy.orm import Session
from typing import List, Optional
import os
import uuid
from PIL import Image
import io

from app.database import get_db
from app.auth.router import get_current_user, get_current_admin
from app.models import Product, Category, ActivityLog
from app.core.embeddings import EmbeddingService
from app.config import settings
from pydantic import BaseModel

router = APIRouter(prefix="/products", tags=["products"])
embedding_service = EmbeddingService()


# Pydantic модели
class ProductCreate(BaseModel):
    name: str
    description: Optional[str] = None
    price: float
    category_id: Optional[int] = None
    sku: Optional[str] = None
    stock_quantity: int = 0
    weight: Optional[float] = None


class ProductUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    price: Optional[float] = None
    category_id: Optional[int] = None
    is_active: Optional[bool] = None
    in_stock: Optional[bool] = None
    stock_quantity: Optional[int] = None
    old_price: Optional[float] = None


class ProductResponse(BaseModel):
    id: int
    name: str
    description: Optional[str]
    price: float
    old_price: Optional[float]
    image_url: Optional[str]
    category_id: Optional[int]
    is_active: bool
    in_stock: bool
    stock_quantity: int
    sku: Optional[str]
    weight: Optional[float]

    class Config:
        from_attributes = True


# Вспомогательные функции
def save_product_image(file: UploadFile) -> Optional[str]:
    """Сохраняет изображение товара (упрощенная версия без Pillow)"""
    if not file.content_type.startswith('image/'):
        return None

    # Создаем уникальное имя файла
    import uuid
    ext = file.filename.split('.')[-1].lower() if '.' in file.filename else 'jpg'
    if ext not in ['jpg', 'jpeg', 'png', 'webp']:
        return None

    filename = f"{uuid.uuid4()}.{ext}"

    # Создаем папку если не существует
    from pathlib import Path
    upload_dir = Path(settings.UPLOAD_FOLDER)
    upload_dir.mkdir(parents=True, exist_ok=True)
    filepath = upload_dir / filename

    try:
        # Просто сохраняем файл без обработки
        with open(filepath, 'wb') as buffer:
            content = file.file.read()
            buffer.write(content)

        return f"/uploads/{filename}"
    except Exception as e:
        print(f"Error saving image: {e}")
        return None


def create_product_embedding(product: Product):
    """Создает эмбеддинг для товара"""
    # Собираем текст для эмбеддинга
    text_parts = []
    if product.name:
        text_parts.append(product.name)
    if product.description:
        text_parts.append(product.description)

    if text_parts:
        text = " ".join(text_parts)
        embedding = embedding_service.get_embedding(text)
        if embedding:
            product.embedding = embedding


# Эндпоинты
@router.get("/", response_model=List[ProductResponse])
async def get_products(
        category_id: Optional[int] = None,
        search: Optional[str] = None,
        min_price: Optional[float] = None,
        max_price: Optional[float] = None,
        in_stock: Optional[bool] = None,
        limit: int = 50,
        offset: int = 0,
        db: Session = Depends(get_db)
):
    """Получить список товаров с фильтрацией"""
    query = db.query(Product).filter(Product.is_active == True)

    if category_id:
        query = query.filter(Product.category_id == category_id)

    if search:
        query = query.filter(Product.name.ilike(f"%{search}%"))

    if min_price is not None:
        query = query.filter(Product.price >= min_price)

    if max_price is not None:
        query = query.filter(Product.price <= max_price)

    if in_stock is not None:
        query = query.filter(Product.in_stock == in_stock)

    products = query.order_by(Product.created_at.desc()).offset(offset).limit(limit).all()
    return products


@router.get("/{product_id}", response_model=ProductResponse)
async def get_product(product_id: int, db: Session = Depends(get_db)):
    """Получить информацию о товаре"""
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found"
        )
    return product


@router.post("/", response_model=ProductResponse)
async def create_product(
        name: str = Form(...),
        description: Optional[str] = Form(None),
        price: float = Form(...),
        category_id: Optional[int] = Form(None),
        sku: Optional[str] = Form(None),
        stock_quantity: int = Form(0),
        weight: Optional[float] = Form(None),
        image: Optional[UploadFile] = File(None),
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Создать новый товар (только для админов)"""
    # Проверяем SKU на уникальность
    if sku:
        existing = db.query(Product).filter(Product.sku == sku).first()
        if existing:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="SKU already exists"
            )

    # Сохраняем изображение если есть
    image_url = None
    if image:
        image_url = save_product_image(image)

    # Создаем товар
    product = Product(
        name=name,
        description=description,
        price=price,
        category_id=category_id,
        sku=sku,
        stock_quantity=stock_quantity,
        weight=weight,
        image_url=image_url,
        in_stock=stock_quantity > 0
    )

    # Создаем эмбеддинг
    create_product_embedding(product)

    db.add(product)
    db.commit()
    db.refresh(product)

    # Логируем создание
    log = ActivityLog(
        user_id=admin.id,
        action="product_created",
        details={"product_id": product.id, "product_name": product.name}
    )
    db.add(log)
    db.commit()

    return product


@router.put("/{product_id}", response_model=ProductResponse)
async def update_product(
        product_id: int,
        product_data: ProductUpdate,
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Обновить товар (только для админов)"""
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found"
        )

    # Обновляем поля
    update_data = product_data.dict(exclude_unset=True)
    for field, value in update_data.items():
        setattr(product, field, value)

    # Обновляем статус наличия если изменилось количество
    if product_data.stock_quantity is not None:
        product.in_stock = product_data.stock_quantity > 0

    # Обновляем эмбеддинг если изменилось название или описание
    if product_data.name or product_data.description:
        create_product_embedding(product)

    db.commit()
    db.refresh(product)

    # Логируем обновление
    log = ActivityLog(
        user_id=admin.id,
        action="product_updated",
        details={"product_id": product.id}
    )
    db.add(log)
    db.commit()

    return product


@router.delete("/{product_id}")
async def delete_product(
        product_id: int,
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Удалить товар (только для админов)"""
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found"
        )

    # Логируем удаление
    log = ActivityLog(
        user_id=admin.id,
        action="product_deleted",
        details={"product_id": product.id, "product_name": product.name}
    )
    db.add(log)

    db.delete(product)
    db.commit()

    return {"message": "Product deleted successfully"}


@router.post("/{product_id}/image")
async def upload_product_image(
        product_id: int,
        image: UploadFile = File(...),
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Загрузить изображение для товара"""
    product = db.query(Product).filter(Product.id == product_id).first()
    if not product:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Product not found"
        )

    image_url = save_product_image(image)
    if not image_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid image file"
        )

    product.image_url = image_url
    db.commit()

    # Логируем загрузку изображения
    log = ActivityLog(
        user_id=admin.id,
        action="product_image_uploaded",
        details={"product_id": product.id}
    )
    db.add(log)
    db.commit()

    return {"image_url": image_url}