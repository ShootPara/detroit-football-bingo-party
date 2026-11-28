from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from urllib.error import HTTPError
from unittest import TestCase
from unittest.mock import patch

from bingo.config import Config
from bingo.market_recovery import BUDGETS, MarketRun, RequestFailure
from bingo.market_source import collect_record, fixture_offers
from bingo.release import read_json
from bingo.schedule import load_schedule, utc_text


class RecoveryTest(TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.config = replace(Config.load(root / "config.example.toml"), state=Path(scratch.name))
        self.game, = load_schedule(self.config.schedule)
        self.now = self.game.due
        self.lines = fixture_offers(self.config.line_fixture, self.game)

    def run_state(self, delta=0, **changes):
        return MarketRun(self.config, replace(self.game, **changes), self.now + timedelta(hours=delta))

    def collect(self, run):
        return collect_record(self.config, self.game, run.now, {}, None,
                              SimpleNamespace(sgo_key=True, propline_key=True), run)

    def test_failed_refresh_recovers_private_snapshot_and_survives_restart(self):
        self.run_state().snapshot("primary", self.lines)
        run = self.run_state(6)
        with patch("bingo.market_source._primary", side_effect=RequestFailure("transport_failure")) as primary, patch("bingo.market_source._backup") as secondary:
            first = self.collect(run)
            self.assertEqual(self.collect(self.run_state(6)), first)
            primary.assert_called_once()
            secondary.assert_not_called()
        self.assertEqual(len(first["pack"]["cards"]), 10)
        private = read_json(run.path)["providers"]["primary"]
        self.assertEqual((private["outcome"], private["selection"]), ("transport_failure", "cached"))
        self.assertEqual(private["nextRetryUtc"], utc_text(self.now + timedelta(hours=12)))

    def test_snapshot_age_fixture_and_kickoff_must_match(self):
        self.run_state().snapshot("primary", self.lines)
        self.assertTrue(self.run_state(12).snapshot("primary"))
        for run in (self.run_state(13), self.run_state(-1), self.run_state(home="Atlanta"),
                    self.run_state(key="another"), self.run_state(kickoff=self.game.kickoff + timedelta(minutes=1))):
            self.assertEqual(run.snapshot("primary"), [])

    def test_rate_limit_and_call_budget_survive_restarts(self):
        run = self.run_state()
        self.assertTrue(run.begin("primary"))
        error = HTTPError("https://example.invalid", 429, "", {"Retry-After": "43200"}, None)
        with patch("bingo.market_recovery.OPEN", side_effect=error) as network:
            with self.assertRaises(RequestFailure) as caught:
                run.get("https://example.invalid", "fake")
            run.finish(caught.exception.outcome, caught.exception.retry_at)
            self.assertFalse(self.run_state(11).begin("primary"))
            self.assertTrue(self.run_state(11).begin("secondary"))
            run = self.run_state(12)
            self.assertTrue(run.begin("primary"))
            self.assertEqual(run.entry["calls"], 1)
            run.entry["calls"] = BUDGETS["primary"]
            run.persist()
            with self.assertRaisesRegex(RequestFailure, "budget_exhausted"):
                run.get("https://example.invalid", "fake")
            network.assert_called_once()
        self.assertFalse(self.run_state(20, kickoff=self.game.kickoff + timedelta(days=1)).begin("primary"))
