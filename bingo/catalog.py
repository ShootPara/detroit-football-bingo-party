"""Editorial house events and the private families they belong to."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Event:
    id: str
    family: str
    pattern: str
    tier: str
    early: bool

    def text(self, city: str, opponent: str) -> str:
        return self.pattern.format(city=city, opponent=opponent)


# Longer milestones in the same team/stat family are mutually exclusive.
# Early means a plausible first-half hit, even when the event can happen later.
_TEAM_EVENTS = (
    ("completion", "completes a 15+ yard pass", "easy", True),
    ("run", "runs for 10+ yards on one play", "easy", True),
    ("third-down", "converts a third down", "easy", True),
    ("punt", "punts", "easy", True),
    ("extra-point", "makes an extra point", "easy", True),
    ("field-goal", "makes a field goal", "easy", False),
    ("sack", "gets a sack", "easy", True),
    ("red-zone", "reaches the red zone", "easy", True),
    ("run-stop", "stops a run for a loss", "easy", True),
    ("punt-return", "returns a punt", "easy", True),
    ("drive-passes", "completes 3 passes on one drive", "easy", True),
    ("drive-runs", "runs 3 times on one drive", "easy", True),
    ("drive-first-downs", "gets 2 first downs on one drive", "easy", True),
    ("false-start", "commits a false start", "medium", True),
    ("interception", "throws an interception", "medium", False),
    ("rush-score", "scores a rushing TD", "medium", False),
    ("field-goal", "makes a 50+ yard field goal", "stretch", False),
)
_SHARED_EVENTS = (
    ("first-score", "Points in the first quarter", "easy", True),
    ("challenge", "A coach challenges a call", "stretch", False),
    ("fourth-down", "A fourth down is converted", "medium", False),
    ("kickoff-return", "A 20+ yard kickoff return", "easy", True),
    ("long-drive", "Drive uses 5+ game-clock min", "easy", False),
    ("short-field", "Drive starts in opponent territory", "easy", False),
    ("long-field", "Drive starts on own 1-10", "medium", False),
    ("receptions", "One player makes 5 catches", "easy", False),
    ("rush-total", "One player gains 50+ rush yards", "easy", False),
    ("late-half-score", "Points in final 2 min of first half", "medium", True),
)

_TEAM_CATALOG = tuple(
    Event(f"{prefix}{number:02}", f"{actor}:{family}", f"{{{actor}}} {pattern}", tier, early)
    for prefix, actor in (("a", "city"), ("b", "opponent"))
    for number, (family, pattern, tier, early) in enumerate(_TEAM_EVENTS, 1)
)
HOUSE_EVENTS = _TEAM_CATALOG + tuple(
    Event(f"c{number:02}", family, label, tier, early)
    for number, (family, label, tier, early) in enumerate(_SHARED_EVENTS, 1)
)
