from fastapi import APIRouter

from app.api.routes import access, auth, datasets, etl, etl_process, users
from app.api.v1 import health
from app.synthmed.routes import router as synthmed_router

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(datasets.router)
api_router.include_router(etl.router)
api_router.include_router(etl_process.router)
api_router.include_router(access.router)
api_router.include_router(synthmed_router)
