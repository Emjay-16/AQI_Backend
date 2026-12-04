import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.aqi_routes import aqi_router
from api.database import SessionLocal, engine
from api.email_service import email_scheduler
from api.node_routes import auto_check_all_nodes_status, node_router
from api.notification_routes import notification_router
from api.user_routes import background_user_cleanup, user_router

logger = logging.getLogger(__name__)


async def node_status_checker():
    while True:
        try:
            with SessionLocal() as db:
                result = await auto_check_all_nodes_status(db)
                updated = result.get('data', {}).get('updated_nodes', 0)
                logger.info(f"Node check: {updated} nodes updated")
        except Exception:
            logger.exception("Node status check failed")
        await asyncio.sleep(300)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Manage application lifespan"""
    logger.info("Starting application with email scheduler...")
    email_scheduler.set_database(engine)
    email_scheduler.start_scheduler()
    
    node_checker_task = asyncio.create_task(node_status_checker())
    cleanup_task = asyncio.create_task(background_user_cleanup())
    logger.info("Background tasks started")
    
    yield
    
    logger.info("Shutting down application...")
    email_scheduler.stop_scheduler()
    node_checker_task.cancel()
    cleanup_task.cancel()
    try:
        await node_checker_task
        await cleanup_task
    except asyncio.CancelledError:
        pass

app = FastAPI(
    title="Air Quality API",
    description="API for air quality data, monitoring nodes, and email alerts.",
    root_path=os.getenv("ROOT_PATH", "/eng.rmuti"),
    lifespan=lifespan
)

origins = [
    "http://localhost:3000",
    "https://rmuti.airqualityindex.online"
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["*"]
)

app.include_router(aqi_router)
app.include_router(user_router, prefix="/auth")
app.include_router(node_router)
app.include_router(notification_router)

@app.get("/")
async def root():
    return {
        "message": "Air Quality Monitoring API",
        "version": "1.0.0",
        "status": "running",
        "email_scheduler": "AQI alerts checked every 5 minutes",
        "node_status_checker": "Auto-check every 5 minutes"
    }
