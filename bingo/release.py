"""Reconcile confirmed games into one immutable static release."""

from contextlib import contextmanager
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
import logging
import json
import os
import shutil

from .catalog import Event
from .engine import validate_pack
from .schedule import CONFIRMED_STATUSES, load_schedule, utc_text


LOG = logging.getLogger(__name__)
EMPTY = {"schemaVersion": 1, "current": None, "history": []}


class BusyReconciliation(RuntimeError):
    pass


def json_bytes(value):
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode()


def read_json(path, default=None):
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        return default


def atomic_write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as file:
        pending = Path(file.name)
        try:
            file.write(payload)
            file.flush()
            os.fsync(file.fileno())
        except BaseException:
            file.close()
            pending.unlink(missing_ok=True)
            raise
    try:
        os.replace(pending, path)
    finally:
        pending.unlink(missing_ok=True)


@contextmanager
def state_lock(state):
    state.mkdir(parents=True, exist_ok=True)
    with (state / "reconcile.lock").open("a+b") as file:
        try:
            if os.name == "nt":
                import msvcrt
                file.seek(0)
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as error:
            raise BusyReconciliation("A reconciliation is already running") from error
        yield


def schedule_games(config):
    settings = {"city": config.city}
    if config.allowed_cities is not None:
        settings["allowed_cities"] = config.allowed_cities
    return load_schedule(config.schedule, **settings)


def cache_key(game):
    return sha256(game.key.encode()).hexdigest()


def game_pack(config, game, now, *, create):
    city_settings = {"allowed_cities": config.allowed_cities} if config.allowed_cities else {}
    path = config.state / "games" / f"{cache_key(game)}.json"
    record = read_json(path)
    if record:
        pack = record.get("pack", record)
        # A raw house preview may predate the line-backed release. Only an
        # acknowledged older edition may be carried forward for publication.
        unpublished_preview = create and "cards" in record
        synthetic_live = (config.desktop_source or config.publish_url) and any(
            event.get("source") == "synthetic" for event in record.get("marketEvents", ())
        )
        if unpublished_preview or synthetic_live or pack["matchup"] != game.matchup:
            record = None
    if record is None:
        if not create:
            return None
        from .market_source import build_market_record

        record = build_market_record(config, game, now, city_settings)
        if record is None:
            return None
        atomic_write(path, json_bytes(record))
        delay = int((now - game.due).total_seconds())
        LOG.info("game=%s due=%s result=validated delay_seconds=%s", game.key, utc_text(game.due), delay)
        return record["pack"]
    pack = record.get("pack", record)
    events = [Event(**event) for event in record["marketEvents"]] if "marketEvents" in record else None
    if pack["id"] != game.id:
        raise ValueError("The public ID for a saved game changed")
    pack = {**pack, "kickoffUtc": utc_text(game.kickoff), "matchup": game.matchup}
    validate_pack(pack, game=game, city=config.city, market_events=events, **city_settings)
    return pack


def locator(pack, base):
    id_ = pack["id"]
    return {
        "id": id_,
        "matchup": pack["matchup"],
        "kickoffUtc": pack["kickoffUtc"],
        "jsonUrl": f"{base}api/v1/games/{id_}.json",
        "pdfUrl": f"{base}packs/{id_}.pdf",
    }


