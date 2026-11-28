from pathlib import Path
from types import SimpleNamespace
import json
import unittest

from bingo.engine import build_pack, validate_pack
from bingo.market import market_events
from bingo.schedule import load_schedule


def offer(name, line, odds, *, period="game", stat="receiving_yards"):
    return SimpleNamespace(
        family="player:" + name, name=name, stat=stat, side="over",
        period=period, threshold=line, odds=odds, source="private-marker",
    )


class MatchupMarketTest(unittest.TestCase):
    def test_private_odds_select_a_named_bingo_target(self):
        lines = [offer("Casey Example", 19.5, -550), offer("Casey Example", 41.5, -105)]
        player, = market_events(lines)
        self.assertEqual(player.pattern, "Casey Example · 20+ receiving yds")
        self.assertEqual(player.tier, "easy")
        self.assertTrue(player.early)
        self.assertNotIn("private-marker", repr(player))
        first_half, = market_events([offer("Casey Example", 39.5, -300, period="1h")])
        self.assertIn("1H 40+", first_half.pattern)
        self.assertTrue(first_half.early)

    def test_named_pack_projects_only_bingo_fields(self):
        game, = load_schedule(Path(__file__).parents[1] / "data/fixtures/schedule.json")
        names = [f"Casey Example{a}{b}" for a in "ABCDEFG" for b in "ABCDEFG"]
        pool = market_events([offer(name, 19.5, -525) for name in names])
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
