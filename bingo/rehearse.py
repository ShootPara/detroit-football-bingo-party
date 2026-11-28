"""Run an isolated full-render rehearsal and read back the configured live release."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from pypdf import PdfReader

from .config import Config
from .publisher import Publisher
from .release import atomic_write, file_hashes, json_bytes, read_json, reconcile, revision_for
from .schedule import load_schedule, utc_text


class InterruptedPublisher:
    def __init__(self):
        self.active = None
        self.hashes = {}
        self.writes = 0
        self.verified = False
        self.interrupt = False

    def revision(self):
        return self.active

    def publish(self, directory, hashes, revision, **options):
        self.hashes = file_hashes(directory)
        if self.hashes != hashes or revision_for(hashes) != revision:
            raise ValueError("Staged release hash mismatch")
        self.active = revision
        self.writes += 1
        if self.interrupt:
            raise ConnectionResetError("simulated lost acknowledgement")

    def verify(self, hashes, *, retired):
        if self.hashes != hashes:
            raise ValueError("Recovered release hash mismatch")
        self.verified = True


def rehearse(config):
    root = Path(__file__).resolve().parents[1]
    with TemporaryDirectory() as scratch:
        demo = replace(Config.load(root / "config.example.toml"), state=Path(scratch))
        schedule = read_json(demo.schedule)
        snapshot = read_json(demo.line_fixture)
        demo = replace(demo, schedule=demo.state / "schedule.json", line_fixture=demo.state / "lines.json")
        atomic_write(demo.schedule, json_bytes(schedule))
        atomic_write(demo.line_fixture, json_bytes(snapshot))
        prior, = load_schedule(demo.schedule)
        remote = InterruptedPublisher()
        first, _ = reconcile(demo, clock=lambda: prior.due, publisher=remote)
        old_locator = first["manifest"]["current"]
        old_paths = [old_locator[key].removeprefix(demo.base_path) for key in ("jsonUrl", "pdfUrl")]
        old_hashes = {path: remote.hashes[path] for path in old_paths}
        schedule["games"][0]["status"] = "completed"
        kickoff = prior.kickoff + timedelta(days=7)
        new_row = dict(schedule["games"][0], key="second-fixture", id=f"{kickoff.date()}-game",
                       kickoffUtc=utc_text(kickoff), status="scheduled")
        schedule["games"].append(new_row)
        snapshot["games"].append(dict(snapshot["games"][0], key=new_row["key"], kickoffUtc=new_row["kickoffUtc"]))
        atomic_write(demo.schedule, json_bytes(schedule))
        atomic_write(demo.line_fixture, json_bytes(snapshot))
        _, game = load_schedule(demo.schedule)
        remote.interrupt = True
        try:
            reconcile(demo, clock=lambda: game.due, publisher=remote)
        except ConnectionResetError:
            pass
        if read_json(demo.state / "active.json") != first:
            raise RuntimeError("Previous acknowledged release lost during interruption")
        receipt, _ = reconcile(demo, clock=lambda: game.due + timedelta(minutes=5), publisher=remote)
        directory = demo.state / "releases" / receipt["revision"]
        locator = receipt["manifest"]["current"]
        pages = len(PdfReader(directory / locator["pdfUrl"].removeprefix(demo.base_path)).pages)
        if pages != 10 or remote.writes != 2 or not remote.verified:
            raise RuntimeError("Interrupted publication rehearsal failed")
        if receipt["manifest"]["history"] != [old_locator] or any(remote.hashes[k] != v for k, v in old_hashes.items()):
            raise RuntimeError("Archived game files changed during recovery")

    sys.path.insert(0, str(config.desktop_source))
    try:
        from nfl_bingo.secrets import KeyVault
        keys = KeyVault(Path(os.environ["LOCALAPPDATA"]) / "NFLPropBingo").load()
        if not all(keys.get(name) for name in ("SportsGameOdds", "PropLine")):
            raise ValueError("Scheduled account missing provider credential")
    finally:
        sys.path.pop(0)
    live = Publisher(config.publish_url, config.token_file)
    receipt = read_json(config.state / "active.json")
    if live.revision() != receipt["revision"]:
        raise ValueError("Live revision differs from acknowledged release")
    live.verify(file_hashes(config.state / "releases" / receipt["revision"]), retired=[])
    print(json.dumps({"verifiedAtUtc": utc_text(datetime.now(UTC)), "pdfPages": pages,
                      "rehearsalUploads": remote.writes, "archivePreserved": True, "recovered": remote.verified,
                      "credentialsReadable": True, "verifiedLiveRevision": receipt["revision"]}))


if __name__ == "__main__":
    rehearse(Config.load(Path(sys.argv[1]).resolve()))
