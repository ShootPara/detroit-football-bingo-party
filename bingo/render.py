"""Render a validated game pack into the approved Letter print and web layouts."""

from __future__ import annotations

from datetime import datetime
from functools import lru_cache
from html import escape
from io import BytesIO
from pathlib import Path
import re
from shutil import copyfile
from string import Template
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from PIL import Image
from pypdf import PdfReader
from reportlab.graphics import renderPDF
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from svglib.svglib import svg2rlg


SITE = Path(__file__).resolve().parents[1] / "site"
DEFAULT_PALETTE = {
    "ink": "#0b314a", "blue": "#0076b6", "wall": "#e8f2f7", "ice": "#eaf5fb",
    "line": "#b9d5e4", "easy": "#f4faff", "medium": "#e0f1fa", "stretch": "#c9e4f3",
    "accent": "#b8eaff", "link": "#075c8f",
}
DEFAULT_TITLE = "Detroit Football Bingo Party"
DEFAULT_ART_ALT = "Illustrated football flying over the Detroit riverfront"
HEADLINE_FONT = "BingoAnton"
BODY_FONT = "BingoRegular"
LABEL_FONT = "BingoSemibold"
PAGE_WIDTH, PAGE_HEIGHT = letter
MARGIN = 26.64
CONTENT_WIDTH = PAGE_WIDTH - 2 * MARGIN
GRID_TOP = 166.32
GAP = 2.25
CELL_TOP = GRID_TOP + 30.24 + GAP
CELL_WIDTH = (CONTENT_WIDTH - GAP * 4) / 5
CELL_HEIGHT = 100.8
TIER_DOTS = {"easy": 1, "medium": 2, "stretch": 3, "free": 0}


def _style(style):
    style = style or {}
    palette = DEFAULT_PALETTE | style.get("palette", {})
    if set(palette) != set(DEFAULT_PALETTE) or any(
        not isinstance(value, str) or not re.fullmatch(r"#[0-9A-Fa-f]{6}", value)
        for value in palette.values()
    ):
        raise ValueError("Palette must use the documented color keys and six-digit hex colors")
    title = style.get("title", DEFAULT_TITLE)
    art_alt = style.get("art_alt", DEFAULT_ART_ALT)
    if not isinstance(title, str) or not title.endswith(" Bingo Party") or len(title) > 70:
        raise ValueError("The title must end with ' Bingo Party' and be at most 70 characters")
    if not isinstance(art_alt, str) or not art_alt.strip():
        raise ValueError("Art requires a short alt-text description")
    art = Path(style["art"]) if style.get("art") else SITE / "assets" / "riverfront.png"
    return palette, title, art_alt, art


@lru_cache(maxsize=1)
def _fonts():
    for name, filename in (
        (HEADLINE_FONT, "Anton-Regular.ttf"),
        (BODY_FONT, "SourceSans3-Regular.ttf"),
        (LABEL_FONT, "SourceSans3-Semibold.ttf"),
    ):
        pdfmetrics.registerFont(TTFont(name, SITE / "fonts" / filename))


def _art_image(source):
    with Image.open(source) as image:
        if image.format != "PNG" or image.mode != "RGB":
            raise ValueError("Use an opaque RGB PNG for the print artwork")
        return image.copy()


def _kickoff(value, timezone):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.utcoffset() is None:
        raise ValueError("Kickoff must include a UTC offset")
    return stamp.astimezone(ZoneInfo(timezone))


def _full_date(stamp):
    clock = stamp.strftime("%I:%M %p").lstrip("0").replace("AM", "a.m.").replace("PM", "p.m.")
    return f"{stamp:%A, %B} {stamp.day} · {clock} {stamp:%Z}"


def _rect(canvas, x, top, width, height, fill, border=None):
    canvas.setFillColor(fill)
    if border:
        canvas.setLineWidth(0.6)
        canvas.setStrokeColor(border)
    canvas.rect(x, PAGE_HEIGHT - top - height, width, height, fill=1, stroke=bool(border))