def make_plan(config, games, now, previous, *, allow_new=True, visible_since=None):
    previous_current = previous["current"]
    previous_history = {item["id"]: item for item in previous["history"]}
    current_id = previous_current["id"] if previous_current else None
    previous_ids = previous_history.keys() | ({current_id} if current_id else set())
    known = {game.id: game for game in games}

    next_game = min(
        (game for game in games if game.status == "scheduled" and game.kickoff and game.kickoff > now),
        key=lambda game: (game.kickoff, game.id),
        default=None,
    )
    next_due = next_game.due if next_game and next_game.due > now else None
    next_window_open = next_game is not None and next_due is None

    history = []
    for game in games:
        if (game.id not in previous_ids or game.status not in CONFIRMED_STATUSES
                or not game.kickoff or game.kickoff > now):
            continue
        archived_kickoff = previous_history.get(game.id, {}).get("kickoffUtc")
        if game.status != "completed" and archived_kickoff != utc_text(game.kickoff):
            continue
        pack = game_pack(config, game, now, create=False)
        if pack is not None:
            history.append(pack)
    # A source may roll into the next season and omit previously published games.
    # Keep those archives from the last release; cancellations must be explicit.
    for id_ in previous_history.keys() - known.keys():
        history.append(previous_history[id_])

    live = None
    current_game = known.get(current_id)
    if current_game:
        # Preserve an acknowledged legacy pack across withdrawal and reissue
        # after a kickoff change. Historical packs are always opened read-only.
        path = config.state / "games" / f"{cache_key(current_game)}.json"
        saved = read_json(path)
        if saved and "cards" in saved:
            atomic_write(path, json_bytes({"pack": saved, "publishedLegacy": True}))
    if current_game and current_game.status in {"scheduled", "in_progress"} and current_game.kickoff <= now:
        prior_pack = game_pack(config, current_game, now, create=False)
        same_kickoff = previous_current["kickoffUtc"] == utc_text(current_game.kickoff)
        if prior_pack and (same_kickoff or (visible_since and current_game.due <= visible_since < current_game.kickoff)):
            # The next game's publishing window can open before the schedule records a final.
            if next_window_open:
                history.append(prior_pack)
            else:
                live = prior_pack
    if next_window_open:
        if allow_new or (next_game.id == current_id and previous_current["kickoffUtc"] == utc_text(next_game.kickoff)):
            live = game_pack(config, next_game, now, create=allow_new)

    history.sort(key=lambda item: (item["kickoffUtc"], item["id"]), reverse=True)
    history = history[:config.keep]

    manifest = {
        "schemaVersion": 1,
        "current": locator(live, config.base_path) if live else None,
        "history": [locator(item, config.base_path) if "cards" in item else item for item in history],
    }
    upcoming = None
    if next_game and live is None:
        upcoming = {
            "matchup": next_game.matchup,
            "kickoffUtc": utc_text(next_game.kickoff),
            "dropUtc": utc_text(next_game.due),
        }
    return manifest, ([live] if live else []) + history, next_due, upcoming


def file_hashes(directory):
    return {
        file.relative_to(directory).as_posix(): sha256(file.read_bytes()).hexdigest()
        for file in sorted(directory.rglob("*")) if file.is_file()
    }


def revision_for(hashes):
    canonical = "".join(f"{key}:{hashes[key]}\n" for key in sorted(hashes))
    return sha256(canonical.encode()).hexdigest()


def stage(config, manifest, packs, previous_path, *, upcoming=None, rebuild=False):
    from .render import prepare_site, render_pdf

    state = config.state
    output = state / "releases"
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="stage-", dir=state) as temp:
        candidate = Path(temp) / "bundle"
        candidate.mkdir()
        for pack in packs:
            id_ = pack["id"]
            json_path = candidate / "api" / "v1" / "games" / f"{id_}.json"
            pdf_path = candidate / "packs" / f"{id_}.pdf"
            pdf_path.parent.mkdir(parents=True, exist_ok=True)
            if "cards" not in pack:
                if previous_path is None:
                    raise ValueError("A retained pack is missing its last release")
                json_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(previous_path / json_path.relative_to(candidate), json_path)
                shutil.copyfile(previous_path / pdf_path.relative_to(candidate), pdf_path)
                continue
            payload = json_bytes(pack)
            atomic_write(json_path, payload)
            cache = state / "pdf"
            cache.mkdir(exist_ok=True)
            style = dict(config.style)
            if "art" in style:
                style["art"] = sha256(Path(style["art"]).read_bytes()).hexdigest()
            style_key = json_bytes({"style": style, "timezone": config.timezone})
            cached_pdf = cache / f"{sha256(payload + style_key).hexdigest()}.pdf"
            if rebuild or not cached_pdf.exists():
                try:
                    render_pdf(pack, pdf_path, timezone=config.timezone, style=config.style)
                except Exception:
                    LOG.error("game=%s outcome=render_failure retry=next_reconciliation", id_)
                    raise
                atomic_write(cached_pdf, pdf_path.read_bytes())
            else:
                shutil.copyfile(cached_pdf, pdf_path)
        atomic_write(candidate / "api" / "v1" / "index.json", json_bytes(manifest))
        prepare_site(candidate, repository_url=config.repository_url, manifest=manifest,
                     timezone=config.timezone, base_path=config.base_path, style=config.style, upcoming=upcoming,
                     market_based=config.line_fixture is None)
        hashes = file_hashes(candidate)
        revision = revision_for(hashes)
        destination = output / revision
        if not destination.exists():
            candidate.rename(destination)
        elif file_hashes(destination) != hashes:
            raise ValueError("The immutable release was modified")
    return destination, hashes, revision


