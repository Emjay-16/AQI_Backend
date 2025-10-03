from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from dotenv import load_dotenv
import logging
import asyncio
from contextlib import asynccontextmanager


# from models import *
# from database import *
# from aqi_routes import *
# from user_routes import *
# from node_routes import *

from api.models import *
from api.database import *
from api.aqi_routes import *
from api.user_routes import *
from api.node_routes import *
from api.notification_routes import *
from api.email_service import *

load_dotenv()
logger = logging.getLogger(__name__)

async def node_status_checker():
    while True:
        try:
            db = next(get_db())
            try:
                result = await auto_check_all_nodes_status(db)
                updated = result.get('data', {}).get('updated_nodes', 0)
                logger.info(f"Node check: {updated} nodes updated")
            finally:
                db.close()
        except Exception as e:
            logger.error(f"Node check error: {e}")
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
    description="",
    root_path="/eng.rmuti",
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
        "email_scheduler": "Daily notifications at 7:00 AM (Thai time)",
        "node_status_checker": "Auto-check every 5 minutes"
    }

# if __name__ == "__main__":
#     import uvicorn
#     uvicorn.run(app, host="0.0.0.0", port=8000)