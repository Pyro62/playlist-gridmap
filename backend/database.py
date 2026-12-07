from sqlalchemy.orm import DeclarativeBase, sessionmaker
from config import DATABASE_URL
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession

engine = create_async_engine(DATABASE_URL,
                             connect_args={
                                            "prepared_statement_cache_size": 0,
                                            "statement_cache_size": 0,
                                        }

)
SessionLocal = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

class Base(DeclarativeBase):
    pass

async def init_db(): # initialize
    async with engine.begin() as conn: #begin() commits on exit if no error vs connect() needs manual execute
        await conn.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector;")
        

async def get_db():
    async with SessionLocal() as session: # make session with sessionlocal, give a session and pause, when close then clean up with async with
        yield session


