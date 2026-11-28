"""Persist private provider budgets, cooldowns and exact-fixture recovery snapshots."""

from datetime import timedelta
from email.utils import parsedate_to_datetime
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from .market import Line
from .publisher import NoRedirect
from .release import atomic_write, cache_key, json_bytes, read_json
from .schedule import parse_time, utc_text


OPEN = build_opener(NoRedirect).open
BUDGETS = {"primary": 8, "secondary": 32}
RETRY = timedelta(hours=6)


def retry_time(value, now):
    try:
        if str(value).isdigit():
            return now + timedelta(seconds=int(value))
        return parsedate_to_datetime(value).astimezone(now.tzinfo)
    except (ValueError, TypeError, OverflowError, AttributeError):
        return now


class RequestFailure(RuntimeError):
    def __init__(self, outcome, retry_at=None):
        super().__init__(outcome)
        self.outcome = outcome
        self.retry_at = retry_at


class MarketRun:
    def __init__(self, config, game, now):
        self.now = now
        self.max_age = timedelta(hours=config.snapshot_hours)
        key = cache_key(game)
        self.directory = config.state / "market-snapshots" / key
        self.path = config.state / "market-attempts" / (key + ".json")
        self.identity = [game.key, game.away, game.home, utc_text(game.kickoff)]
        old = read_json(self.path, {})
        self.state = {"fixture": self.identity, "providers": old.get("providers", {})}
        # Calls already spent on the same game still count after a schedule change.
        if old.get("fixture") != self.identity:
            for entry in self.state["providers"].values():
                if entry.get("outcome") != "rate_limit":
                    entry.pop("nextRetryUtc", None)

    def persist(self):
        atomic_write(self.path, json_bytes(self.state))

    def begin(self, source):
        self.source = source
        self.entry = self.state["providers"].setdefault(source, {"calls": 0})
        after = self.entry.get("nextRetryUtc")
        if after and self.now < parse_time(after):
            return False
        if self.entry["calls"] >= BUDGETS[source]:
            self.finish("budget_exhausted")
            return False
        self.finish("fetch_started")
        return True

    def finish(self, outcome, retry_at=None):
        after = max(self.now + RETRY, retry_at or self.now)
        self.entry.update(outcome=outcome, attemptedAt=utc_text(self.now),
                          nextRetryUtc=utc_text(after))
        self.persist()

    def get(self, url, key, params=None):
        if self.entry["calls"] >= BUDGETS[self.source]:
            raise RequestFailure("budget_exhausted")
        self.entry["calls"] += 1
        self.persist()
        request = Request(url + ("?" + urlencode(params) if params else ""),
                          headers={"x-api-key": key, "Accept": "application/json",
                                   "User-Agent": "BingoGenerator/1"})
        try:
            with OPEN(request, timeout=15) as response:
                data = json.load(response)
        except HTTPError as error:
            outcome = "rate_limit" if error.code == 429 else "authentication" if error.code in (401, 403) else "provider_http_error"
            raise RequestFailure(outcome, retry_time(error.headers.get("Retry-After"), self.now)) from None
        except (URLError, OSError):
            raise RequestFailure("transport_failure") from None
        except (ValueError, UnicodeError):
            raise RequestFailure("invalid_response") from None
        if isinstance(data, dict) and data.get("success") is False:
            raise RequestFailure("provider_rejected")
        return data

    def snapshot(self, source, offers=None):
        path = self.directory / (source + ".json")
        if offers:
            lines = [{k: getattr(o, k) for k in Line.__dataclass_fields__} for o in offers]
            atomic_write(path, json_bytes({"fixture": self.identity, "captured": utc_text(self.now), "lines": lines}))
            return offers
        try:
            data = read_json(path)
            if data and data["fixture"] == self.identity and timedelta() <= self.now - parse_time(data["captured"]) <= self.max_age:
                return [Line(**row) for row in data["lines"]]
        except (KeyError, ValueError, TypeError):
            pass
        return []
