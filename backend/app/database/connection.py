from typing import Any

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker


def build_engine(
    database_url: str,
    *,
    connect_timeout: int = 5,
    echo: bool = False,
) -> Engine:
    """Create an engine without opening a connection.

    SQLite is the default for simple local development. MySQL is supported when
    DATABASE_URL points to MySQL.
    """

    kwargs: dict[str, Any] = {
        "pool_pre_ping": True,
        "echo": echo,
    }
    if database_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
    elif database_url.startswith("mysql"):
        kwargs["pool_recycle"] = 3600
        kwargs["connect_args"] = {"connect_timeout": connect_timeout}
    return create_engine(database_url, **kwargs)


def build_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(
        bind=engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )
