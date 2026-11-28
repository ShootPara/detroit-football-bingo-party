"""Turn private market signals into original, named-player bingo goals."""

from hashlib import sha256
from math import floor, isfinite
import re

from .catalog import Event


# Public labels and the full-game targets that can plausibly hit by halftime.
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
    "defense_sacks": ("sacks", 1),
    "defense_soloTackles": ("solo tackles", 3),
    "defense_combinedTackles": ("tackles", 4),
    "defense_assistedTackles": ("assisted tackles", 2),
}
NAME = re.compile(r"[^\W\d_]+(?:[ .'\u2019-]+[^\W\d_]+)*\.?", re.UNICODE)


def bingo_target(stat, line):
    # Snap yardage to the bingo scale at or below the market-supported level.
    target = floor(line) + 1
    if stat == "passing_yards":
        step = 25 if target >= 100 else 5
    elif stat.endswith("_yards"):
        step = 5
    else:
        step = 1
    return max(1, target // step * step)


def _short_name(name):
    words = name.split()
    words = [word if len(word) <= 26 else word[:1] + "." for word in words]
    if len(" ".join(words)) > 25:
        words[0] = words[0][:1] + "."
    return " ".join(words)


def market_events(offers):
    choices = {}
    for offer in offers:
        if (
            not offer.family.startswith("player:") or offer.stat not in STATS
            or offer.side != "over" or offer.period not in {"game", "1h"}
            or not isfinite(offer.threshold) or offer.threshold < 0 or abs(offer.odds) < 100
        ):
            continue
        name = " ".join(offer.name.split())
        # A participant must be an actual display name, never a raw entity ID.
        if len(name) > 55 or " " not in name or not NAME.fullmatch(name):
            continue
        odds = offer.odds
        probability = -odds / (100 - odds) if odds < 0 else 100 / (100 + odds)
        if probability < 0.50:
            continue
        target = bingo_target(offer.stat, offer.threshold)
        label, early_limit = STATS[offer.stat]
        early = offer.period == "1h" or target <= early_limit
        stage = "1H " if offer.period == "1h" else ""
        tier = "easy" if probability >= 0.80 else "medium" if probability >= 0.65 else "stretch"
        identity = re.sub(r"[\W_]+", "", name.casefold()) + ":" + offer.stat
        key = "p-" + sha256(identity.encode()).hexdigest()[:16]
        event = Event(key, key, f"{_short_name(name)} · {stage}{target}+ {label}", tier, early)
        score = (probability, early, offer.period == "game", target, event.pattern)
        if key not in choices or score > choices[key][0]:
            choices[key] = (score, event)
    by_text = {}
    for _score, event in sorted(choices.values(), reverse=True, key=lambda pair: pair[0]):
        by_text.setdefault(event.pattern, event)
    return tuple(sorted(by_text.values(), key=lambda event: event.id))
