"""Alembic commands with explicit connection; never infer a production URL."""
from pathlib import Path
from alembic import command
from alembic.config import Config
from tracefault.db.session import make_engine


def migrate(url: str, revision: str = "head", *, downgrade: bool = False):
    engine = make_engine(url)
    try:
        cfg = Config()
        cfg.set_main_option("script_location", str(Path(__file__).parent / "migrations"))
        with engine.begin() as connection:
            cfg.attributes["connection"] = connection
            if downgrade:
                command.downgrade(cfg, revision)
            else:
                command.upgrade(cfg, revision)
    finally:
        engine.dispose()
