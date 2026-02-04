from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from typing import List, Optional
from datetime import datetime

from app.database import get_db
from app.auth.router import get_current_user, get_current_admin
from app.models import Order, OrderItem, Product, User, Address, ActivityLog
from pydantic import BaseModel

router = APIRouter(prefix="/orders", tags=["orders"])


# Pydantic модели
class OrderItemCreate(BaseModel):
    product_id: int
    quantity: int = 1
    modifiers: Optional[dict] = None


class OrderCreate(BaseModel):
    items: List[OrderItemCreate]
    address_id: Optional[int] = None
    payment_method: str = "card"
    delivery_time: Optional[datetime] = None
    notes: Optional[str] = None


class OrderUpdate(BaseModel):
    status: Optional[str] = None
    payment_status: Optional[str] = None
    delivery_time: Optional[datetime] = None


class OrderItemResponse(BaseModel):
    id: int
    product_id: int
    product_name: str
    quantity: int
    price: float
    total: float

    class Config:
        from_attributes = True


class OrderResponse(BaseModel):
    id: int
    user_id: int
    user_email: str
    total: float
    status: str
    payment_status: str
    payment_method: Optional[str]
    delivery_time: Optional[datetime]
    address: Optional[dict]
    notes: Optional[str]
    created_at: datetime
    items: List[OrderItemResponse]

    class Config:
        from_attributes = True


class OrderStats(BaseModel):
    total_orders: int
    pending_orders: int
    revenue_today: float
    revenue_month: float
    avg_order_value: float


# Эндпоинты
@router.get("/", response_model=List[OrderResponse])
async def get_orders(
        status: Optional[str] = None,
        user_id: Optional[int] = None,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        limit: int = 50,
        offset: int = 0,
        db: Session = Depends(get_db),
        current_user: User = Depends(get_current_admin)  # Только админы
):
    """Получить список заказов (только для админов)"""
    query = db.query(Order)

    if status:
        query = query.filter(Order.status == status)

    if user_id:
        query = query.filter(Order.user_id == user_id)

    if start_date:
        query = query.filter(Order.created_at >= start_date)

    if end_date:
        query = query.filter(Order.created_at <= end_date)

    orders = query.order_by(Order.created_at.desc()).offset(offset).limit(limit).all()

    # Формируем ответ с информацией о пользователе
    result = []
    for order in orders:
        user = db.query(User).filter(User.id == order.user_id).first()
        address = db.query(Address).filter(Address.id == order.address_id).first()

        order_dict = OrderResponse(
            id=order.id,
            user_id=order.user_id,
            user_email=user.email if user else "Unknown",
            total=order.total,
            status=order.status,
            payment_status=order.payment_status,
            payment_method=order.payment_method,
            delivery_time=order.delivery_time,
            address={
                "street": address.street if address else None,
                "city": address.city if address else None,
                "postcode": address.postcode if address else None
            } if address else None,
            notes=order.notes,
            created_at=order.created_at,
            items=[
                OrderItemResponse(
                    id=item.id,
                    product_id=item.product_id,
                    product_name=item.product.name if item.product else "Unknown",
                    quantity=item.quantity,
                    price=item.price,
                    total=item.quantity * item.price
                )
                for item in order.items
            ]
        ).dict()
        result.append(order_dict)

    return result


@router.get("/stats", response_model=OrderStats)
async def get_order_stats(
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Получить статистику заказов (только для админов)"""
    from datetime import datetime, timedelta

    total_orders = db.query(Order).count()
    pending_orders = db.query(Order).filter(Order.status == "pending").count()

    # Выручка за сегодня
    today = datetime.now().date()
    revenue_today = db.query(Order).filter(
        Order.created_at >= datetime.combine(today, datetime.min.time()),
        Order.payment_status == "paid"
    ).with_entities(db.func.sum(Order.total)).scalar() or 0.0

    # Выручка за месяц
    month_ago = datetime.now() - timedelta(days=30)
    revenue_month = db.query(Order).filter(
        Order.created_at >= month_ago,
        Order.payment_status == "paid"
    ).with_entities(db.func.sum(Order.total)).scalar() or 0.0

    # Средний чек
    avg_order_value = db.query(db.func.avg(Order.total)).filter(
        Order.payment_status == "paid"
    ).scalar() or 0.0

    return OrderStats(
        total_orders=total_orders,
        pending_orders=pending_orders,
        revenue_today=revenue_today,
        revenue_month=revenue_month,
        avg_order_value=avg_order_value
    )


@router.get("/{order_id}", response_model=OrderResponse)
async def get_order(
        order_id: int,
        db: Session = Depends(get_db),
        current_user: User = Depends(get_current_user)
):
    """Получить информацию о заказе"""
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )

    # Проверяем права доступа
    if current_user.role != "admin" and order.user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough permissions"
        )

    user = db.query(User).filter(User.id == order.user_id).first()
    address = db.query(Address).filter(Address.id == order.address_id).first()

    return OrderResponse(
        id=order.id,
        user_id=order.user_id,
        user_email=user.email if user else "Unknown",
        total=order.total,
        status=order.status,
        payment_status=order.payment_status,
        payment_method=order.payment_method,
        delivery_time=order.delivery_time,
        address={
            "street": address.street if address else None,
            "city": address.city if address else None,
            "postcode": address.postcode if address else None
        } if address else None,
        notes=order.notes,
        created_at=order.created_at,
        items=[
            OrderItemResponse(
                id=item.id,
                product_id=item.product_id,
                product_name=item.product.name if item.product else "Unknown",
                quantity=item.quantity,
                price=item.price,
                total=item.quantity * item.price
            )
            for item in order.items
        ]
    )


@router.put("/{order_id}", response_model=OrderResponse)
async def update_order(
        order_id: int,
        order_data: OrderUpdate,
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Обновить заказ (только для админов)"""
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )

    update_data = order_data.dict(exclude_unset=True)
    for field, value in update_data.items():
        setattr(order, field, value)

    db.commit()
    db.refresh(order)

    # Логируем обновление
    log = ActivityLog(
        user_id=admin.id,
        action="order_updated",
        details={"order_id": order.id, "changes": update_data}
    )
    db.add(log)
    db.commit()

    return order


@router.delete("/{order_id}")
async def delete_order(
        order_id: int,
        db: Session = Depends(get_db),
        admin: User = Depends(get_current_admin)
):
    """Удалить заказ (только для админов)"""
    order = db.query(Order).filter(Order.id == order_id).first()
    if not order:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Order not found"
        )

    # Логируем удаление
    log = ActivityLog(
        user_id=admin.id,
        action="order_deleted",
        details={"order_id": order.id, "order_total": order.total}
    )
    db.add(log)

    # Удаляем элементы заказа
    db.query(OrderItem).filter(OrderItem.order_id == order_id).delete()

    db.delete(order)
    db.commit()

    return {"message": "Order deleted successfully"}