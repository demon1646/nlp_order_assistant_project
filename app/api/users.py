from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from typing import List, Optional

from app.database import get_db
from app.auth.router import get_current_admin
from app.models import User, ActivityLog
from pydantic import BaseModel

router = APIRouter(prefix="/users", tags=["users"])


# Pydantic модели
class UserUpdate(BaseModel):
    name: Optional[str] = None
    phone: Optional[str] = None
    is_active: Optional[bool] = None


class UserResponse(BaseModel):
    id: int
    email: str
    name: str
    phone: Optional[str]
    role: str
    is_active: bool
    created_at: str

    class Config:
        from_attributes = True


class UserStats(BaseModel):
    total_users: int
    active_users: int
    admins_count: int
    new_users_today: int
    new_users_week: int


# Эндпоинты
@router.get("/", response_model=List[UserResponse])
async def get_users(
        role: Optional[str] = None,
        active_only: bool = True,
        search: Optional[str] = None,
        limit: int = 100,
        offset: int = 0,
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Получить список пользователей (только для админов)"""
    query = db.query(User)

    if active_only:
        query = query.filter(User.is_active == True)

    if role:
        query = query.filter(User.role == role)

    if search:
        query = query.filter(
            (User.email.ilike(f"%{search}%")) |
            (User.name.ilike(f"%{search}%")) |
            (User.phone.ilike(f"%{search}%"))
        )

    users = query.order_by(User.created_at.desc()).offset(offset).limit(limit).all()
    return users


@router.get("/stats", response_model=UserStats)
async def get_user_stats(
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Получить статистику пользователей (только для админов)"""
    from datetime import datetime, timedelta

    total_users = db.query(User).count()
    active_users = db.query(User).filter(User.is_active == True).count()
    admins_count = db.query(User).filter(User.role == "admin").count()

    # Новые пользователи сегодня
    today = datetime.now().date()
    new_users_today = db.query(User).filter(
        User.created_at >= datetime.combine(today, datetime.min.time())
    ).count()

    # Новые пользователи за неделю
    week_ago = datetime.now() - timedelta(days=7)
    new_users_week = db.query(User).filter(User.created_at >= week_ago).count()

    return UserStats(
        total_users=total_users,
        active_users=active_users,
        admins_count=admins_count,
        new_users_today=new_users_today,
        new_users_week=new_users_week
    )


@router.get("/{user_id}", response_model=UserResponse)
async def get_user(
        user_id: int,
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Получить информацию о пользователе (только для админов)"""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )
    return user


@router.put("/{user_id}", response_model=UserResponse)
async def update_user(
        user_id: int,
        user_data: UserUpdate,
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Обновить пользователя (только для админов)"""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    # Не позволяем менять админам себя
    if user.id == admin.id and user_data.is_active is False:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot deactivate yourself"
        )

    update_data = user_data.dict(exclude_unset=True)
    for field, value in update_data.items():
        setattr(user, field, value)

    db.commit()
    db.refresh(user)

    # Логируем обновление
    log = ActivityLog(
        user_id=admin.id,
        action="user_updated",
        details={"target_user_id": user.id, "changes": update_data}
    )
    db.add(log)
    db.commit()

    return user


@router.delete("/{user_id}")
async def delete_user(
        user_id: int,
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Удалить пользователя (только для админов)"""
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found"
        )

    # Не позволяем удалить себя
    if user.id == admin.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot delete yourself"
        )

    # Логируем удаление
    log = ActivityLog(
        user_id=admin.id,
        action="user_deleted",
        details={"target_user_id": user.id, "target_email": user.email}
    )
    db.add(log)

    db.delete(user)
    db.commit()

    return {"message": "User deleted successfully"}