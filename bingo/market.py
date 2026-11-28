"""Translate measured matchup lines into markable, public bingo squares."""

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from math import ceil, floor, isfinite
import re
import unicodedata

from .catalog import Event
from .render import square_fits

# The second value estimates when a full-game milestone can plausibly be reached.
STATS = {
    "receiving_receptions": ("catches", 3),
    "receiving_yards": ("receiving yds", 35),
    "receiving_targets": ("targets", 4),
    "rushing_yards": ("rushing yds", 40),
    "rushing_attempts": ("carries", 7),
    "passing_yards": ("passing yds", 125),
    "passing_completions": ("completions", 11),
    "passing_attempts": ("pass attempts", 16),
    "passing_touchdowns": ("pass TDs", 1),
    "fieldGoals_made": ("field goals", 1),
    "extraPoints_kicksMade": ("extra points", 1),
    "kicking_totalPoints": ("kicking points", 4),
    "touchdowns": ("TDs", 1),
    "points": ("points", 10),
    "defense_sacks": ("sacks", 1),
    "defense_soloTackles": ("solo tackles", 3),
    "defense_combinedTackles": ("tackles", 4),
    "defense_assistedTackles": ("assisted tackles", 2),
    "longestDrive_yards": ("yds on one drive", 40),
    "longestDrive_plays": ("plays on one drive", 6),
}
DRIVE_STATS = {"longestDrive_yards", "longestDrive_plays"}
NAME = re.compile(r"[^\W\d_]+(?:[ .'\u2019-]+[^\W\d_]+)*\.?", re.UNICODE)


@dataclass(frozen=True)
class Line:
    family: str
    name: str
    stat: str
    period: str
    side: str
    threshold: float
    odds: int
    is_main: bool
    source: str
    sportsbook: str


def _participant(offer, game):
    scope = offer.family.partition(":")[0]
    name = " ".join(offer.name.split())
    if scope == "player":
        if offer.stat in DRIVE_STATS or len(name) > 55 or " " not in name or not NAME.fullmatch(name):
            return None
        return scope, name
    if scope == "game":
        return scope, "Either team" if offer.stat in DRIVE_STATS else "Combined"
    if scope == "team":
        for city in (game.away, game.home):
            if name.casefold() == city.casefold() or name.casefold().startswith(city.casefold() + " "):
                return scope, city
    return None


def _candidate(offer, scope, name, key, *, derive=False):
    label, early_limit = STATS[offer.stat]
    probability = (-offer.odds / (100 - offer.odds) if offer.odds < 0 else 100 / (100 + offer.odds))
    if probability < 0.50:
        return None
    tier = "easy" if probability >= 0.80 else "medium" if probability >= 0.65 else "stretch"
    unit = 0.5 if scope == "player" and offer.stat == "defense_sacks" else 1
    origin = "quoted-main" if offer.is_main else "quoted-alternate"
    if offer.side == "under":
        target = (ceil(offer.threshold / unit) - 1) * unit
        if target < 0:
            return None
        goal = f"≤{target:g} {label} at halftime"
        early = True
    else:
        target = (floor(offer.threshold / unit) + 1) * unit
        if derive:
            # Round down from 70% of the observed winning count. Yard markers
            # above ten use five-yard increments for quick counting on paper.
            step = 5 if offer.stat.endswith("_yards") and target >= 15 else unit
            lower = max(unit, floor(target * 7 / (10 * step)) * step)
            if lower >= target:
                return None
            tier = "easy" if lower <= 1.5 * early_limit else "medium"
            target = lower
            origin = "editorial"
        stage = "1H " if offer.period == "1h" else ""
        goal = f"{stage}{target:g}+ {label}"
        early = offer.period == "1h" or target <= early_limit
    pattern = f"{name} · {goal}"
    if not square_fits(pattern):
        return None
    event = Event(key, key, pattern, tier, early, origin=origin, source=offer.source,
                  sportsbook=offer.sportsbook, stat=offer.stat, period=offer.period,
                  side=offer.side, observed_line=offer.threshold, observed_odds=offer.odds)
    # Keep exact alternates first. Editorial targets use editorial tiers only.
    rank = (origin == "quoted-alternate", {"easy": 3, "medium": 2, "stretch": 1}[tier],
            origin != "editorial", early, probability if origin != "editorial" else 0,
            offer.period == "game", -target if offer.side == "over" else target,
            pattern, offer.source, offer.sportsbook, offer.threshold, offer.odds)
    return rank, event


def market_events(offers, game):
    families = defaultdict(list)
    for offer in offers:
        if (offer.stat not in STATS or offer.period not in {"game", "1h"}
                or offer.side not in {"over", "under"} or (offer.side == "under" and offer.period != "1h")
                or not isfinite(offer.threshold) or offer.threshold < 0 or abs(offer.odds) < 100):
            continue
        participant = _participant(offer, game)
        if participant:
            scope, name = participant
            family = re.sub(r"[\W_]+", "", unicodedata.normalize("NFKD", name.casefold()))
            families[scope, family, offer.stat].append((name, offer))

    result = []
    for (scope, identity, stat), rows in families.items():
        key = "m-" + sha256(f"{scope}:{identity}:{stat}".encode()).hexdigest()[:16]
        candidates = []
        has_alternate = any(not offer.is_main for _, offer in rows)
        for name, offer in rows:
            exact = _candidate(offer, scope, name, key)
            if exact:
                candidates.append(exact)
            if not has_alternate and offer.side == "over":
                lower = _candidate(offer, scope, name, key, derive=True)
                if lower:
                    candidates.append(lower)
        if candidates:
            result.append(max(candidates, key=lambda pair: pair[0])[1])
    return tuple(sorted(result, key=lambda event: event.id))
