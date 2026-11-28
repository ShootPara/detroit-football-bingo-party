"""Load local configuration. Runtime secrets live outside the checkout."""

from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
import tomllib

from .catalog import PRESET_VERSION


@dataclass(frozen=True)
class Config:
    schedule: Path
    state: Path
    repository_url: str
    city: str = "Detroit"
    timezone: str = "America/Detroit"
    preset_version: str = PRESET_VERSION
    keep: int = 2
    base_path: str = "/bingo/"
    weights: dict = field(default_factory=dict)
    style: dict = field(default_factory=dict)
    allowed_cities: tuple[str, ...] | None = None
    publish_url: str | None = None
    token_file: Path | None = None
    desktop_source: Path | None = None
    line_fixture: Path | None = None
    snapshot_hours: int = 12

    @classmethod
    def load(cls, path: Path):
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        paths = data["paths"]
        settings = data["game"]
        base = data["site"].get("base_path", "/bingo/")
        if not (base.startswith("/") and base.endswith("/") and base[1:-1].isalnum()):
            raise ValueError("base_path must have one alphanumeric segment, such as /bingo/")
        keep = settings.get("keep_completed", 2)
        if type(keep) is not int or not 0 <= keep <= 20:
            raise ValueError("keep_completed must be between 0 and 20")
        timezone = settings.get("timezone", "America/Detroit")
        ZoneInfo(timezone)
        weights = data.get("weights", {})
        if set(weights) - {"easy_weight", "medium_weight", "stretch_weight"}:
            raise ValueError("Unknown Party Mode weight")
        style = data.get("style", {})
        if "art" in style:
            style["art"] = (path.parent / style["art"]).resolve()
        publish = data.get("publish", {})
        publish_url = publish.get("url")
        token_file = (path.parent / publish["token_file"]).resolve() if "token_file" in publish else None
        if bool(publish_url) != bool(token_file):
            raise ValueError("Publisher URL and token file must be supplied together")
        if publish_url:
            address = urlsplit(publish_url)
            if (address.scheme != "https" or not address.hostname or address.username
                    or address.query or address.fragment or address.path != f"{base}_publish"):
                raise ValueError("Publisher must use HTTPS and the configured publication path")
            if keep > 2:
                raise ValueError("The SlopCopy publisher serves up to two completed packs")
        desktop = data.get("markets", {}).get("desktop_source")
        desktop_source = (path.parent / desktop).resolve() if desktop else None
        if desktop_source and not (desktop_source / "nfl_bingo" / "backend.py").is_file():
            raise ValueError("Configured desktop market adapters are missing")
        fixture = data.get("markets", {}).get("line_fixture")
        line_fixture = (path.parent / fixture).resolve() if fixture else None
        if desktop_source and line_fixture:
            raise ValueError("Choose a desktop source or an offline line fixture")
        if publish_url and line_fixture:
            raise ValueError("Synthetic line fixtures are for offline builds only")
        hours = data.get("markets", {}).get("snapshot_hours", 12)
        if type(hours) is not int or not 1 <= hours <= 47:
            raise ValueError("snapshot_hours must be between 1 and 47")
        return cls(
            snapshot_hours=hours,
            schedule=(path.parent / paths["schedule"]).resolve(),
            state=(path.parent / paths["state"]).resolve(),
            repository_url=data["site"]["repository_url"],
            city=settings.get("city", "Detroit"),
            timezone=timezone,
            preset_version=str(settings.get("preset_version", PRESET_VERSION)),
            keep=keep,
            base_path=base,
            weights=weights,
            style=style,
            allowed_cities=tuple(settings["allowed_cities"]) if "allowed_cities" in settings else None,
            publish_url=publish_url,
            token_file=token_file,
            desktop_source=desktop_source,
            line_fixture=line_fixture,
        )
