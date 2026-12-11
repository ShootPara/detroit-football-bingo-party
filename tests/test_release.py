from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from bingo.config import Config
from bingo.publisher import page_bytes
from bingo.release import cache_key, reconcile, revision_for
from bingo.schedule import load_schedule, utc_text


FIRST_KICKOFF = datetime(2030, 9, 8, 17, tzinfo=UTC)
INTERVAL = timedelta(days=7)
DUE = timedelta(hours=47)


class ReleaseTest(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.config = Config(
            schedule=self.root / "schedule.json",
            state=self.root / "state",
            line_fixture=self.root / "lines.json",
            repository_url="https://github.com/example/game",
        )
        self.rows = [
            {
                "key": f"fixture-{index}",
                "id": f"{(FIRST_KICKOFF + index * INTERVAL).date()}-game",
                "stage": "preseason" if index == 0 else "regular",
                "status": "scheduled",
                "away": "Chicago",
                "home": "Detroit",
                "kickoffUtc": utc_text(FIRST_KICKOFF + index * INTERVAL),
            }
            for index in range(4)
        ]
        example = Path(__file__).resolve().parents[1] / "data/fixtures/matchup-lines.json"
        lines = json.loads(example.read_bytes())["games"][0]["lines"]
        self.config.line_fixture.write_text(json.dumps({"games": [
            {**{key: row[key] for key in ("key", "kickoffUtc", "away", "home")}, "lines": lines}
            for row in self.rows
        ]}))
        self.save_schedule()
        pdf = patch("bingo.render.render_pdf", side_effect=lambda pack, path, **opts: path.write_text(pack["id"]))
        self.render = pdf.start()
        self.addCleanup(pdf.stop)

    def save_schedule(self):
        self.config.schedule.write_text(json.dumps({"games": self.rows}))

    def run_at(self, when, **kwargs):
        receipt, due = reconcile(self.config, clock=lambda: when, **kwargs)
        return receipt, due

    def bundle(self, receipt):
        return self.config.state / "releases" / receipt["revision"]

    def current_pack(self, receipt):
        current = receipt["manifest"]["current"]
        path = current["jsonUrl"].removeprefix("/bingo/")
        return json.loads((self.bundle(receipt) / path).read_bytes())

    def test_missing_or_insufficient_lines_hold_the_current_pack(self):
        data = json.loads(self.config.line_fixture.read_bytes())
        for case in ("wrong kickoff", "sparse", "absent"):
            with self.subTest(case=case):
                if case == "wrong kickoff":
                    rows = [{**data["games"][0], "kickoffUtc": utc_text(FIRST_KICKOFF + INTERVAL)}]
                elif case == "sparse":
                    rows = [{**data["games"][0], "lines": data["games"][0]["lines"][:2]}]
                else:
                    rows = []
                self.config.line_fixture.write_text(json.dumps({"games": rows}))
                receipt, _ = self.run_at(FIRST_KICKOFF - DUE)
                self.assertIsNone(receipt["manifest"]["current"])
                self.assertEqual(self.render.call_count, 0)
                self.assertFalse((self.config.state / "games").exists())

    def test_unpublished_house_preview_cannot_become_a_current_pack(self):
        game = load_schedule(self.config.schedule)[0]
        path = self.config.state / "games" / f"{cache_key(game)}.json"
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"id": game.id, "matchup": game.matchup, "cards": []}))
        fixture = self.config.line_fixture.read_bytes()
        self.config.line_fixture.write_text('{"games":[]}')
        pending, _ = self.run_at(game.due)
        self.assertIsNone(pending["manifest"]["current"])
        self.config.line_fixture.write_bytes(fixture)
        ready, _ = self.run_at(game.due)
        self.assertEqual(ready["manifest"]["current"]["id"], game.id)
        self.assertIn("marketEvents", json.loads(path.read_bytes()))

    def test_due_and_catchup_preserve_the_release(self):
        before, due = self.run_at(FIRST_KICKOFF - DUE - timedelta(seconds=1))
        self.assertEqual(due, FIRST_KICKOFF - DUE)
        self.assertIsNone(before["manifest"]["current"])
        late = due + timedelta(minutes=15)
        receipt, _ = self.run_at(late)
        result = self.current_pack(receipt)
        self.assertEqual(result["generatedAtUtc"], utc_text(late))
        self.assertEqual(self.run_at(late + timedelta(minutes=5))[0], receipt)
        self.assertEqual(self.render.call_count, 1)

    def test_upcoming_reschedule_updates_the_page_with_the_same_empty_manifest(self):
        when = FIRST_KICKOFF - DUE - timedelta(minutes=5)
        first, first_due = self.run_at(when)
        moved = FIRST_KICKOFF + timedelta(hours=2)
        self.rows[0]["kickoffUtc"] = utc_text(moved)
        self.save_schedule()
        second, second_due = self.run_at(when)
        self.assertEqual(first["manifest"], second["manifest"])
        self.assertNotEqual(first["revision"], second["revision"])
        self.assertEqual(second_due - first_due, timedelta(hours=2))
        page = (self.bundle(second) / "index.html").read_text(encoding="utf-8")
        self.assertIn(f'datetime="{utc_text(second_due)}" data-countdown', page)
        self.assertEqual(self.render.call_count, 0)

    def test_withdraws_premature_pack_and_preserves_square_order(self):
        receipt, _ = self.run_at(FIRST_KICKOFF - DUE)
        old = self.current_pack(receipt)
        moved = FIRST_KICKOFF + timedelta(hours=6)
        self.rows[0]["kickoffUtc"] = utc_text(moved)
        self.save_schedule()
        withdrawn, due = self.run_at(FIRST_KICKOFF - DUE + timedelta(minutes=1))
        self.assertIsNone(withdrawn["manifest"]["current"])
        self.assertEqual(due, moved - DUE)
        self.assertFalse((self.bundle(withdrawn) / "packs" / f"{old['id']}.pdf").exists())
        reissued, _ = self.run_at(due)
        revised = self.current_pack(reissued)
        self.assertEqual((revised["cards"], revised["generatedAtUtc"]), (old["cards"], old["generatedAtUtc"]))
        self.assertEqual(revised["kickoffUtc"], utc_text(moved))

    def test_next_drop_archives_stale_prior_packs_and_keeps_only_two(self):
        first, _ = self.run_at(FIRST_KICKOFF - DUE)
        second_due = FIRST_KICKOFF + INTERVAL - DUE
        self.rows[0]["status"] = "in_progress"
        self.save_schedule()
        before, due = self.run_at(second_due - timedelta(seconds=1))
        self.assertEqual(before, first)
        self.assertEqual(due, second_due)

        for index in range(1, len(self.rows)):
            drop = FIRST_KICKOFF + index * INTERVAL - DUE
            receipt, _ = self.run_at(drop)
            manifest = receipt["manifest"]
            self.assertEqual(manifest["current"]["id"], self.rows[index]["id"])
            self.assertEqual(
                [item["id"] for item in manifest["history"]],
                [row["id"] for row in reversed(self.rows[max(0, index - 2):index])],
            )
            self.assertEqual(self.run_at(drop + timedelta(minutes=5))[0], receipt)

        retired = self.rows[0]["id"]
        self.assertFalse((self.bundle(receipt) / "packs" / f"{retired}.pdf").exists())
        self.assertEqual(self.render.call_count, len(self.rows))

    def test_pending_next_drop_still_keeps_previous_pack_downloadable(self):
        first, _ = self.run_at(FIRST_KICKOFF - DUE)
        fixture = self.config.line_fixture.read_bytes()
        self.config.line_fixture.write_text('{"games":[]}')
        second_due = FIRST_KICKOFF + INTERVAL - DUE
        pending, _ = self.run_at(second_due)
        self.assertIsNone(pending["manifest"]["current"])
        self.assertEqual(pending["manifest"]["history"], [first["manifest"]["current"]])
        prior_pdf = first["manifest"]["current"]["pdfUrl"].removeprefix("/bingo/")
        self.assertEqual(
            (self.bundle(pending) / prior_pdf).read_bytes(),
            (self.bundle(first) / prior_pdf).read_bytes(),
        )
        self.assertEqual(pending["upcoming"]["dropUtc"], utc_text(second_due))
        self.config.line_fixture.write_bytes(fixture)
        ready, _ = self.run_at(second_due + timedelta(minutes=5))
        self.assertEqual(ready["manifest"]["current"]["id"], self.rows[1]["id"])
        self.assertEqual(ready["manifest"]["history"], pending["manifest"]["history"])

    def test_during_game_and_two_archives_then_retirement(self):
        receipts = []
        for index, row in enumerate(self.rows):
            kickoff = FIRST_KICKOFF + index * INTERVAL
            published, _ = self.run_at(kickoff - DUE)
            row["status"] = "in_progress"
            self.save_schedule()
            self.assertEqual(self.run_at(kickoff)[0], published)
            row["status"] = "completed"
            self.save_schedule()
            receipts.append(self.run_at(kickoff + timedelta(hours=4))[0])
        final = receipts[-1]
        history = final["manifest"]["history"]
        self.assertEqual([item["id"] for item in history], [row["id"] for row in self.rows[-2:][::-1]])
        self.assertIsNone(final["manifest"]["current"])
        for retired in self.rows[:2]:
            self.assertFalse((self.bundle(final) / "packs" / f"{retired['id']}.pdf").exists())
            self.assertFalse((self.bundle(final) / "api" / "v1" / "games" / f"{retired['id']}.json").exists())
        self.rows.clear()
        self.save_schedule()
        self.assertEqual(self.run_at(FIRST_KICKOFF + 4 * INTERVAL)[0], final)

    def test_cancellation_and_never_backfill(self):
        receipt, _ = self.run_at(FIRST_KICKOFF - DUE)
        self.assertIsNotNone(receipt["manifest"]["current"])
        self.rows[0]["status"] = "canceled"
        self.rows[1]["status"] = "completed"
        self.save_schedule()
        receipt, _ = self.run_at(FIRST_KICKOFF + INTERVAL + timedelta(hours=4))
        self.assertIsNone(receipt["manifest"]["current"])
        self.assertEqual(receipt["manifest"]["history"], [])
        self.assertEqual(self.render.call_count, 1)

    def test_stale_schedule_holds_new_release(self):
        receipt, _ = self.run_at(FIRST_KICKOFF - DUE, refresh=lambda config, now: False)
        self.assertIsNone(receipt["manifest"]["current"])
        self.assertEqual(self.render.call_count, 0)

    def test_render_failure_is_retryable_and_preserves_previous_release(self):
        empty, _ = self.run_at(FIRST_KICKOFF - DUE - timedelta(seconds=1))
        render = self.render.side_effect
        self.render.side_effect = ValueError("cannot fit the word")
        with self.assertRaisesRegex(ValueError, "cannot fit"):
            self.run_at(FIRST_KICKOFF - DUE)
        active = json.loads((self.config.state / "active.json").read_bytes())
        self.assertEqual(active, empty)
        self.render.side_effect = render
        reissued, _ = self.run_at(FIRST_KICKOFF - DUE + timedelta(minutes=1))
        self.assertEqual(self.current_pack(reissued)["generatedAtUtc"], utc_text(FIRST_KICKOFF - DUE))

    def test_misses_cutoff_in_render(self):
        times = iter([FIRST_KICKOFF - timedelta(seconds=1), FIRST_KICKOFF])
        with self.assertRaisesRegex(RuntimeError, "Kickoff passed"):
            reconcile(self.config, clock=lambda: next(times))
        self.assertFalse((self.config.state / "active.json").exists())

    def test_recovers_accepted_publication_after_local_interruption(self):
        class Interrupted:
            def __init__(self):
                self.active = None
                self.verified = 0

            def revision(self):
                return self.active

            def publish(self, directory, hashes, revision, **options):
                self.active = revision
                raise OSError("local session lost")

            def verify(self, hashes, *, retired):
                self.verified += 1

        transport = Interrupted()
        with self.assertRaisesRegex(OSError, "session lost"):
            self.run_at(FIRST_KICKOFF - DUE, publisher=transport)
        self.assertFalse((self.config.state / "active.json").exists())
        receipt, _ = self.run_at(FIRST_KICKOFF + timedelta(minutes=1), publisher=transport)
        self.assertEqual(receipt["revision"], transport.active)
        self.assertIsNotNone(receipt["manifest"]["current"])
        self.assertEqual(transport.verified, 1)
        self.assertFalse((self.config.state / "pending.json").exists())

    def test_edge_markup_normalization_is_narrow(self):
        original = b"<body>Pack</body>"
        payload = (
            b"<script>(function(){function c(){var b=a.contentDocument;"
            b"window.__CF$cv$params={};'/cdn-cgi/challenge-platform/scripts/jsd/main.js';})()</script>"
        )
        self.assertEqual(page_bytes(original.replace(b"</body>", payload + b"</body>")), original)
        unknown = b"<body>Pack<script>window.changed=true</script></body>"
        self.assertEqual(page_bytes(unknown), unknown)
        self.assertEqual(page_bytes(b"<body>Changed</body>"), b"<body>Changed</body>")

    def test_revision_wire_format_is_order_independent(self):
        self.assertEqual(revision_for({"z": "one", "a": "two"}), revision_for({"a": "two", "z": "one"}))