def _text(canvas, x, baseline, text, font, size, color):
    canvas.setFont(font, size)
    canvas.setFillColor(color)
    canvas.drawString(x, PAGE_HEIGHT - baseline, text)


def _cover(canvas, image, x, top, width, height):
    source_width, source_height = image.getSize()
    scale = max(width / source_width, height / source_height)
    scaled_width, scaled_height = source_width * scale, source_height * scale
    bottom = PAGE_HEIGHT - top - height
    canvas.saveState()
    clip = canvas.beginPath()
    clip.rect(x, bottom, width, height)
    canvas.clipPath(clip, fill=0, stroke=0)
    canvas.drawImage(
        image, x - (scaled_width - width) / 2, bottom - (scaled_height - height) * 0.40,
        scaled_width, scaled_height,
    )
    canvas.restoreState()


def _header(canvas, pack, number, stamp, image, logo, title, palette):
    top, height = 25.2, 130.32
    left_width = CONTENT_WIDTH * 0.55
    _rect(canvas, MARGIN, top, left_width, height, palette["ink"])
    _cover(canvas, image, MARGIN + left_width, top, CONTENT_WIDTH - left_width, height)
    _rect(canvas, MARGIN, top + height - 3, CONTENT_WIDTH, 3, palette["blue"])
    canvas.saveState()
    canvas.translate(MARGIN + 12, PAGE_HEIGHT - top - 52)
    canvas.scale(32.4 / logo.width, 32.4 / logo.height)
    renderPDF.draw(logo, canvas, 0, 0)
    canvas.restoreState()
    title_first, _ = title.rsplit(" Bingo Party", 1)
    if pdfmetrics.stringWidth(title_first.upper(), HEADLINE_FONT, 23) > left_width - 60:
        raise ValueError("The first line of the print title is too wide at 23 pt")
    if pdfmetrics.stringWidth(pack["matchup"], LABEL_FONT, 18) > left_width - 24:
        raise ValueError("The matchup is too wide for the print header at 18 pt")
    _text(canvas, MARGIN + 52, top + 29, title_first.upper(), HEADLINE_FONT, 23, white)
    _text(canvas, MARGIN + 52, top + 52, "BINGO PARTY", HEADLINE_FONT, 23, palette["accent"])
    _text(canvas, MARGIN + 12, top + 76, pack["matchup"], LABEL_FONT, 18, white)
    _text(canvas, MARGIN + 12, top + 93, _full_date(stamp), BODY_FONT, 10.5, white)
    _text(canvas, MARGIN + 12, top + 112, f"PARTY MODE  ·  CARD {number:02d} / 10", LABEL_FONT, 9, palette["accent"])


def _label_lines(text, font, size, width):
    lines = []
    for word in text.split():
        if pdfmetrics.stringWidth(word, font, size) > width:
            raise ValueError(f"Square wording cannot fit at {size} pt: {text!r}")
        combined = f"{lines[-1]} {word}" if lines else word
        if lines and pdfmetrics.stringWidth(combined, font, size) <= width:
            lines[-1] = combined
        else:
            lines.append(word)
    return lines


@lru_cache(maxsize=4096)
def square_fits(text):
    """Use the print template's actual font, wrapping, and cell dimensions."""
    _fonts()
    try:
        lines = _label_lines(text, LABEL_FONT, 16, CELL_WIDTH - 12)
    except ValueError:
        return False
    ascent, descent = pdfmetrics.getAscentDescent(LABEL_FONT, 16)
    return bool(lines) and ascent - descent + (len(lines) - 1) * 17.6 <= CELL_HEIGHT - 20


