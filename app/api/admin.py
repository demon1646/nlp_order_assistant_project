from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from typing import Dict, Any
from datetime import datetime, timedelta
import psutil
import os

from app.database import get_db, redis_client
from app.auth.router import get_current_admin
from app.models import ActivityLog, User, Order, Product, Category
from pydantic import BaseModel

router = APIRouter(prefix="/admin", tags=["admin"])


class SystemStats(BaseModel):
    cpu_percent: float
    memory_percent: float
    disk_usage: Dict[str, Any]
    uptime: float
    database_size: Optional[float]
    redis_connected: bool
    active_users: int
    total_products: int
    total_orders: int
    pending_orders: int


class ActivityLogResponse(BaseModel):
    id: int
    user_id: Optional[int]
    user_email: Optional[str]
    action: str
    details: Dict[str, Any]
    ip_address: Optional[str]
    created_at: datetime

    class Config:
        from_attributes = True


@router.get("/system/stats", response_model=SystemStats)
async def get_system_stats(
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Получить статистику системы (только для админов)"""
    # Системные метрики
    cpu_percent = psutil.cpu_percent(interval=1)
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage('/')

    # Uptime системы
    uptime = datetime.now() - datetime.fromtimestamp(psutil.boot_time())

    # Проверка Redis
    redis_connected = False
    try:
        redis_connected = redis_client.ping()
    except:
        pass

    # Статистика базы данных (примерный размер)
    database_size = None

    # Статистика приложения
    active_users = db.query(User).filter(User.is_active == True).count()
    total_products = db.query(Product).filter(Product.is_active == True).count()
    total_orders = db.query(Order).count()
    pending_orders = db.query(Order).filter(Order.status == "pending").count()

    return SystemStats(
        cpu_percent=cpu_percent,
        memory_percent=memory.percent,
        disk_usage={
            "total_gb": disk.total / (1024 ** 3),
            "used_gb": disk.used / (1024 ** 3),
            "free_gb": disk.free / (1024 ** 3),
            "percent": disk.percent
        },
        uptime=uptime.total_seconds(),
        database_size=database_size,
        redis_connected=redis_connected,
        active_users=active_users,
        total_products=total_products,
        total_orders=total_orders,
        pending_orders=pending_orders
    )


@router.get("/activity/logs", response_model=list[ActivityLogResponse])
async def get_activity_logs(
        user_id: Optional[int] = None,
        action: Optional[str] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        limit: int = 100,
        offset: int = 0,
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Получить логи активности (только для админов)"""
    query = db.query(ActivityLog)

    if user_id:
        query = query.filter(ActivityLog.user_id == user_id)

    if action:
        query = query.filter(ActivityLog.action == action)

    if start_date:
        query = query.filter(ActivityLog.created_at >= start_date)

    if end_date:
        query = query.filter(ActivityLog.created_at <= end_date)

    logs = query.order_by(ActivityLog.created_at.desc()).offset(offset).limit(limit).all()

    # Добавляем email пользователя
    result = []
    for log in logs:
        user_email = None
        if log.user_id:
            user = db.query(User).filter(User.id == log.user_id).first()
            user_email = user.email if user else None

        result.append(ActivityLogResponse(
            id=log.id,
            user_id=log.user_id,
            user_email=user_email,
            action=log.action,
            details=log.details or {},
            ip_address=log.ip_address,
            created_at=log.created_at
        ))

    return result


@router.post("/system/cleanup")
async def cleanup_system(
        days_old: int = 30,
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Очистить старые данные (только для админов)"""
    from sqlalchemy import text

    cutoff_date = datetime.now() - timedelta(days=days_old)

    # Удаляем старые логи активности
    deleted_count = db.query(ActivityLog).filter(
        ActivityLog.created_at < cutoff_date
    ).delete()

    # Удаляем старые NLP сессии
    nlp_deleted = db.query(NLPSession).filter(
        NLPSession.last_updated < cutoff_date
    ).delete()

    db.commit()

    # Очищаем Redis кэш
    try:
        redis_client.flushdb()
    except:
        pass

    return {
        "message": "Cleanup completed",
        "activity_logs_deleted": deleted_count,
        "nlp_sessions_deleted": nlp_deleted,
        "redis_cache_cleared": True
    }


@router.get("/database/backup")
async def backup_database(
        admin: User = Depends(get_current_admin)
):
    """Создать backup базы данных (только для админов)"""
    import subprocess
    from app.config import settings

    # Генерируем имя файла
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_file = f"backup_{timestamp}.sql"

    try:
        # Используем pg_dump для создания backup
        # Замените на ваши реальные параметры подключения
        cmd = f"pg_dump {settings.DATABASE_URL} > {backup_file}"
        subprocess.run(cmd, shell=True, check=True)

        return {
            "message": "Backup created successfully",
            "backup_file": backup_file,
            "timestamp": timestamp
        }
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Backup failed: {str(e)}"
        )