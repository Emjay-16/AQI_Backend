import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

load_dotenv(dotenv_path=Path(__file__).resolve().with_name(".env"))

POSTGRESQL_DB = os.getenv("POSTGRESQL_DB")
if not POSTGRESQL_DB:
    raise RuntimeError("Required environment variable POSTGRESQL_DB is not set")

engine = create_engine(POSTGRESQL_DB)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()