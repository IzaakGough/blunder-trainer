from functools import cache
from typing import Annotated
from zoneinfo import available_timezones

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session

from app.db import get_db
from app.importers import Speed
from app.models import DEFAULT_USER_ID, User
from app.sync import get_import_settings
from app.training import get_training_settings

router = APIRouter(prefix="/api/settings", tags=["settings"])


class ImportSettingsBody(BaseModel):
    lichess_username: str | None = Field(
        default=None, max_length=30, pattern=r"^[A-Za-z0-9_-]{2,30}$"
    )
    speeds: list[Speed]
    rated: bool
    casual: bool
    initial_days: int = Field(ge=1, le=3650)
    initial_max_games: int = Field(ge=1, le=5000)


def _read(session: Session, user_id: int) -> ImportSettingsBody:
    user = session.get(User, user_id)
    s = get_import_settings(session, user_id)
    return ImportSettingsBody(
        lichess_username=user.lichess_username if user else None,
        speeds=s.speeds,  # type: ignore[arg-type]
        rated=s.rated,
        casual=s.casual,
        initial_days=s.initial_days,
        initial_max_games=s.initial_max_games,
    )


@router.get("", response_model=ImportSettingsBody, name="getSettings")
def get_settings(session: Annotated[Session, Depends(get_db)]) -> ImportSettingsBody:
    return _read(session, DEFAULT_USER_ID)


@router.put("", response_model=ImportSettingsBody, name="updateSettings")
def update_settings(
    body: ImportSettingsBody, session: Annotated[Session, Depends(get_db)]
) -> ImportSettingsBody:
    user_id = DEFAULT_USER_ID
    user = session.get_one(User, user_id)
    user.lichess_username = body.lichess_username or None
    s = get_import_settings(session, user_id)
    s.speeds = sorted(set(body.speeds))
    s.rated = body.rated
    s.casual = body.casual
    s.initial_days = body.initial_days
    s.initial_max_games = body.initial_max_games
    session.add(s)
    session.commit()
    return _read(session, user_id)


class TrainingSettingsBody(BaseModel):
    new_per_day: int = Field(ge=0, le=500, description="New puzzles introduced per day")
    timezone: str = Field(description="IANA timezone deciding where 'today' starts")
    retire_after_days: int = Field(
        default=120,
        ge=1,
        le=36500,
        description="Retire a puzzle (count it as learned) once its interval exceeds this",
    )

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, v: str) -> str:
        if v not in _timezones():
            raise ValueError("unknown timezone")
        return v


@cache
def _timezones() -> set[str]:
    return available_timezones()


def _read_training(session: Session, user_id: int) -> TrainingSettingsBody:
    s = get_training_settings(session, user_id)
    return TrainingSettingsBody(
        new_per_day=s.new_per_day, timezone=s.timezone, retire_after_days=s.retire_after_days
    )


@router.get("/training", response_model=TrainingSettingsBody, name="getTrainingSettings")
def get_training(session: Annotated[Session, Depends(get_db)]) -> TrainingSettingsBody:
    return _read_training(session, DEFAULT_USER_ID)


@router.put("/training", response_model=TrainingSettingsBody, name="updateTrainingSettings")
def update_training(
    body: TrainingSettingsBody, session: Annotated[Session, Depends(get_db)]
) -> TrainingSettingsBody:
    s = get_training_settings(session, DEFAULT_USER_ID)
    s.new_per_day = body.new_per_day
    s.timezone = body.timezone
    s.retire_after_days = body.retire_after_days
    session.add(s)
    session.commit()
    return _read_training(session, DEFAULT_USER_ID)
