from alembic import command
from sqlalchemy import Engine, inspect, select
from sqlalchemy.orm import Session

from app.models import DEFAULT_USER_ID, User
from tests.conftest import alembic_config


def test_baseline_seeds_single_user(db_engine: Engine) -> None:
    with Session(db_engine) as session:
        users = session.scalars(select(User)).all()
    assert [(u.id, u.username) for u in users] == [(DEFAULT_USER_ID, "owner")]


def test_migrations_round_trip(db_url: str, db_engine: Engine) -> None:
    cfg = alembic_config(db_url)
    command.downgrade(cfg, "base")
    assert "users" not in inspect(db_engine).get_table_names()
    command.upgrade(cfg, "head")
    assert "users" in inspect(db_engine).get_table_names()
