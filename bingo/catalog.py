"""Private square metadata and historical catalogs for reading saved cards."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Event:
    id: str
    family: str
    pattern: str
    tier: str
    early: bool

    origin: str | None = None
    source: str | None = None
    sportsbook: str | None = None
    stat: str | None = None
    period: str | None = None
    side: str | None = None
    observed_line: float | None = None
    observed_odds: int | None = None

    def text(self, city: str, opponent: str) -> str:
        return self.pattern.format(city=city, opponent=opponent)


# Longer milestones in the same team/stat family are mutually exclusive.
# Early means a plausible first-half hit, even when the event can happen later.
_LEGACY_TEAM_EVENTS = (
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
_LEGACY_SHARED_EVENTS = (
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

# A threshold can be marked as it is reached. Use team or one-player box-score
# stats first, with a few drive milestones guests can tally as they watch.
PRESET_VERSION = "3"
_TEAM_MILESTONES = (
    ("pass-count", "completes 8 passes", "easy", True),
    ("pass-yards", "reaches 60 passing yds", "easy", True),
    ("rush-attempts", "runs the ball 10 times", "easy", True),
    ("rush-yards", "reaches 35 rushing yds", "easy", True),
    ("first-downs", "gets 7 first downs", "easy", True),
    ("third-down", "converts 2 third downs", "easy", True),
    ("points", "scores 10 points", "easy", True),
    ("red-zone", "makes 2 red-zone trips", "easy", False),
    ("player-catches", "player makes 3 catches", "easy", True),
    ("player-rec-yards", "player reaches 25 receiving yds", "easy", True),
    ("player-rush-yards", "player reaches 30 rushing yds", "easy", True),
    ("player-carries", "player gets 6 carries", "easy", True),
    ("receiver-count", "has 4 players with a catch", "easy", True),
    ("long-runs", "gains 8+ yds on 2 runs", "easy", True),
    ("long-passes", "completes 2 passes of 15+ yds", "easy", True),
    ("drive-passes", "completes 4 passes on one drive", "easy", True),
    ("drive-first-downs", "gets 3 first downs on one drive", "easy", True),
    ("third-down-stops", "gets 3 third-down stops", "easy", True),
    ("sacks", "records 2 sacks", "medium", False),
    ("field-goals", "makes 2 field goals", "medium", False),
    ("third-down", "converts 4 third downs", "medium", False),
    ("player-catches", "player makes 5 catches", "medium", False),
    ("points", "scores 24 points", "stretch", False),
)
_SHARED_MILESTONES = (
    ("early-long-drives", "2 first-half drives gain 45+ yds", "easy", True),
    ("clock-drives", "2 drives use 4+ game-clock min", "easy", False),
    ("big-plays", "2 offensive plays gain 30+ yds", "medium", False),
    ("takeaways", "2 combined takeaways", "medium", False),
    ("td-scorers", "3 different players score a TD", "medium", False),
    ("many-play-drives", "2 drives last 10+ plays", "easy", False),
    ("offensive-plays", "Both teams run 25+ offensive plays", "easy", False),
    ("fourth-down", "2 fourth downs are converted", "medium", False),
)


def _catalog(team_events, shared_events, prefixes):
    team = tuple(
        Event(f"{prefix}{number:02}", f"{actor}:{family}", f"{{{actor}}} {pattern}", tier, early)
        for prefix, actor in zip(prefixes[:2], ("city", "opponent"))
        for number, (family, pattern, tier, early) in enumerate(team_events, 1)
    )
    shared = tuple(
        Event(f"{prefixes[2]}{number:02}", family, label, tier, early)
        for number, (family, label, tier, early) in enumerate(shared_events, 1)
    )
    return team + shared


# Keep the saved first-edition cells valid for existing packs and kickoff edits.
LEGACY_HOUSE_EVENTS = _catalog(_LEGACY_TEAM_EVENTS, _LEGACY_SHARED_EVENTS, "abc")
HOUSE_EVENTS = _catalog(_TEAM_MILESTONES, _SHARED_MILESTONES, "def")
