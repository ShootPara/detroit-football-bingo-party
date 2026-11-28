"""Confirmed fixtures and the neutral labels permitted in public output."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Collection

CITY_LABELS = frozenset({
    "Arizona", "Atlanta", "Baltimore", "Buffalo", "Carolina", "Chicago",
    "Cincinnati", "Cleveland", "Dallas", "Denver", "Detroit", "Green Bay",
    "Houston", "Indianapolis", "Jacksonville", "Kansas City", "Las Vegas",
    "Los Angeles", "Miami", "Minnesota", "New England", "New Orleans",
    "New York", "Philadelphia", "Pittsburgh", "San Francisco", "Seattle",
    "Tampa Bay", "Tennessee", "Washington",
})
STAGES = frozenset({"preseason", "regular", "postseason"})
STATUSES = frozenset({"scheduled", "in_progress", "completed", "postponed", "canceled", "tbd"})
CONFIRMED_STATUSES = frozenset({"scheduled", "in_progress", "completed"})
GAME_FIELDS = {"key", "id", "stage", "status", "away", "home", "kickoffUtc"}


def parse_time(value: str) -> datetime:
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])",
        value,
    ):
        raise ValueError("expected an ISO timestamp with seconds and an explicit offset")
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def utc_text(value: datetime) -> str:
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("expected an aware datetime")
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def public_id(value: str) -> str:
    if isinstance(value, str):
        if re.fullmatch(r"g-[0-9a-f]{12}", value):
            return value
        if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}-game", value):
            date.fromisoformat(value[:10])
            return value
    raise ValueError("game id must be a neutral date slug or an opaque g- identifier")


def validate_cities(away: str, home: str, city: str, allowed_cities: Collection[str]) -> None:
    for label in (away, home):
        if (
            not isinstance(label, str)
            or label not in allowed_cities
            or not re.fullmatch(r"[A-Z][A-Za-z]*(?:[ -][A-Za-z]+)*", label)
            or " at " in label
            or len(label) > 24
        ):
            raise ValueError("a matchup city label is outside the configured allowlist")
    if away == home or city not in (away, home):
        raise ValueError("matchup must include two distinct cities and the configured city")


@dataclass(frozen=True)
class Game:
    key: str
    id: str
    stage: str
    status: str
    away: str
    home: str
    kickoff: datetime | None

    @property
    def matchup(self) -> str:
        return f"{self.away} at {self.home}"

    @property
    def due(self) -> datetime | None:
        # Convert first so a crossing of a local clock change still spans 47 hours.
        if self.kickoff is None:
            return None
        return self.kickoff.astimezone(timezone.utc) - timedelta(hours=47)


def load_schedule(
    path: str | Path, *, city: str = "Detroit", allowed_cities: Collection[str] = CITY_LABELS
) -> list[Game]:
    """Load a reviewed snapshot. Empty schedules represent an offseason or bye."""
    with Path(path).open(encoding="utf-8-sig") as source:
        return parse_schedule(json.load(source), city=city, allowed_cities=allowed_cities)


def parse_schedule(
    document: object, *, city: str = "Detroit", allowed_cities: Collection[str] = CITY_LABELS
) -> list[Game]:
    if (
        not isinstance(document, dict)
        or set(document) != {"games"}
        or not isinstance(document["games"], list)
    ):
        raise ValueError("schedule must be an object containing a games list")

    games = []
    keys: set[str] = set()
    ids: set[str] = set()
    for row in document["games"]:
        if not isinstance(row, dict) or set(row) != GAME_FIELDS:
            raise ValueError("schedule game fields do not match the input contract")
        key = row["key"]
        identifier = public_id(row["id"])
        if not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,120}", key):
            raise ValueError("invalid private game key")
        if key in keys or identifier in ids:
            raise ValueError("duplicate private key or public id")
        stage, status = row["stage"], row["status"]
        if not isinstance(stage, str) or stage not in STAGES:
            raise ValueError("invalid game stage")
        if not isinstance(status, str) or status not in STATUSES:
            raise ValueError("invalid game status")
        validate_cities(row["away"], row["home"], city, allowed_cities)
        kickoff = parse_time(row["kickoffUtc"]) if row["kickoffUtc"] is not None else None
        if status in CONFIRMED_STATUSES and kickoff is None:
            raise ValueError("confirmed game has no kickoff")
        if status == "tbd" and kickoff is not None:
            raise ValueError("a TBD kickoff must be null")
        games.append(Game(key, identifier, stage, status, row["away"], row["home"], kickoff))
        keys.add(key)
        ids.add(identifier)
    return games