def _square(canvas, index, cell, palette):
    row, col = divmod(index, 5)
    x, top = MARGIN + col * (CELL_WIDTH + GAP), CELL_TOP + row * (CELL_HEIGHT + GAP)
    tier, text = cell["tier"], cell["text"]
    free = tier == "free"
    fill = palette["ink"] if free else palette[tier]
    _rect(canvas, x, top, CELL_WIDTH, CELL_HEIGHT, fill, palette["line"])
    if not free:
        canvas.setFillColor(palette["ink"])
        for dot in range(TIER_DOTS[tier]):
            canvas.circle(x + CELL_WIDTH - 7 - dot * 4, PAGE_HEIGHT - top - 7, 1.35, fill=1, stroke=0)
    size = 21 if free else 16
    lines = _label_lines(text, LABEL_FONT, size, CELL_WIDTH - 12)
    ascent, descent = pdfmetrics.getAscentDescent(LABEL_FONT, size)
    leading = size * 1.10
    label_top = top + 14
    label_height = CELL_HEIGHT - 20
    line_block = ascent - descent + (len(lines) - 1) * leading
    if not lines or line_block > label_height:
        raise ValueError(f"Square wording cannot fit at {size} pt: {text!r}")
    first_baseline = label_top + (label_height - line_block) / 2 + ascent
    for offset, line in enumerate(lines):
        width = pdfmetrics.stringWidth(line, LABEL_FONT, size)
        _text(canvas, x + (CELL_WIDTH - width) / 2, first_baseline + offset * leading,
              line, LABEL_FONT, size, white if free else palette["ink"])


def _card(canvas, pack, card, number, stamp, image, logo, title, palette):
    _header(canvas, pack, number, stamp, image, logo, title, palette)
    for col, letter_name in enumerate("BINGO"):
        x = MARGIN + col * (CELL_WIDTH + GAP)
        _rect(canvas, x, GRID_TOP, CELL_WIDTH, 30.24, palette["blue"])
        width = pdfmetrics.stringWidth(letter_name, HEADLINE_FONT, 23)
        _text(canvas, x + (CELL_WIDTH - width) / 2, GRID_TOP + 24, letter_name, HEADLINE_FONT, 23, white)
    for index, cell in enumerate(card["cells"]):
        _square(canvas, index, cell, palette)
    _text(canvas, MARGIN, 727, "• Easy    •• Medium    ••• Stretch", LABEL_FONT, 9, palette["ink"])
    disclaimer = "For entertainment only."
    width = pdfmetrics.stringWidth(disclaimer, LABEL_FONT, 9)
    _text(canvas, PAGE_WIDTH - MARGIN - width, 727, disclaimer, LABEL_FONT, 9, palette["ink"])
    _text(canvas, MARGIN, 741, "Mark when reached. Check halftime limits at halftime. Plays overturned on replay do not count.", BODY_FONT, 9, palette["ink"])
    _text(canvas, MARGIN, 752, "Five in a row, column, or diagonal wins.", BODY_FONT, 9, palette["ink"])
    canvas.showPage()


