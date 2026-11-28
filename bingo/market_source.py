"""Use the installed desktop adapters on the generator host."""

from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
import logging
import os
import sys

from .engine import build_pack
from .market import DRIVE_STATS, STATS, Line, market_events
from .release import read_json
from .market_recovery import MarketRun, RequestFailure
from .schedule import parse_time, utc_text


LOG = logging.getLogger(__name__)


def _same_game(away, home, kickoff, game):
    return (
        str(away).casefold().startswith(game.away.casefold() + " ")
        and str(home).casefold().startswith(game.home.casefold() + " ")
        and datetime.fromisoformat(str(kickoff).replace("Z", "+00:00")) == game.kickoff
    )


def _primary(api, service, game):
    if not service.sgo_key:
        return []
    payload = service.http.get(api.SGO_URL, service.sgo_key, {
        "leagueID": "NFL", "type": "match", "started": "false", "limit": "20",
        "startsAfter": utc_text(game.kickoff - timedelta(minutes=5)),
        "startsBefore": utc_text(game.kickoff + timedelta(minutes=5)),
        "includeAltLines": "true",
    })
    for event in api.as_list(payload):
        meta = api.sgo_meta(event)
        if _same_game(meta["away"], meta["home"], meta["kickoff"], game):
            return primary_offers(api, event)
    return []


def primary_offers(api, event):
    """Extend the installed over-only adapter for measured drives and halftime limits."""
    offers = list(api.load_sgo(event)[1])
    for row in event.get("odds", {}).values():
        stat, period, side = row.get("statID"), row.get("periodID"), row.get("sideID")
        if (row.get("betTypeID") != "ou" or row.get("cancelled") or row.get("ended")
                or period not in {"game", "1h"} or stat not in STATS):
            continue
        if not (side == "under" and period == "1h" or side == "over" and stat in DRIVE_STATS):
            continue
        entity = row.get("statEntityID")
        if entity in {"away", "home"}:
            scope, name = "team", event["teams"][entity]["names"]["long"]
        elif entity == "all":
            scope, name = "game", "Combined"
        elif entity in event.get("players", {}):
            scope, name = "player", event["players"][entity].get("name")
        else:
            continue
        if not name:
            continue
        for book, main in (row.get("byBookmaker") or {}).items():
            if not isinstance(main, dict) or main.get("available") is False:
                continue
            for index, quote in enumerate([main, *(main.get("altLines") or [])]):
                if not isinstance(quote, dict) or quote.get("available") is False:
                    continue
                try:
                    line, price = float(quote["overUnder"]), int(quote["odds"])
                except (ValueError, KeyError, TypeError):
                    continue
                offers.append(Line(scope + ":" + entity, name, stat, period, side, line, price,
                                   index == 0, "SportsGameOdds", book))
    return offers


def fixture_offers(path, game):
    for snapshot in read_json(path, {}).get("games", []):
        if (snapshot["key"], snapshot["away"], snapshot["home"], parse_time(snapshot["kickoffUtc"])) == (
                game.key, game.away, game.home, game.kickoff):
            return [Line(**row, source="synthetic", sportsbook="fixture") for row in snapshot["lines"]]
    return []


def record_from_offers(config, game, now, labels, offers):
    candidates = market_events(offers, game)
    pack = build_pack(game, now, city=config.city, preset_version=config.preset_version,
                      events=candidates, **config.weights, **labels)
    return {"pack": pack, "marketEvents": [asdict(event) for event in candidates]}


def _backup(api, service, game):
    if not service.propline_key:
        return []
    for item in api.as_list(service.http.get(api.PL_EVENTS, service.propline_key)):
        if _same_game(item.get("away_team"), item.get("home_team"), item.get("commence_time"), game):
            match = api.Game(game.id, item["away_team"], item["home_team"], item["commence_time"])
            service.store.save("pl-event-id", match.id, item)
            return service._load_backup(match, refresh=True)[0]
    return []


def build_market_record(config, game, now, labels):
    if config.line_fixture:
        try:
            return record_from_offers(config, game, now, labels, fixture_offers(config.line_fixture, game))
        except ValueError as error:
            LOG.info("game=%s synthetic fixture cannot build: %s", game.id, error)
            return None
    if not config.desktop_source:
        LOG.warning("game=%s missing configured matchup line source", game.id)
        return None
    if not game.due <= now < game.kickoff:
        return None
    run = MarketRun(config, game, now)
    sys.path.insert(0, str(config.desktop_source))
    try:
        from nfl_bingo import backend as api
        from nfl_bingo.secrets import KeyVault
    finally:
        sys.path.pop(0)

    vault = KeyVault(Path(os.environ.get("LOCALAPPDATA", Path.home())) / "NFLPropBingo")
    try:
        keys = vault.load()
    except (OSError, ValueError, RuntimeError):
        LOG.warning("game=%s outcome=credential_unavailable", game.id)
        keys = {"SportsGameOdds": "", "PropLine": ""}
    service = api.GameService(
        api.LocalStore(config.state / "private-markets"), http=run,
        sgo_key=keys["SportsGameOdds"], propline_key=keys["PropLine"],
    )
    return collect_record(config, game, now, labels, api, service, run)


def collect_record(config, game, now, labels, api, service, run):
    offers = []
    for fetch, source in ((_primary, "primary"), (_backup, "secondary")):
        previous = run.snapshot(source)
        fresh = []
        if run.begin(source):
            try:
                fresh = fetch(api, service, game)
            except RequestFailure as error:
                run.finish(error.outcome, error.retry_at)
            except (RuntimeError, ValueError, TypeError, KeyError, OSError) as error:
                run.finish("insufficient_coverage" if "no supported" in str(error) or "no eligible" in str(error) else "adapter_failure")
            else:
                configured = service.sgo_key if source == "primary" else service.propline_key
                run.finish("received" if fresh else "insufficient_coverage" if configured else "credential_unavailable")
        # A sparse refresh must not overwrite the last usable snapshot before validation.
        for rows in (fresh, previous):
            if not rows:
                continue
            try:
                record = record_from_offers(config, game, now, labels, offers + rows)
            except ValueError:
                continue
            if rows is fresh:
                run.snapshot(source, fresh)
            run.entry["selection"] = "fresh" if rows is fresh else "cached"
            run.persist()
            return record
        if fresh and len(market_events(fresh, game)) >= len(market_events(previous, game)):
            run.snapshot(source, fresh)
            previous = fresh
        offers.extend(previous)
        if run.entry.get("outcome") == "received":
            run.finish("insufficient_coverage")
    return None