def reconcile(config, *, clock=lambda: datetime.now(UTC), publisher=None, refresh=None, rebuild=False):
    """Return the acknowledged snapshot and the next one-shot due time."""
    with state_lock(config.state):
        now = clock().astimezone(UTC)
        allow_new = True
        if refresh is not None:
            allow_new = refresh(config, now)
        games = schedule_games(config)
        active = config.state / "active.json"
        prior = read_json(active, {})
        pending = config.state / "pending.json"
        delivery = read_json(pending)
        if publisher is not None and delivery:
            remote = publisher.revision()
            candidate = delivery["receipt"]
            if remote == candidate["revision"]:
                bundle = config.state / "releases" / candidate["revision"]
                hashes = file_hashes(bundle)
                if revision_for(hashes) != candidate["revision"]:
                    raise RuntimeError("Unacknowledged publication bundle is missing or altered")
                publisher.verify(hashes, retired=delivery["retired"])
                atomic_write(active, json_bytes(candidate))
                prior = candidate
                LOG.info("release=%s result=recovered_by_readback", remote)
            elif remote != delivery["baseRevision"]:
                raise RuntimeError("Unacknowledged publication no longer matches either known revision")
            pending.unlink(missing_ok=True)
        previous = prior.get("manifest", EMPTY)
        previous_path = config.state / "releases" / prior["revision"] if prior else None
        visible_since = datetime.fromisoformat(prior["visibleSinceUtc"]) if prior.get("visibleSinceUtc") else None
        manifest, packs, next_due, upcoming = make_plan(config, games, now, previous, allow_new=allow_new,
                                                        visible_since=visible_since)
        unchanged = manifest == previous and upcoming == prior.get("upcoming")
        if not rebuild and unchanged and prior and previous_path.is_dir():
            return prior, next_due

        destination, hashes, revision = stage(config, manifest, packs, previous_path, upcoming=upcoming, rebuild=rebuild)
        current = manifest["current"]
        previous_id = previous["current"]["id"] if previous["current"] else None
        published_at = clock().astimezone(UTC)
        if current and current["id"] != previous_id and published_at >= datetime.fromisoformat(current["kickoffUtc"]):
            raise RuntimeError("Kickoff passed before the new pack could be published")
        receipt = {"revision": revision, "manifest": manifest}
        if upcoming:
            receipt["upcoming"] = upcoming
        if current:
            receipt["visibleSinceUtc"] = utc_text(visible_since if current["id"] == previous_id and visible_since else published_at)
        if publisher is not None:
            retired = sorted(
                item[key] for item in [previous["current"], *previous["history"]] if item
                for key in ("jsonUrl", "pdfUrl") if item[key].removeprefix(config.base_path) not in hashes
            )
            base_revision = prior.get("revision")
            atomic_write(pending, json_bytes({"receipt": receipt, "baseRevision": base_revision, "retired": retired}))
            publisher.publish(destination, hashes, revision, base_revision=base_revision, retired=retired)
        atomic_write(active, json_bytes(receipt))
        if publisher is not None:
            pending.unlink(missing_ok=True)
        LOG.info("release=%s current=%s history=%s", revision, current["id"] if current else None, len(manifest["history"]))
        return receipt, next_due
