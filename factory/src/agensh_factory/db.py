"""Database sessions and explicit migration boundary."""

from contextlib import contextmanager
from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import sessionmaker


def connect(url):
    options = {"pool_pre_ping": True, "hide_parameters": True}
    if url.startswith("sqlite:"):
        options["connect_args"] = {"check_same_thread": False, "timeout": 30}
    elif url.startswith("mysql"):
        options["isolation_level"] = "READ COMMITTED"
    engine = create_engine(url, **options)
    if url.startswith("sqlite:"):

        @event.listens_for(engine, "connect")
        def sqlite_setup(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA journal_mode=WAL")

    return engine, sessionmaker(engine, expire_on_commit=False)


@contextmanager
def write(sessions):
    """SQLite has no SELECT FOR UPDATE. Serialize read/validate/write as one command."""
    with sessions.begin() as db:
        if db.get_bind().dialect.name == "sqlite":
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        yield db


def migrate(url):
    config = Config()
    config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
    config.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    command.upgrade(config, "head")


def ready(engine):
    if "alembic_version" not in inspect(engine).get_table_names():
        return False
    with engine.connect() as connection:
        config = Config()
        config.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
        return (
            connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
            == ScriptDirectory.from_config(config).get_current_head()
        )
