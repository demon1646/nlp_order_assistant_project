from typing import Dict, List, Any, Optional, Tuple
import re
import json
from datetime import datetime
from app.core.embeddings import EmbeddingService
from sqlalchemy.orm import Session
from app import models


class NLPProcessor:
    def __init__(self):
        self.embedding_service = EmbeddingService()

        # Словарь синонимов и общих фраз
        self.synonyms = {
            "пицца": ["пицца", "пиццу", "пиццы"],
            "бургер": ["бургер", "бургеры", "гамбургер"],
            "напиток": ["напиток", "питье", "напитки", "пить"],
            "салат": ["салат", "салаты"],
            "суп": ["суп", "супы"],
            "десерт": ["десерт", "сладкое", "торт", "пирожное"],
            "кофе": ["кофе", "кофейный"],
            "чай": ["чай", "чайный"],
        }

        # Шаблоны для распознавания интентов
        self.intent_patterns = {
            "search_product": [
                r"(найди|ищи|покажи|хочу|нужен|нужна|нужно|ищу|поиск)\s+(.+)",
                r"где\s+(.+)",
                r"есть\s+ли\s+(.+)",
            ],
            "add_to_cart": [
                r"(добавь|положи|возьми|хочу купить|куплю)\s+(\d+)?\s*(.+)",
                r"закажи\s+(\d+)?\s*(.+)",
                r"мне\s+(.+)",
            ],
            "show_cart": [
                r"(корзина|корзину|что в корзине|покажи корзину)",
                r"(заказ|заказа|мои покупки)",
            ],
            "create_order": [
                r"(оформить заказ|сделать заказ|купить все|оплатить)",
                r"(доставка|привези|привезти)",
            ],
            "help": [
                r"(помощь|помоги|что ты умеешь|команды)",
                r"(как пользоваться|инструкция)",
            ],
        }

    def preprocess_text(self, text: str) -> str:
        """Предобработка текста"""
        text = text.lower().strip()
        text = re.sub(r'[^\w\s]', ' ', text)  # Удаляем пунктуацию
        text = re.sub(r'\s+', ' ', text)  # Удаляем лишние пробелы
        return text

    def extract_intent(self, text: str) -> Tuple[str, float, Dict]:
        """Определяет интент и извлекает сущности"""
        text = self.preprocess_text(text)
        best_intent = "unknown"
        best_confidence = 0.0
        entities = {}

        for intent, patterns in self.intent_patterns.items():
            for pattern in patterns:
                match = re.search(pattern, text, re.IGNORECASE)
                if match:
                    confidence = len(match.group()) / len(text) if text else 0
                    if confidence > best_confidence:
                        best_confidence = confidence
                        best_intent = intent

                        # Извлекаем сущности из матча
                        if intent == "search_product" and len(match.groups()) >= 2:
                            entities["search_query"] = match.group(2)
                        elif intent == "add_to_cart":
                            if len(match.groups()) >= 3:
                                entities["quantity"] = match.group(2)
                                entities["product_query"] = match.group(3)
                            elif len(match.groups()) >= 2:
                                entities["product_query"] = match.group(2)
                                entities["quantity"] = "1"

        # Если не нашли четкий интент, пробуем поиск по умолчанию
        if best_intent == "unknown" and len(text.split()) > 1:
            best_intent = "search_product"
            best_confidence = 0.5
            entities["search_query"] = text

        return best_intent, best_confidence, entities

    def find_products_by_query(self, db: Session, query: str, category_id: Optional[int] = None,
                               limit: int = 10) -> List[models.Product]:
        """Находит товары по запросу используя семантический поиск"""
        if not query or len(query.strip()) < 2:
            return []

        query = query.strip()

        # Сначала пробуем точное совпадение по названию
        products = db.query(models.Product).filter(
            models.Product.is_active == True,
            models.Product.name.ilike(f"%{query}%")
        )

        if category_id:
            products = products.filter(models.Product.category_id == category_id)

        exact_matches = products.limit(limit).all()

        if exact_matches:
            return exact_matches

        # Если точных совпадений нет, используем семантический поиск
        # Получаем все товары с эмбеддингами
        all_products = db.query(models.Product.id, models.Product.embedding).filter(
            models.Product.is_active == True,
            models.Product.embedding.isnot(None)
        ).all()

        if not all_products:
            return []

        # Находим похожие товары
        similar_products = self.embedding_service.find_similar_products(
            query,
            [(p.id, p.embedding) for p in all_products],
            top_k=limit
        )

        if not similar_products:
            return []

        # Получаем полную информацию о товарах
        product_ids = [p[0] for p in similar_products]
        products = db.query(models.Product).filter(
            models.Product.id.in_(product_ids)
        ).all()

        # Сортируем по сходству
        product_dict = {p.id: p for p in products}
        sorted_products = [product_dict[pid] for pid in product_ids if pid in product_dict]

        return sorted_products

    def process_query(self, db: Session, text: str, user_id: Optional[int] = None,
                      session_id: Optional[str] = None) -> Dict[str, Any]:
        """Обрабатывает NLP запрос и возвращает результат"""
        intent, confidence, entities = self.extract_intent(text)

        response = {
            "intent": intent,
            "confidence": confidence,
            "entities": entities,
            "suggestions": [],
            "products": [],
            "message": ""
        }

        if intent == "search_product":
            query = entities.get("search_query", "")
            if query:
                products = self.find_products_by_query(db, query)
                response["products"] = [
                    {
                        "id": p.id,
                        "name": p.name,
                        "description": p.description,
                        "price": p.price,
                        "image_url": p.image_url,
                        "category": p.category.name if p.category else None
                    }
                    for p in products[:5]  # Ограничиваем количество
                ]
                response["message"] = f"Найдено {len(products)} товаров по запросу '{query}'"
            else:
                response["message"] = "Что вы хотите найти?"

        elif intent == "add_to_cart":
            query = entities.get("product_query", "")
            quantity = int(entities.get("quantity", 1))

            if query:
                products = self.find_products_by_query(db, query, limit=1)
                if products:
                    product = products[0]
                    response["message"] = f"Добавить {quantity} × {product.name} в корзину?"
                    response["products"] = [{
                        "id": product.id,
                        "name": product.name,
                        "price": product.price,
                        "quantity": quantity
                    }]
                else:
                    response["message"] = f"Не могу найти товар '{query}'. Уточните запрос."
            else:
                response["message"] = "Какой товар вы хотите добавить в корзину?"

        elif intent == "show_cart":
            response["message"] = "Показать корзину. Эта функция будет реализована позже."

        elif intent == "create_order":
            response["message"] = "Оформление заказа. Эта функция будет реализована позже."

        elif intent == "help":
            response[
                "message"] = "Я могу помочь вам:\n1. Найти товары (например: 'найди пиццу')\n2. Добавить товары в корзину (например: 'добавь пиццу')\n3. Показать корзину\n4. Оформить заказ\nПросто напишите что вам нужно!"

        else:
            response[
                "message"] = "Не совсем понял ваш запрос. Попробуйте уточнить или напишите 'помощь' для списка команд."

        # Добавляем предложения на основе интента
        if intent == "search_product" and response["products"]:
            product_names = [p["name"] for p in response["products"][:3]]
            response["suggestions"].append(f"Хотите добавить в корзину: {', '.join(product_names)}?")

        return response