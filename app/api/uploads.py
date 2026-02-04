from fastapi import APIRouter, Depends, HTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
import os

from app.config import settings

router = APIRouter()


# Монтируем статические файлы
def mount_static_files(app):
    if os.path.exists(settings.UPLOAD_FOLDER):
        app.mount("/uploads", StaticFiles(directory="uploads"), name="uploads")


@router.get("/products/{filename}")
async def get_product_image(filename: str):
    """Получить изображение товара"""
    filepath = os.path.join(settings.UPLOAD_FOLDER, filename)

    if not os.path.exists(filepath):
        raise HTTPException(status_code=404, detail="Image not found")

    return FileResponse(filepath)