def _verify_pdf(buffer, pack, source_image, title):
    pdf = PdfReader(buffer)
    if len(pdf.pages) != 10 or pdf.metadata.title != title or pdf.metadata.subject != pack["matchup"]:
        raise ValueError("The PDF does not contain the intended ten-card pack")
    image_refs = set()
    for page_number, (page, card) in enumerate(zip(pdf.pages, pack["cards"]), 1):
        if (page.mediabox.width, page.mediabox.height, page.rotation) != (612, 792, 0):
            raise ValueError("Print pages must be US Letter portrait")
        images = page["/Resources"]["/XObject"].get_object()
        if len(images) != 1:
            raise ValueError("Print pages must each reference the same artwork exactly once")
        image_ref = images.raw_get(next(iter(images)))
        if image_ref not in image_refs:
            image = image_ref.get_object()
            if (image["/Width"], image["/Height"]) != source_image.size or image.get_data() != source_image.tobytes():
                raise ValueError("Printed artwork does not match the original lossless RGB pixels")
            image_refs.add(image_ref)

        extracted = [[] for _ in range(25)]
        seen = []

        def collect(text, _user_matrix, text_matrix, _font, font_size):
            if not text.strip():
                return
            x, baseline = text_matrix[4], PAGE_HEIGHT - text_matrix[5]
            if not (CELL_TOP <= baseline < CELL_TOP + 5 * (CELL_HEIGHT + GAP)):
                return
            col, row = int((x - MARGIN) // (CELL_WIDTH + GAP)), int((baseline - CELL_TOP) // (CELL_HEIGHT + GAP))
            if not 0 <= col < 5:
                raise ValueError(f"Unexpected square text position on page {page_number}")
            index = row * 5 + col
            if font_size < 16:
                raise ValueError(f"Square text below 16 pt on page {page_number}")
            extracted[index].append(text.strip())
            if not seen or seen[-1] != index:
                seen.append(index)

        page.extract_text(visitor_text=collect)
        if seen != list(range(25)) or [" ".join(parts) for parts in extracted] != [
            cell["text"] for cell in card["cells"]
        ]:
            raise ValueError(f"Printed square wording differs from the saved JSON on page {page_number}")
    if len(image_refs) != 1:
        raise ValueError("The print pack embeds more than one copy of the reusable artwork")


def render_pdf(pack: dict, destination: Path, timezone: str = "America/Detroit", *, style=None) -> None:
    if len(pack["cards"]) != 10:
        raise ValueError("The renderer requires 10 cards")
    for card in pack["cards"]:
        cells = card["cells"]
        if len(cells) != 25 or cells[12] != {"id": "free", "text": "FREE", "tier": "free"}:
            raise ValueError("Every card needs 25 cells with FREE at index 12")
    _fonts()
    colors, title, _, art = _style(style)
    palette = {name: HexColor(color) for name, color in colors.items()}
    stamp = _kickoff(pack["kickoffUtc"], timezone)
    generated_date = _kickoff(pack["generatedAtUtc"], "UTC").strftime("D:%Y%m%d%H%M%SZ")
    source_image = _art_image(art)
    image = ImageReader(source_image)
    logo = svg2rlg(str(SITE / "assets" / "football-bingo-mark.svg"))
    buffer = BytesIO()
    canvas = Canvas(buffer, pagesize=letter, pageCompression=1, invariant=1)
    canvas.setTitle(title)
    canvas.setSubject(pack["matchup"])
    canvas.setAuthor(title)
    canvas.setCreator(title)
    canvas.setDateFormatter(lambda *_: generated_date)
    for number, card in enumerate(pack["cards"], 1):
        _card(canvas, pack, card, number, stamp, image, logo, title, palette)
    canvas.save()
    _verify_pdf(buffer, pack, source_image, title)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(buffer.getvalue())


def _repo_url(repository_url):
    url = urlsplit(repository_url)
    if (url.scheme, url.netloc) != ("https", "github.com") or url.query or url.fragment or not re.fullmatch(
        r"/[a-zA-Z0-9-]+/[a-zA-Z0-9_.-]+/?", url.path
    ) or url.path.rstrip("/").split("/")[-1] in (".", ".."):
        raise ValueError("The Build your own link must point to a GitHub repository over HTTPS")
    return url.geturl()


def _pdf_url(locator, base_path):
    url = locator["pdfUrl"]
    if not isinstance(url, str) or not re.fullmatch(
        re.escape(base_path) + r"(?:[a-zA-Z0-9_-]+/)*[a-zA-Z0-9_-]+\.pdf", url
    ):
        raise ValueError("Download links must be PDF paths within the bingo site")
    return escape(url, quote=True)


def _upcoming_html(upcoming, base_path, timezone):
    if upcoming is None:
        return '<div><h2>Upcoming game</h2><p class="meta">The next kickoff is awaiting confirmation.</p></div>'
    matchup = escape(upcoming["matchup"])
    kickoff = escape(upcoming["kickoffUtc"], quote=True)
    kickoff_date = escape(_full_date(_kickoff(upcoming["kickoffUtc"], timezone)))
    drop = escape(upcoming["dropUtc"], quote=True)
    drop_date = escape(_full_date(_kickoff(upcoming["dropUtc"], timezone)))
    return (
        f'<div><p class="kicker">Upcoming game</p><h2>{matchup}</h2>'
        f'<p class="meta"><time datetime="{kickoff}">{kickoff_date}</time></p></div>'
        f'<div class="drop"><p class="kicker">Bingo cards drop</p>'
        f'<time class="drop-clock" role="timer" datetime="{drop}" data-countdown hidden></time>'
        f'<p class="meta"><time datetime="{drop}">{drop_date}</time></p>'
        f'<a class="drop-refresh" href="{base_path}" hidden>Check for cards</a></div>'
    )


def _current_html(current, base_path, timezone, upcoming):
    if current is None:
        return _upcoming_html(upcoming, base_path, timezone)
    matchup = escape(current["matchup"])
    kickoff = escape(current["kickoffUtc"], quote=True)
    date = escape(_full_date(_kickoff(current["kickoffUtc"], timezone)))
    link = _pdf_url(current, base_path)
    return (
        f'<div><p class="kicker">Featured matchup</p><h2>{matchup}</h2>'
        f'<p class="meta"><time datetime="{kickoff}">{date}</time></p></div>'
        f'<a class="cta" href="{link}" download><span aria-hidden="true">↓</span> Download all 10 cards (PDF)</a>'
    )


def _history_html(history, base_path, timezone):
    items = []
    for locator in history:
        matchup = escape(locator["matchup"])
        stamp = _kickoff(locator["kickoffUtc"], timezone)
        link = _pdf_url(locator, base_path)
        items.append(f'<li><span><b>{matchup}</b> · <time datetime="{stamp:%Y-%m-%d}">'
                     f'{stamp:%b} {stamp.day}</time></span><a href="{link}" download '
                     f'aria-label="Download the {matchup} card pack (PDF)">PDF <span aria-hidden="true">↗</span></a></li>')
    if not items:
        return ""
    return '<section><h2 class="subh">Previous games</h2><ul class="games">' + "\n".join(items) + "</ul></section>"


def prepare_site(destination: Path, *, repository_url: str, manifest: dict, timezone: str = "America/Detroit",
                 base_path: str = "/bingo/", style=None, upcoming=None, market_based=False) -> None:
    """Write a static page and optimized assets beside the already validated manifest."""
    if not re.fullmatch(r"/(?:[a-zA-Z0-9_-]+/)*", base_path):
        raise ValueError("The site base path must start and end with a slash")
    if manifest["schemaVersion"] != 1 or not isinstance(manifest["history"], list):
        raise ValueError("Expected a version 1 pack manifest")
    colors, title, alt, art = _style(style)
    title_first, _ = title.rsplit(" Bingo Party", 1)
    template = Template((SITE / "index.html").read_text(encoding="utf-8"))
    script = (SITE / "countdown.js").read_text(encoding="utf-8").strip() if upcoming and not manifest["current"] else ""
    html = template.substitute(
        base=base_path, title=escape(title), title_first=escape(title_first), art_alt=escape(alt, quote=True),
        current=_current_html(manifest["current"], base_path, timezone, upcoming),
        history=_history_html(manifest["history"], base_path, timezone),
        source=("SportsGameOdds supplies the initial lines and PropLine adds coverage when needed."
                if market_based else "This offline edition uses synthetic lines."),
        repository=escape(_repo_url(repository_url), quote=True),
        countdown=f"<script>{script}</script>" if script else "",
    )
    destination = Path(destination)
    assets = destination / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    css = ":root { " + " ".join(f"--{name}:{value};" for name, value in colors.items()) + " }\n"
    (assets / "bingo.css").write_text(css + (SITE / "bingo.css").read_text(encoding="utf-8"), encoding="utf-8")
    copyfile(SITE / "assets" / "football-bingo-mark.svg", assets / "football-bingo-mark.svg")
    copyfile(SITE / "fonts" / "Anton-Regular.ttf", assets / "Anton-Regular.ttf")
    copyfile(SITE / "fonts" / "Anton-OFL.txt", assets / "Anton-OFL.txt")
    if art == SITE / "assets" / "riverfront.png":
        copyfile(SITE / "assets" / "riverfront-web.webp", assets / "bingo-art.webp")
    else:
        image = _art_image(art)
        image.thumbnail((1080, 1080), Image.Resampling.LANCZOS)
        image.save(assets / "bingo-art.webp", format="WEBP", lossless=True, method=6)
    (destination / "index.html").write_text(html, encoding="utf-8")
