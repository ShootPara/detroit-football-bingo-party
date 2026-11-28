from pathlib import Path
from dataclasses import replace
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch
import json
import unittest

from bingo.config import Config
from bingo.engine import build_pack, validate_pack
from bingo.market import Line, market_events
from bingo.market_source import build_market_record, fixture_offers, primary_offers
from bingo.schedule import load_schedule


GAME, = load_schedule(Path(__file__).parents[1] / "data/fixtures/schedule.json")


def offer(name, line, odds, *, period="game", stat="receiving_yards", main=True, scope="player", side="over"):
    return Line(f"{scope}:{name}", name, stat, period, side, line, odds, main, "private-marker", "desk")


class MatchupMarketTest(unittest.TestCase):
    def test_quoted_ladder_preserves_exact_mark_and_private_evidence(self):
        lines = [offer("Casey Example", 23.5, -550, main=False), offer("Casey Example", 41.5, -105)]
        player, = market_events(lines, GAME)
        self.assertEqual(player.pattern, "Casey Example · 24+ receiving yds")
        self.assertEqual((player.tier, player.early), ("easy", True))
        self.assertEqual((player.origin, player.observed_line, player.observed_odds),
                         ("quoted-alternate", 23.5, -550))
        # A ladder of harder alternates never licenses an invented easier step.
        hard, = market_events([replace(lines[0], threshold=50.5, odds=300), lines[1]], GAME)
        self.assertEqual((hard.origin, hard.pattern), ("quoted-main", "Casey Example · 42+ receiving yds"))

    def test_derived_receptions_and_exact_halftime_under(self):
        base = offer("Casey Example", 5.5, -110, stat="receiving_receptions")
        player, = market_events([base], GAME)
        self.assertEqual(player.pattern, "Casey Example · 4+ catches")
        self.assertEqual((player.origin, player.tier, player.observed_line, player.observed_odds),
                         ("editorial", "easy", 5.5, -110))
        self.assertFalse(market_events([replace(base, side="under")], GAME))
        under, = market_events([replace(base, period="1h", side="under", threshold=3)], GAME)
        self.assertIn("≤2 catches at halftime", under.pattern)
        self.assertTrue(under.early)
        self.assertEqual(under.origin, "quoted-main")
        self.assertFalse(market_events([replace(base, odds=900)], GAME))

    def test_city_game_and_drive_scope_preserve_the_stat(self):
        lines = [offer("Detroit Example", 21.5, -480, stat="points", scope="team"),
                 offer("Combined", 30.5, -510, stat="points", scope="game"),
                 offer("Chicago Example", 45.5, -550, stat="longestDrive_yards", scope="team"),
                 offer("Another City Example", 4.5, -110, stat="points", scope="team")]
        labels = {e.pattern for e in market_events(lines, GAME)}
        self.assertEqual(labels, {"Detroit · 22+ points", "Combined · 31+ points",
                                  "Chicago · 46+ yds on one drive"})

    def test_primary_supplement_reads_only_explicit_period_and_drive_lines(self):
        class Original:
            @staticmethod
            def load_sgo(event):
                return {}, []
        quote = {"statID": "points", "sideID": "under", "periodID": "1h", "betTypeID": "ou",
                 "statEntityID": "home", "byBookmaker": {"fixture": {"odds": "-500", "overUnder": "7.5"}}}
        raw = {"teams": {"home": {"names": {"long": "Detroit Example"}}},
               "odds": {"a": quote, "b": {**quote, "periodID": "game"},
                        "c": {**quote, "statID": "longestDrive_plays", "sideID": "over"},
                        "d": {**quote, "statID": "longestDrive_yards", "cancelled": True}}}
        lines = primary_offers(Original, raw)
        self.assertEqual(len(lines), 2)
        self.assertEqual({e.stat for e in market_events(lines, GAME)}, {"points", "longestDrive_plays"})

    def test_secondary_augments_only_a_sparse_primary(self):
        folder = Path(__file__).parents[1] / "data/fixtures"
        offers = fixture_offers(folder / "matchup-lines.json", GAME)
        desktop = SimpleNamespace(backend=Mock())
        vault = Mock()
        vault.return_value.load.return_value = {"SportsGameOdds": "fixture", "PropLine": "fixture"}
        modules = {"nfl_bingo": desktop, "nfl_bingo.secrets": SimpleNamespace(KeyVault=vault)}
        with TemporaryDirectory() as folder, patch.dict("sys.modules", modules):
            root = Path(folder)
            config = Config(root / "schedule", root / "state", "example", desktop_source=root)
            with patch("bingo.market_source._primary", return_value=offers[:15]), \
                    patch("bingo.market_source._backup", return_value=offers[15:]) as secondary:
                record = build_market_record(config, GAME, GAME.due, {})
                self.assertEqual(len(record["pack"]["cards"]), 10)
                secondary.assert_called_once()
            with patch("bingo.market_source._primary", return_value=offers), \
                    patch("bingo.market_source._backup") as secondary:
                other = replace(config, state=root / "other")
                self.assertIsNotNone(build_market_record(other, GAME, GAME.due, {}))
                secondary.assert_not_called()

    def test_named_pack_projects_only_bingo_fields(self):
        game, = load_schedule(Path(__file__).parents[1] / "data/fixtures/schedule.json")
        names = [f"Casey Example{a}{b}" for a in "ABCDEFG" for b in "ABCDEFG"]
        pool = market_events([offer(name, 19.5, -525) for name in names], game)
        pack = build_pack(game, game.due, events=pool)
        validate_pack(pack, game=game, market_events=pool)
        self.assertEqual(len(pack["cards"]), 10)
        for card in pack["cards"]:
            for cell in card["cells"]:
                self.assertEqual(set(cell), {"id", "text", "tier"})
                if cell["id"] != "free":
                    self.assertTrue(cell["text"].startswith("Casey Example"))
        serialized = json.dumps(pack)
        self.assertNotIn("private-marker", serialized)
        self.assertNotIn("-525", serialized)
        with self.assertRaisesRegex(ValueError, "need at least"):
            build_pack(game, game.due, events=pool[:5])
