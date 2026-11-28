"""Build and validate Party Mode cards from the supplied matchup candidates."""

from __future__ import annotations

import hashlib
import random
from collections import Counter
from datetime import datetime
from itertools import combinations
from typing import Collection, Mapping, Sequence

from .catalog import HOUSE_EVENTS, LEGACY_HOUSE_EVENTS, PRESET_VERSION, Event
from .schedule import (
    CITY_LABELS,
    CONFIRMED_STATUSES,
    STAGES,
    Game,
    parse_time,
    public_id,
    utc_text,
    validate_cities,
)

CARD_COUNT = 10
BOARD_WIDTH = 5
FREE_INDEX = 12
EVENTS_PER_CARD = 24
MIN_FAMILIES = 29
MAX_SHARED_FAMILIES = 20
MIN_EASY = 16
MAX_STRETCH = 2
MIN_EARLY = 8
TIERS = ("easy", "medium", "stretch")

FREE = {"id": "free", "text": "FREE", "tier": "free"}
PACK_FIELDS = {"schemaVersion", "id", "matchup", "kickoffUtc", "generatedAtUtc", "mode", "cards"}
_EVENTS_BY_ID = {event.id: event for event in (*HOUSE_EVENTS, *LEGACY_HOUSE_EVENTS)}
_LEGACY_IDS = {event.id for event in LEGACY_HOUSE_EVENTS}
_LINES = (
    *(tuple(range(row * BOARD_WIDTH, (row + 1) * BOARD_WIDTH)) for row in range(BOARD_WIDTH)),
    *(tuple(range(column, BOARD_WIDTH ** 2, BOARD_WIDTH)) for column in range(BOARD_WIDTH)),
)


def _balanced_layout(board: Sequence[Event | None]) -> bool:
    for line in _LINES:
        cells = [board[index] for index in line if board[index] is not None]
        if sum(event.tier == "easy" for event in cells) < 2 or not any(event.early for event in cells):
            return False
    return True


def _valid_mix(events: Sequence[Event]) -> bool:
    return (
        sum(event.tier == "easy" for event in events) >= MIN_EASY
        and sum(event.tier == "stretch" for event in events) <= MAX_STRETCH
        and sum(event.early for event in events) >= MIN_EARLY
    )


def _draw(
    pool: Sequence[Event],
    usage: Counter[str],
    weights: Mapping[str, float],
    rng: random.Random,
    required_tiers: Sequence[str],
) -> list[Event]:
    available = list(pool)
    chosen: list[Event] = []
    stretch = 0
    for position in range(EVENTS_PER_CARD):
        eligible = available
        if position < len(required_tiers):
            eligible = [event for event in available if event.tier == required_tiers[position]]
        if not eligible:
            break
        weight = [weights[event.tier] / (1 + 0.25 * usage[event.family]) for event in eligible]
        event = rng.choices(eligible, weights=weight, k=1)[0]
        chosen.append(event)
        stretch += event.tier == "stretch"
        available = [
            other for other in available
            if other.family != event.family and (stretch < MAX_STRETCH or other.tier != "stretch")
        ]
    return chosen


def _choose_cards(
    events: Sequence[Event], rng: random.Random, weights: Mapping[str, float]
) -> list[list[Event | None]]:
    pool = tuple(event for event in events if weights[event.tier] > 0)
    family_count = len({event.family for event in pool})
    if family_count < MIN_FAMILIES:
        raise ValueError(f"need at least {MIN_FAMILIES} eligible families, found {family_count}")
    if (
        len({event.family for event in pool if event.tier == "easy"}) < MIN_EASY
        or len({event.family for event in pool if event.early}) < MIN_EARLY
    ):
        raise ValueError("eligible families cannot satisfy the easy and first-half minimums")

    usage: Counter[str] = Counter()
    sets: list[set[str]] = []
    cards: list[list[Event | None]] = []
    remaining_tiers = {event.tier for event in pool}
    for card_number in range(1, CARD_COUNT + 1):
        # Keep the configured tiers represented without loading each card with stretch events.
        required_tiers = (
            tuple(tier for tier in TIERS if tier in remaining_tiers)
            if card_number == CARD_COUNT else ()
        )
        for _ in range(1500):
            chosen = _draw(pool, usage, weights, rng, required_tiers)
            if len(chosen) != EVENTS_PER_CARD or not _valid_mix(chosen):
                continue
            family_set = {event.family for event in chosen}
            if any(len(family_set & previous) > MAX_SHARED_FAMILIES for previous in sets):
                continue

            for _ in range(96):
                rng.shuffle(chosen)
                board = [*chosen[:FREE_INDEX], None, *chosen[FREE_INDEX:]]
                if _balanced_layout(board):
                    break
            else:
                continue

            cards.append(board)
            sets.append(family_set)
            usage.update(family_set)
            remaining_tiers.difference_update(event.tier for event in chosen)
            break
        else:
            raise ValueError(f"could not build card {card_number} with the required variety and layout")
    return cards


def _event_cell(event: Event, city: str, opponent: str) -> dict:
    return {"id": event.id, "text": event.text(city, opponent), "tier": event.tier}


def _canonical_time(value: str) -> None:
    if utc_text(parse_time(value)) != value:
        raise ValueError("public timestamps must use canonical UTC")


