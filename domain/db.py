from datetime import date
from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.pool import StaticPool

from domain.models import Base

# Fixed sandbox date to makes results reproducible on any day.
SANDBOX_TODAY = date(2026, 11, 30)

# keep ONE in-memory database alive for the whole engine
def make_engine(url: str = "sqlite:///:memory:") -> Engine:
    kwargs = {}
    if url in ("sqlite://", "sqlite:///:memory:"):
        kwargs = {"poolclass": StaticPool, "connect_args": {"check_same_thread": False}}
    engine = create_engine(url, **kwargs)

    @event.listens_for(engine, "connect")
    def _foreign_keys_on(dbapi_conn, _record):
        dbapi_conn.execute("PRAGMA foreign_keys = ON")

    return engine

# Drop everything and rebuild empty tables 
def reset_db(engine: Engine) -> None:
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)