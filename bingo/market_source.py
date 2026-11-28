"""Use the installed desktop adapters on the generator host."""

from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
import logging
import os
import sys

from .engine import build_pack
from .market import market_events
from .release import atomic_write, cache_key, json_bytes, read_json
from .schedule import parse_time, utc_text


LOG = logging.getLogger(__name__)
RETRY = timedelta(hours=6)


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
            return api.load_sgo(event)[1]
    return []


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
    attempt = config.state / "market-attempts" / f"{cache_key(game)}.json"
    last = read_json(attempt)
    kickoff = utc_text(game.kickoff)
    if last and last["kickoffUtc"] == kickoff and now < parse_time(last["attemptedAt"]) + RETRY:
        return None
    atomic_write(attempt, json_bytes({"kickoffUtc": kickoff, "attemptedAt": utc_text(now)}))

    sys.path.insert(0, str(config.desktop_source))
    try:
        from nfl_bingo import backend as api
        from nfl_bingo.secrets import KeyVault
    finally:
        sys.path.pop(0)

    vault = KeyVault(Path(os.environ.get("LOCALAPPDATA", Path.home())) / "NFLPropBingo")
    keys = vault.load()
    service = api.GameService(
        api.LocalStore(config.state / "private-markets"), http=api.HttpJson(timeout=15),
        sgo_key=keys["SportsGameOdds"], propline_key=keys["PropLine"],
    )
    offers = []
    for fetch, source in ((_primary, "primary"), (_backup, "fallback")):
        try:
            offers.extend(fetch(api, service, game))
        except (RuntimeError, ValueError, TypeError, KeyError, OSError) as error:
            LOG.warning("game=%s source=%s market request failed (%s)", game.id, source, type(error).__name__)
        candidates = market_events(offers)
        try:
            pack = build_pack(game, now, city=config.city, preset_version=config.preset_version,
                              events=candidates, **config.weights, **labels)
        except ValueError as error:
            LOG.info("game=%s source=%s named families=%s cannot build: %s", game.id, source, len(candidates), error)
        else:
            LOG.info("game=%s source=%s named families=%s pack validated", game.id, source, len(candidates))
            return {"pack": pack, "marketEvents": [asdict(event) for event in candidates]}
    return None