def build_pack(
    game: Game,
    generated_at: datetime,
    *,
    city: str = "Detroit",
    preset_version: str = PRESET_VERSION,
    easy_weight: float = 10,
    medium_weight: float = 3,
    stretch_weight: float = 0.5,
    allowed_cities: Collection[str] = CITY_LABELS,
    events: Sequence[Event],
) -> dict:
    """Generate ten distinct line-backed cards for a confirmed fixture.

    The caller owns publication timing. Only the stable private game key and
    preset version seed the selection, so a changed kickoff does not reroll it.
    """
    if game.stage not in STAGES or game.status not in CONFIRMED_STATUSES or game.kickoff is None:
        raise ValueError("pack requires a confirmed fixture")
    validate_cities(game.away, game.home, city, allowed_cities)
    public_id(game.id)
    if any(event.origin not in {"quoted-main", "quoted-alternate", "editorial"} for event in events):
        raise ValueError("new cards require matchup line evidence")
    weights = dict(zip(TIERS, (easy_weight, medium_weight, stretch_weight)))
    for weight in weights.values():
        if type(weight) not in (float, int) or not 0 <= weight <= 100:
            raise ValueError("tier weights must be finite numbers between 0 and 100")
    if not isinstance(preset_version, str) or not preset_version.strip():
        raise ValueError("preset version must be a nonempty string")

    seed = hashlib.sha256(f"{game.key}\0{preset_version}".encode("utf-8")).digest()
    rng = random.Random(int.from_bytes(seed, "big"))
    opponent = game.away if city == game.home else game.home
    pack = {
        "schemaVersion": 1,
        "id": game.id,
        "matchup": game.matchup,
        "kickoffUtc": utc_text(game.kickoff),
        "generatedAtUtc": utc_text(generated_at),
        "mode": "party",
        "cards": [
            {
                "id": f"card-{number:02}",
                "cells": [
                    dict(FREE) if event is None else _event_cell(event, city, opponent)
                    for event in board
                ],
            }
            for number, board in enumerate(_choose_cards(events, rng, weights), 1)
        ],
    }
    validate_pack(pack, game=game, city=city, allowed_cities=allowed_cities, market_events=events)
    return pack


def validate_pack(
    pack: dict,
    *,
    game: Game | None = None,
    city: str = "Detroit",
    allowed_cities: Collection[str] = CITY_LABELS,
    market_events: Sequence[Event] | None = None,
) -> None:
    """Check the public shape, catalog projection, 10 boards and all 45 pairs."""
    if not isinstance(pack, dict) or set(pack) != PACK_FIELDS:
        raise ValueError("unexpected or missing public pack fields")
    if type(pack["schemaVersion"]) is not int or pack["schemaVersion"] != 1 or pack["mode"] != "party":
        raise ValueError("unsupported public pack schema or mode")
    public_id(pack["id"])
    _canonical_time(pack["kickoffUtc"])
    _canonical_time(pack["generatedAtUtc"])

    matchup = pack["matchup"]
    if not isinstance(matchup, str) or matchup.count(" at ") != 1:
        raise ValueError("invalid public matchup")
    away, home = matchup.split(" at ")
    validate_cities(away, home, city, allowed_cities)
    opponent = away if city == home else home
    if game is not None and (
        game.kickoff is None or pack["id"] != game.id or matchup != game.matchup
        or pack["kickoffUtc"] != utc_text(game.kickoff)
    ):
        raise ValueError("public metadata diverges from the confirmed schedule")

    cards = pack["cards"]
    if not isinstance(cards, list) or len(cards) != CARD_COUNT:
        raise ValueError("expected ten cards")
    all_families: list[set[str]] = []
    catalog_versions = set()
    event_index = _EVENTS_BY_ID if market_events is None else {event.id: event for event in market_events}
    for number, card in enumerate(cards, 1):
        if (
            not isinstance(card, dict)
            or set(card) != {"id", "cells"}
            or card["id"] != f"card-{number:02}"
            or not isinstance(card["cells"], list)
            or len(card["cells"]) != BOARD_WIDTH ** 2
            or card["cells"][FREE_INDEX] != FREE
        ):
            raise ValueError(f"invalid board structure on card {number}")
        events: list[Event] = []
        for index, cell in enumerate(card["cells"]):
            if index == FREE_INDEX:
                continue
            event = None
            if isinstance(cell, dict) and isinstance(cell.get("id"), str):
                event = event_index.get(cell["id"])
            if event is None or cell != _event_cell(event, city, opponent):
                raise ValueError(f"non-public or invalid square on card {number}")
            events.append(event)
            catalog_versions.add(event.id in _LEGACY_IDS)
        families = {event.family for event in events}
        if len(families) != EVENTS_PER_CARD:
            raise ValueError(f"duplicate or nested family on card {number}")
        if not _valid_mix(events) or not _balanced_layout([*events[:FREE_INDEX], None, *events[FREE_INDEX:]]):
            raise ValueError(f"insufficient tier or first-half spread on card {number}")
        all_families.append(families)
    if len(catalog_versions) != 1:
        raise ValueError("saved cards mix milestone catalog versions")
    for first, second in combinations(all_families, 2):
        if len(first & second) > MAX_SHARED_FAMILIES:
            raise ValueError("card pair shares more than twenty event families")
