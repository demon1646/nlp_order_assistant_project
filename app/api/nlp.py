from fastapi import APIRouter, Depends, HTTPException, status, WebSocket, WebSocketDisconnect
from sqlalchemy.orm import Session
from typing import Optional, Dict, Any
import json
import uuid
from datetime import datetime

from app.database import get_db
from app.auth.router import get_current_user
from app.models import NLPSession, Product, User, ActivityLog
from app.core.nlp_processor import NLPProcessor
from pydantic import BaseModel

router = APIRouter(prefix="/nlp", tags=["nlp"])
nlp_processor = NLPProcessor()


# Pydantic модели
class NLPQuery(BaseModel):
    text: str
    session_id: Optional[str] = None
    user_id: Optional[int] = None


class NLPResponse(BaseModel):
    intent: str
    confidence: float
    entities: Dict[str, Any]
    message: str
    products: list
    suggestions: list
    session_id: str


class NLPSessionResponse(BaseModel):
    id: int
    session_id: str
    context: Optional[Dict[str, Any]]
    created_at: datetime
    last_updated: datetime

    class Config:
        from_attributes = True


# Вспомогательные функции
def get_or_create_session(db: Session, session_id: Optional[str] = None, user_id: Optional[int] = None) -> NLPSession:
    """Получает или создает сессию NLP"""
    if session_id:
        session = db.query(NLPSession).filter(NLPSession.session_id == session_id).first()
        if session:
            return session

    # Создаем новую сессию
    new_session_id = session_id or str(uuid.uuid4())
    session = NLPSession(
        session_id=new_session_id,
        user_id=user_id,
        context={},
        intent_history=[]
    )

    db.add(session)
    db.commit()
    db.refresh(session)

    return session


def update_session_context(db: Session, session: NLPSession, intent: str, entities: Dict[str, Any]):
    """Обновляет контекст сессии"""
    if not session.context:
        session.context = {}

    # Обновляем историю интентов
    if not session.intent_history:
        session.intent_history = []

    session.intent_history.append({
        "intent": intent,
        "entities": entities,
        "timestamp": datetime.now().isoformat()
    })

    # Ограничиваем историю последними 10 интентами
    if len(session.intent_history) > 10:
        session.intent_history = session.intent_history[-10:]

    # Обновляем контекст
    session.context.update({
        "last_intent": intent,
        "last_entities": entities,
        "updated_at": datetime.now().isoformat()
    })

    session.last_updated = datetime.now()
    db.commit()


# Эндпоинты
@router.post("/query", response_model=NLPResponse)
async def process_nlp_query(
        query: NLPQuery,
        db: Session = Depends(get_db),
        current_user: Optional[User] = Depends(get_current_user)
):
    """Обработать NLP запрос"""
    user_id = current_user.id if current_user else query.user_id

    # Получаем или создаем сессию
    session = get_or_create_session(db, query.session_id, user_id)

    # Обрабатываем запрос
    result = nlp_processor.process_query(db, query.text, user_id, session.session_id)

    # Обновляем контекст сессии
    update_session_context(db, session, result["intent"], result["entities"])

    # Логируем запрос если пользователь авторизован
    if current_user:
        log = ActivityLog(
            user_id=current_user.id,
            action="nlp_query",
            details={
                "query": query.text,
                "intent": result["intent"],
                "confidence": result["confidence"]
            }
        )
        db.add(log)
        db.commit()

    return NLPResponse(
        intent=result["intent"],
        confidence=result["confidence"],
        entities=result["entities"],
        message=result["message"],
        products=result["products"],
        suggestions=result["suggestions"],
        session_id=session.session_id
    )


@router.get("/session/{session_id}", response_model=NLPSessionResponse)
async def get_nlp_session(
        session_id: str,
        db: Session = Depends(get_db)
):
    """Получить информацию о NLP сессии"""
    session = db.query(NLPSession).filter(NLPSession.session_id == session_id).first()
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found"
        )

    return session


@router.delete("/session/{session_id}")
async def delete_nlp_session(
        session_id: str,
        db: Session = Depends(get_db)
):
    """Удалить NLP сессию"""
    session = db.query(NLPSession).filter(NLPSession.session_id == session_id).first()
    if not session:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Session not found"
        )

    db.delete(session)
    db.commit()

    return {"message": "Session deleted successfully"}


@router.get("/search")
async def search_products_nlp(
        query: str,
        category_id: Optional[int] = None,
        limit: int = 10,
        db: Session = Depends(get_db)
):
    """Поиск товаров через NLP"""
    products = nlp_processor.find_products_by_query(db, query, category_id, limit)

    return {
        "query": query,
        "count": len(products),
        "products": [
            {
                "id": p.id,
                "name": p.name,
                "description": p.description,
                "price": p.price,
                "image_url": p.image_url,
                "category": p.category.name if p.category else None,
                "in_stock": p.in_stock
            }
            for p in products
        ]
    }


# WebSocket для реального времени
class ConnectionManager:
    def __init__(self):
        self.active_connections: Dict[str, WebSocket] = {}

    async def connect(self, websocket: WebSocket, session_id: str):
        await websocket.accept()
        self.active_connections[session_id] = websocket

    def disconnect(self, session_id: str):
        if session_id in self.active_connections:
            del self.active_connections[session_id]

    async def send_message(self, session_id: str, message: dict):
        if session_id in self.active_connections:
            await self.active_connections[session_id].send_json(message)


manager = ConnectionManager()


@router.websocket("/ws/{session_id}")
async def websocket_endpoint(websocket: WebSocket, session_id: str, db: Session = Depends(get_db)):
    await manager.connect(websocket, session_id)

    try:
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)

            if message.get("type") == "query":
                query_text = message.get("text", "")

                # Обрабатываем запрос
                result = nlp_processor.process_query(db, query_text)

                # Отправляем ответ
                await manager.send_message(session_id, {
                    "type": "response",
                    "message": result["message"],
                    "products": result["products"],
                    "suggestions": result["suggestions"]
                })

    except WebSocketDisconnect:
        manager.disconnect(session_id)