"""Check the print and static-page contracts with synthetic matchup data."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from pypdf import PdfReader

from bingo.render import prepare_site, render_pdf


EVENTS = (
    "Detroit gains a first down", "Either team makes a field goal", "Lakeside catches a 15-yard pass",
    "Detroit completes 3 passes", "Both teams score in the first half", "Detroit scores a touchdown",
    "Lakeside gains a rushing first down", "Either team punts", "Detroit runs for 10+ yards on one play",
    "Either team converts on 4th down", "Lakeside makes an extra point", "Detroit converts on 3rd down",
    "Lakeside throws a touchdown pass", "Detroit makes a tackle for loss", "Either team takes a timeout",
    "Detroit records a sack", "Lakeside gains a passing first down", "Either team gains 20+ yards on a kickoff return",
    "Detroit makes an extra point", "Lakeside completes 3 passes", "Detroit catches a 20-yard pass",
    "Either team commits a false start", "Either team intercepts a pass", "Lakeside runs 3 plays in the red zone",
)


def synthetic_pack():
    cards = []
    for number in range(10):
        cells = [
            {"id": f"cell-{index}", "text": EVENTS[(index + number) % 24],
             "tier": ("easy", "medium", "stretch")[index % 3]}
            for index in range(24)
        ]
        cells.insert(12, {"id": "free", "text": "FREE", "tier": "free"})
        cards.append({"id": f"card-{number}", "cells": cells})
    return {"schemaVersion": 1, "id": "fixture-1", "matchup": "Detroit at Lakeside",
            "kickoffUtc": "2031-11-02T18:00:00Z", "generatedAtUtc": "2031-10-31T19:00:00Z",
            "mode": "party", "cards": cards}


def locator(id_, matchup, date):
    return {"id": id_, "matchup": matchup, "kickoffUtc": date,
            "pdfUrl": f"/bingo/packs/{id_}.pdf", "jsonUrl": f"/bingo/api/v1/games/{id_}.json"}


class PrintContract(unittest.TestCase):
    def test_same_saved_cells_are_selectable_on_ten_letter_pages(self):
        with TemporaryDirectory() as temp:
            target = Path(temp) / "fixture.pdf"
            render_pdf(synthetic_pack(), target)
            with target.open("rb") as stream:
                pdf = PdfReader(stream)
                self.assertEqual(len(pdf.pages), 10)
                self.assertEqual(pdf.metadata.title, "Detroit Football Bingo Party")
                self.assertEqual(pdf.metadata.subject, "Detroit at Lakeside")
                self.assertEqual(pdf.metadata.creation_date_raw, "D:20311031190000Z")
                for number, page in enumerate(pdf.pages, 1):
                    self.assertEqual(tuple(page.mediabox), (0, 0, 612, 792))
                    extracted = " ".join(page.extract_text().split())
                    self.assertIn(f"CARD {number:02d} / 10", extracted)
                    self.assertIn("Sunday, November 2 · 1:00 p.m. EST", extracted)
                    self.assertIn("FREE", extracted)
                    self.assertIn("Mark when reached", extracted)

    def test_fit_failure_does_not_replace_existing_pdf(self):
        with TemporaryDirectory() as temp:
            target = Path(temp) / "keep.pdf"
            target.write_bytes(b"existing file")
            pack = synthetic_pack()
            pack["cards"][0]["cells"][0]["text"] = "W" * 30
            with self.assertRaisesRegex(ValueError, "cannot fit at 16 pt"):
                render_pdf(pack, target)
            self.assertEqual(target.read_bytes(), b"existing file")


class PageContract(unittest.TestCase):
    def test_page_links_current_and_every_history_pack_from_manifest(self):
        with TemporaryDirectory() as temp:
            destination = Path(temp)
            manifest = {"schemaVersion": 1,
                        "current": locator("current", "Detroit at Lakeside", "2031-11-02T18:00:00Z"),
                        "history": [locator("past", "Detroit vs. Hilltop", "2031-10-26T17:00:00Z")]}
            prepare_site(destination, repository_url="https://github.com/example/football-party", manifest=manifest)
            page = (destination / "index.html").read_text(encoding="utf-8")
            self.assertIn('href="/bingo/packs/current.pdf"', page)
            self.assertIn('href="/bingo/packs/past.pdf"', page)
            self.assertIn('href="https://github.com/example/football-party"', page)
            self.assertIn("Detroit at Lakeside", page)
            self.assertIn("1:00 p.m. EST", page)
            self.assertIn('href="/bingo/assets/bingo.css"', page)
            self.assertTrue((destination / "assets" / "bingo-art.webp").is_file())
            self.assertTrue((destination / "assets" / "Anton-OFL.txt").is_file())
            self.assertNotIn("<script", page)

    def test_no_current_pack_keeps_history_and_has_no_dead_download(self):
        with TemporaryDirectory() as temp:
            destination = Path(temp)
            manifest = {"schemaVersion": 1, "current": None,
                        "history": [locator("past", "Detroit vs. Hilltop", "2031-10-26T17:00:00Z")]}
            prepare_site(destination, repository_url="https://github.com/example/football-party", manifest=manifest)
            page = (destination / "index.html").read_text(encoding="utf-8")
            self.assertIn("The next kickoff is awaiting confirmation.", page)
            self.assertIn('href="/bingo/packs/past.pdf"', page)
            self.assertNotIn("Download all 10 cards", page)

    def test_waiting_page_shows_confirmed_kickoff_and_drop_without_a_pack(self):
        with TemporaryDirectory() as temp:
            destination = Path(temp)
            upcoming = {
                "matchup": "Detroit at Lakeside",
                "kickoffUtc": "2031-11-02T18:00:00Z",
                "dropUtc": "2031-10-31T19:00:00Z",
            }
            prepare_site(destination, repository_url="https://github.com/example/football-party",
                         manifest={"schemaVersion": 1, "current": None, "history": []}, upcoming=upcoming)
            page = (destination / "index.html").read_text(encoding="utf-8")
            self.assertIn("Detroit at Lakeside", page)
            self.assertIn("Sunday, November 2 · 1:00 p.m. EST", page)
            self.assertIn("Friday, October 31 · 3:00 p.m. EDT", page)
            self.assertIn('datetime="2031-10-31T19:00:00Z" data-countdown', page)
            self.assertNotIn("Download all 10 cards", page)

    def test_out_of_scope_download_is_rejected(self):
        invalid = locator("not-here", "Detroit vs. Hilltop", "2031-10-26T18:00:00Z")
        invalid["pdfUrl"] = "/something-else.pdf"
        manifest = {"schemaVersion": 1, "current": invalid, "history": []}
        with TemporaryDirectory() as temp, self.assertRaisesRegex(ValueError, "within the bingo site"):
            prepare_site(Path(temp), repository_url="https://github.com/example/football-party", manifest=manifest)
