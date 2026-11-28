"""SQLite persistence for the local planner app."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
)
from sqlalchemy.orm import declarative_base, relationship, scoped_session, sessionmaker


THIS_DIR = os.path.dirname(os.path.abspath(__file__))
PKG_DIR = os.path.dirname(THIS_DIR)
DEFAULT_DB_PATH = os.path.join(PKG_DIR, "bac_scheduler.sqlite3")


def _database_url() -> str:
    path = os.environ.get("BAC_SCHEDULER_DB", DEFAULT_DB_PATH)
    if path == ":memory:":
        return "sqlite:///:memory:"
    return "sqlite:///" + os.path.abspath(path)


engine = create_engine(
    _database_url(),
    connect_args={"check_same_thread": False},
    future=True,
)
SessionLocal = scoped_session(sessionmaker(bind=engine, autoflush=False, future=True))
Base = declarative_base()


def now_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def dumps_json(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def loads_json(value: Optional[str], fallback: Any) -> Any:
    if not value:
        return fallback
    return json.loads(value)


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    username = Column(String(80), nullable=False, unique=True, index=True)
    password_hash = Column(String(255), nullable=False)
    created_at = Column(DateTime, default=now_utc, nullable=False)
    updated_at = Column(DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    profiles = relationship("Profile", cascade="all, delete-orphan", back_populates="user")
    custom_drinks = relationship("CustomDrink", cascade="all, delete-orphan", back_populates="user")
    plans = relationship("Plan", cascade="all, delete-orphan", back_populates="user")

    def to_public_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "username": self.username}


class Profile(Base):
    __tablename__ = "profiles"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_profiles_user_name"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    sex = Column(String(16), nullable=False)
    weight_kg = Column(Float, nullable=False)
    height_cm = Column(Float, nullable=False)
    age_years = Column(Float, nullable=False)
    tolerance = Column(String(32), nullable=False)
    meal_size = Column(String(32), nullable=False)
    meal_composition = Column(String(32), nullable=False)
    hours_since_meal = Column(Float, nullable=False)
    created_at = Column(DateTime, default=now_utc, nullable=False)
    updated_at = Column(DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    user = relationship("User", back_populates="profiles")
    plans = relationship("Plan", back_populates="profile")

    def to_profile_payload(self) -> Dict[str, Any]:
        return {
            "sex": self.sex,
            "weight_kg": self.weight_kg,
            "height_cm": self.height_cm,
            "age_years": self.age_years,
            "tolerance": self.tolerance,
            "meal_size": self.meal_size,
            "meal_composition": self.meal_composition,
            "hours_since_meal": self.hours_since_meal,
        }

    def to_dict(self) -> Dict[str, Any]:
        return {"id": self.id, "name": self.name, **self.to_profile_payload()}


class CustomDrink(Base):
    __tablename__ = "custom_drinks"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_custom_drinks_user_name"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String(120), nullable=False)
    abv = Column(Float, nullable=False)
    volume_ml = Column(Float, nullable=False)
    ka_base_hr = Column(Float, nullable=False)
    carbonation_factor = Column(Float, nullable=False)
    natural_sip_min = Column(Float, nullable=False)
    created_at = Column(DateTime, default=now_utc, nullable=False)
    updated_at = Column(DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    user = relationship("User", back_populates="custom_drinks")

    @property
    def ref(self) -> str:
        return f"custom:{self.id}"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "key": self.ref,
            "name": self.name,
            "abv": self.abv,
            "volume_ml": self.volume_ml,
            "ka_base_hr": self.ka_base_hr,
            "carbonation_factor": self.carbonation_factor,
            "natural_sip_min": self.natural_sip_min,
        }


class Plan(Base):
    __tablename__ = "plans"
    __table_args__ = (UniqueConstraint("user_id", "name", name="uq_plans_user_name"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    profile_id = Column(Integer, ForeignKey("profiles.id"), nullable=True, index=True)
    name = Column(String(120), nullable=False)
    constraints_json = Column(Text, nullable=False)
    terminal_goal = Column(String(64), nullable=False)
    anchors_json = Column(Text, nullable=False)
    created_at = Column(DateTime, default=now_utc, nullable=False)
    updated_at = Column(DateTime, default=now_utc, onupdate=now_utc, nullable=False)

    user = relationship("User", back_populates="plans")
    inputs = relationship("PlanInputs", uselist=False, cascade="all, delete-orphan")
    profile = relationship("Profile", back_populates="plans")
    phases = relationship(
        "Phase",
        cascade="all, delete-orphan",
        back_populates="plan",
        order_by="Phase.position",
    )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "profile_id": self.profile_id,
            "profile": loads_json(self.inputs.profile_json, None) if self.inputs else None,
            "quality": self.inputs.quality if self.inputs else "standard",
            "constraints": loads_json(self.constraints_json, {}),
            "terminal_goal": self.terminal_goal,
            "anchors": loads_json(self.anchors_json, []),
            "phases": [p.to_dict() for p in self.phases],
            "created_at": self.created_at.isoformat() + "Z",
            "updated_at": self.updated_at.isoformat() + "Z",
        }


class PlanInputs(Base):
    """Optional per-plan overrides. Existing plans continue to use their linked profile."""
    __tablename__ = "plan_inputs"
    plan_id = Column(Integer, ForeignKey("plans.id"), primary_key=True)
    profile_json = Column(Text, nullable=True)
    quality = Column(String(16), nullable=False, default="standard")


class Phase(Base):
    __tablename__ = "phases"

    id = Column(Integer, primary_key=True)
    plan_id = Column(Integer, ForeignKey("plans.id"), nullable=False, index=True)
    position = Column(Integer, nullable=False)
    name = Column(String(120), nullable=False)
    duration = Column(Float, nullable=False)
    mode = Column(String(32), nullable=False)
    style = Column(String(32), nullable=True)
    menu_json = Column(Text, nullable=False)

    plan = relationship("Plan", back_populates="phases")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "duration": self.duration,
            "mode": self.mode,
            "style": self.style,
            "menu": loads_json(self.menu_json, []),
        }


def init_db() -> None:
    Base.metadata.create_all(engine)


def reset_db() -> None:
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)


def db_session():
    return SessionLocal()
