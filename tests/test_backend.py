import copy
import json
import random
import tempfile
import unittest
from collections import Counter
from dataclasses import replace
from datetime import timedelta
from itertools import combinations
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

from bingo.catalog import HOUSE_EVENTS, LEGACY_HOUSE_EVENTS
from bingo.engine import FREE, _choose_cards, build_pack, validate_pack
from bingo.market import market_events
from bingo.market_source import fixture_offers
from bingo.schedule import load_schedule, parse_schedule, parse_time, utc_text

FIXTURES = Path(__file__).resolve().parents[1] / "data" / "fixtures"
SCHEDULE = FIXTURES / "schedule.json"
GAME, = load_schedule(SCHEDULE)
POOL = market_events(fixture_offers(FIXTURES / "matchup-lines.json", GAME), GAME)
EVENTS = {event.id: event for event in POOL}


class ScheduleTests(unittest.TestCase):
    def test_stages_statuses_and_elapsed_dst_window(self):
        row = json.loads(SCHEDULE.read_text(encoding="utf-8-sig"))["games"][0]
        detroit = ZoneInfo("America/Detroit")
        kickoff = parse_time("2030-11-03T18:00:00Z")
        self.assertEqual(-5, kickoff.astimezone(detroit).utcoffset().total_seconds() / 3600)
        for stage in ("preseason", "regular", "postseason"):
            with self.subTest(stage=stage):
                game, = parse_schedule({"games": [{**row, "stage": stage, "kickoffUtc": utc_text(kickoff)}]})
                self.assertEqual(timedelta(hours=47), game.kickoff - game.due)
                self.assertEqual(-4, game.due.astimezone(detroit).utcoffset().total_seconds() / 3600)
                self.assertEqual("2030-11-01T19:00:00Z", utc_text(game.due))
        for status in ("tbd", "postponed", "canceled"):
            with self.subTest(status=status):
                game, = parse_schedule({"games": [{**row, "status": status, "kickoffUtc": None}]})
                self.assertIsNone(game.due)
                with self.assertRaisesRegex(ValueError, "confirmed fixture"):
                    build_pack(game, kickoff, events=())
        self.assertEqual([], parse_schedule({"games": []}))

    def test_schedule_rejects_unconfirmed_and_non_neutral_input(self):
        row = json.loads(SCHEDULE.read_text(encoding="utf-8-sig"))["games"][0]
        cases = (
            ([{**row, "kickoffUtc": None}], "no kickoff"),
            ([{**row, "status": "tbd"}], "must be null"),
            ([{**row, "away": "Chicago Team"}], "allowlist"),
            ([{**row, "home": "Detroit Gridiron"}], "allowlist"),
            ([{**row, "home": "Miami"}], "configured city"),
            ([{**row, "id": "private-source-id"}], "neutral"),
            ([row, {**row, "key": "another-key"}], "duplicate"),
            ([{**row, "stage": "bye"}], "stage"),
        )
        for rows, message in cases:
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    parse_schedule({"games": rows})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "invalid.json"
            path.write_text('{"games":[', encoding="utf-8")
            with self.assertRaises(json.JSONDecodeError):
                load_schedule(path)


class PackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.game, = load_schedule(SCHEDULE)
        cls.pack = build_pack(cls.game, cls.game.due, events=POOL)

    def test_no_network_and_repeatable_after_schedule_change(self):
        with patch("urllib.request.urlopen", side_effect=AssertionError("network use")):
            with patch("socket.create_connection", side_effect=AssertionError("network use")):
                self.assertEqual(self.pack, build_pack(self.game, self.game.due, events=POOL))
        later = replace(self.game, kickoff=self.game.kickoff + timedelta(days=1))
        changed = build_pack(later, later.due + timedelta(minutes=11), events=POOL)
        self.assertEqual(self.pack["cards"], changed["cards"])
        self.assertNotEqual(self.pack["kickoffUtc"], changed["kickoffUtc"])
        self.assertNotEqual(self.pack["generatedAtUtc"], changed["generatedAtUtc"])
        self.assertNotEqual(self.pack["cards"], build_pack(self.game, self.game.due, events=POOL, preset_version="custom")["cards"])

    def test_full_pack_tiers_spread_and_pairs(self):
        validate_pack(self.pack, game=self.game, market_events=POOL)
        self.assertEqual(10, len(self.pack["cards"]))
        self.assertEqual(
            {"schemaVersion", "id", "matchup", "kickoffUtc", "generatedAtUtc", "mode", "cards"},
            set(self.pack),
        )
        self.assertEqual("Chicago at Detroit", self.pack["matchup"])
        self.assertNotIn(self.game.key, json.dumps(self.pack))
        tier_totals = Counter()
        all_families = []
        for card in self.pack["cards"]:
            with self.subTest(card=card["id"]):
                cells = card["cells"]
                self.assertEqual(25, len(cells))
                self.assertEqual(FREE, cells[12])
                events = [EVENTS[cell["id"]] for cell in cells if cell["id"] != "free"]
                tiers = Counter(event.tier for event in events)
                tier_totals.update(tiers)
                self.assertGreaterEqual(tiers["easy"], 16)
                self.assertLessEqual(tiers["stretch"], 2)
                self.assertGreaterEqual(sum(event.early for event in events), 8)
                for offset in range(5):
                    for line in (cells[5 * offset:5 * offset + 5], cells[offset::5]):
                        self.assertGreaterEqual(sum(cell["tier"] == "easy" for cell in line), 2)
                        self.assertTrue(any(EVENTS[cell["id"]].early for cell in line if cell["id"] != "free"))
                families = {event.family for event in events}
                self.assertEqual(24, len(families))
                all_families.append(families)
        self.assertEqual({"easy", "medium", "stretch"}, set(tier_totals))
        overlap = [len(first & second) for first, second in combinations(all_families, 2)]
        self.assertEqual(45, len(overlap))
        self.assertLessEqual(max(overlap), 20)

    def test_new_pack_uses_tracked_milestones_and_saved_packs_remain_valid(self):
        current = [cell for card in self.pack["cards"] for cell in card["cells"] if cell != FREE]
        self.assertTrue(all(cell["id"] in EVENTS for cell in current))
        labels = {cell["text"] for cell in current}
        self.assertTrue(any("on one drive" in label for label in labels))
        self.assertTrue(any(label.startswith("Combined") for label in labels))
        self.assertTrue(any(label.startswith("Detroit") for label in labels))
        self.assertTrue(any(label.startswith("Chicago") for label in labels))
        for version, catalog in (("1", LEGACY_HOUSE_EVENTS), ("2", HOUSE_EVENTS)):
            with self.assertRaisesRegex(ValueError, "line evidence"):
                build_pack(self.game, self.game.due, events=catalog)
            previous = copy.deepcopy(self.pack)
            boards = _choose_cards(catalog, random.Random(version), {"easy": 10, "medium": 3, "stretch": 0.5})
            for card, board in zip(previous["cards"], boards):
                card["cells"] = [
                    {"id": event.id, "tier": event.tier, "text": event.text("Detroit", "Chicago")}
                    if event else FREE for event in board
                ]
            validate_pack(previous, game=self.game)

    def test_28_family_fixture_rejects_before_search(self):
        offers = fixture_offers(FIXTURES / "28-families.json", self.game)
        subset = market_events(offers, self.game)
        self.assertEqual(28, len({event.family for event in subset}))
        with self.assertRaisesRegex(ValueError, "at least 29 eligible families, found 28"):
            build_pack(self.game, self.game.due, events=subset)

    def test_public_projection_rejects_leaks_and_bad_cards(self):
        cases = [
            (lambda pack: pack.update(source="fixture-only"), "pack fields"),
            (lambda pack: pack.update(matchup="Chicago Team at Detroit"), "allowlist"),
            (lambda pack: pack["cards"][0]["cells"][0].update(text="Unreviewed text"), "invalid square"),
            (lambda pack: pack["cards"][0]["cells"][0].update(privateId="internal"), "invalid square"),
            (lambda pack: pack["cards"][0]["cells"][12].update(tier="easy"), "board structure"),
            (lambda pack: pack["cards"][0]["cells"].__setitem__(1, pack["cards"][0]["cells"][0]), "nested family"),
            (lambda pack: pack["cards"][1].update(cells=pack["cards"][0]["cells"]), "shares more than twenty"),
        ]
        for mutate, message in cases:
            with self.subTest(message=message):
                invalid = copy.deepcopy(self.pack)
                mutate(invalid)
                with self.assertRaisesRegex(ValueError, message):
                    validate_pack(invalid, market_events=POOL)

    def test_one_configured_tier_can_be_disabled(self):
        pack = build_pack(self.game, self.game.due, events=POOL, stretch_weight=0)
        self.assertFalse(any(cell["tier"] == "stretch" for card in pack["cards"] for cell in card["cells"]))
        validate_pack(pack, market_events=POOL)
        with self.assertRaisesRegex(ValueError, "finite numbers"):
            build_pack(self.game, self.game.due, events=POOL, easy_weight=float("nan"))


if __name__ == "__main__":
    unittest.main()
