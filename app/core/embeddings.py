import numpy as np
from sentence_transformers import SentenceTransformer
from typing import List, Optional
import pickle
from app.config import settings


class EmbeddingService:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(EmbeddingService, cls).__new__(cls)
            cls._instance.model = None
            cls._instance.load_model()
        return cls._instance

    def load_model(self):
        """Загружает предобученную модель для создания эмбеддингов"""
        try:
            self.model = SentenceTransformer(settings.EMBEDDING_MODEL)
            print(f"Model {settings.EMBEDDING_MODEL} loaded successfully")
        except Exception as e:
            print(f"Error loading model: {e}")
            # Fallback to smaller model
            self.model = SentenceTransformer('sentence-transformers/paraphrase-albert-small-v2')

    def get_embedding(self, text: str) -> Optional[bytes]:
        """Создает эмбеддинг для текста и возвращает как bytes"""
        if not self.model:
            return None

        try:
            embedding = self.model.encode(text)
            return pickle.dumps(embedding.astype(np.float32))
        except Exception as e:
            print(f"Error creating embedding: {e}")
            return None

    def get_embedding_array(self, embedding_bytes: bytes) -> Optional[np.ndarray]:
        """Конвертирует bytes обратно в numpy array"""
        try:
            return pickle.loads(embedding_bytes)
        except Exception as e:
            print(f"Error loading embedding array: {e}")
            return None

    def find_similar_products(self, query: str, product_embeddings: List[tuple], top_k: int = 5) -> List[tuple]:
        """
        Находит похожие товары по семантическому сходству
        product_embeddings: список кортежей (product_id, embedding_bytes)
        Возвращает список кортежей (product_id, similarity_score)
        """
        if not self.model or not product_embeddings:
            return []

        try:
            # Создаем эмбеддинг для запроса
            query_embedding = self.model.encode(query)

            similarities = []
            for product_id, emb_bytes in product_embeddings:
                product_embedding = self.get_embedding_array(emb_bytes)
                if product_embedding is not None:
                    # Вычисляем косинусное сходство
                    similarity = np.dot(query_embedding, product_embedding) / (
                            np.linalg.norm(query_embedding) * np.linalg.norm(product_embedding)
                    )
                    similarities.append((product_id, float(similarity)))

            # Сортируем по сходству
            similarities.sort(key=lambda x: x[1], reverse=True)
            return similarities[:top_k]

        except Exception as e:
            print(f"Error finding similar products: {e}")
            return []