"""Build an offline pack or reconcile a complete static release."""

import argparse
from datetime import UTC, datetime
from pathlib import Path
import logging
import sys

from .config import Config
from .market_source import fixture_offers, record_from_offers
from .publisher import Publisher
from .release import BusyReconciliation, atomic_write, json_bytes, reconcile, schedule_games
from .schedule import parse_time, utc_text


def run():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("build-json", help="write one eligible game as JSON for offline checks")
    demo.add_argument("--id", required=True)
    demo.add_argument("--now", required=True, type=parse_time)
    demo.add_argument("--out", required=True, type=Path)
    release = commands.add_parser("reconcile", help="stage and optionally publish one complete release")
    release.add_argument("--now", type=parse_time, help="fixed time for an offline fixture")
    release.add_argument("--rebuild", action="store_true", help="rebuild the approved templates and assets")
    args = parser.parse_args()
    config = Config.load(args.config.resolve())

    if args.command == "build-json":
        if config.publish_url or not config.line_fixture:
            parser.error("build-json requires an offline fixture configuration")
        game = next((game for game in schedule_games(config) if game.id == args.id), None)
        if game is None or game.status != "scheduled" or not game.due <= args.now < game.kickoff:
            parser.error("fixture game must be confirmed and between due time and kickoff")
        labels = {"allowed_cities": config.allowed_cities} if config.allowed_cities else {}
        offers = fixture_offers(config.line_fixture, game)
        pack = record_from_offers(config, game, args.now, labels, offers)["pack"]
        atomic_write(args.out, json_bytes(pack))
        print(args.out.resolve())
        return

    if args.now and (config.publish_url):
        parser.error("--now is available for offline fixtures only")
    publisher = Publisher(config.publish_url, config.token_file) if config.publish_url else None
    now = args.now or None
    receipt, due = reconcile(config, clock=lambda: now or datetime.now(UTC), publisher=publisher, rebuild=args.rebuild)
    output = {
        **receipt,
        "bundle": str(config.state / "releases" / receipt["revision"]),
        "nextDueUtc": utc_text(due) if due else None,
    }
    sys.stdout.buffer.write(json_bytes(output))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        run()
    except BusyReconciliation:
        sys.exit(75)
    except (OSError, RuntimeError, ValueError) as error:
        logging.error("%s", error)
        sys.exit(1)
