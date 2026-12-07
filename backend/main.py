from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from database import init_db, engine
from contextlib import asynccontextmanager
from sqlalchemy import text
import routes.playlists as playlists
from config import ENVIRONMENT, setup_logging

setup_logging()
import logging
logger = logging.getLogger(__name__)

@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    yield

app = FastAPI(lifespan=lifespan)

app.include_router(playlists.router)

origins = [
    "http://localhost:5173",
    "https://spotify-visualizer-tau.vercel.app",
    "https://playlist-gridmap.vercel.app"
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# world hello
@app.get("/")
async def read_root():
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        db_status = "connected"
    except Exception:
        db_status = 'failed:'
        logger.exception('health check db failed')

    return {
            "status": "ok, backend connected to front",
            "environment": ENVIRONMENT,
            "db": db_status
            }
