#!/usr/bin/env python3
# make_card.py - make the share card, tools/assets/card.png (1200 x 630): a real screenshot of the front page in a
# 1990s Netscape window on the teal Windows 95 desktop, the same card as the author's ml-questions site.
# For the shot the intro columns, the side boxes and the Tested note are hidden, so the title, the lead sentence,
# the model chips, the search and the first coloured groups fit in the window. Run it after a build whenever the
# top of the front page changes:
#     uv run -q --with markdown --with pygments python tools/build_site.py
#     uv run -q --with pillow python tools/make_card.py
# Needs Google Chrome (or CHROME=/path/to/chrome) and the Tahoma font (on macOS; on Linux, ttf-mscorefonts).
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
PAGE = ROOT / "_site" / "index.html"
OUT = ROOT / "tools" / "assets" / "card.png"
ICON = ROOT / "tools" / "assets" / "favicon.ico"
CHROMES = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/usr/bin/google-chrome",
           "/usr/bin/chromium", "/usr/bin/chromium-browser")
FONT_DIRS = ("/System/Library/Fonts/Supplemental", "/usr/share/fonts/truetype/msttcorefonts")
# Hidden for the shot only: the intro's two columns, the boxes beside it and the note under the model chips.
SHOT_CSS = (".hdr .cols, .root .aside, .models + .models, .jump { display: none !important; } "
            ".page.root { display: block; max-width: none; } .hdr { margin-bottom: 4px; }")
X, Y, W, H = 40, 27, 1120, 576  # the window on the 1200 x 630 desktop
TITLE_TOP, TITLE_H, LOC_TOP = Y + 4, 30, Y + 40
PANE = (X + 8, LOC_TOP + 32, W - 16, Y + H - 6)  # where the page shows: left, top, width, bottom
VIEW_W = 1600  # the page is captured this wide (CSS pixels), then scaled to the pane
SHOW_H = round((PANE[3] - PANE[1]) * VIEW_W / PANE[2])  # how much of the page's height fits in the pane
TEAL, GREY, NAVY = (0, 128, 128), (192, 192, 192), (0, 0, 128)


def fail(message):
    print("make_card: " + message, file=sys.stderr)
    sys.exit(1)


def site_address():
    # The address in the Location bar, from the builder, so the two never disagree.
    text = (ROOT / "tools" / "build_site.py").read_text()
    m = re.search(r'^BASE_URL = os\.environ\.get\("SITE_BASE_URL", "([^"]+)"\)', text, re.M)
    if not m:
        fail("BASE_URL not found in tools/build_site.py")
    return os.environ.get("SITE_BASE_URL", m.group(1)).rstrip("/") + "/"


def screenshot(tmp):
    # The front page with SHOT_CSS added, captured at twice the size by headless Chrome. Returns the image.
    chrome = os.environ.get("CHROME") or next((c for c in CHROMES if Path(c).exists()), None)
    if not chrome:
        fail("Google Chrome not found; set CHROME=/path/to/chrome")
    page = Path(tmp) / "index.html"
    page.write_text(PAGE.read_text().replace("</head>", "<style>%s</style></head>" % SHOT_CSS, 1))
    shot = Path(tmp) / "page.png"
    subprocess.run([chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run",
                    "--user-data-dir=" + str(Path(tmp) / "profile"), "--window-size=%d,%d" % (VIEW_W, SHOW_H + 60),
                    "--force-device-scale-factor=2", "--virtual-time-budget=4000", "--screenshot=" + str(shot),
                    page.as_uri()], check=True, capture_output=True, timeout=120)
    if not shot.exists():
        fail("Chrome made no screenshot")
    return Image.open(shot).convert("RGB")


def raised(draw, box, inner=True):
    # A Windows 95 raised edge: light on the top and left, dark on the bottom and right.
    x0, y0, x1, y1 = box
    draw.line([(x0, y1 - 1), (x0, y0), (x1 - 1, y0)], fill=(223, 223, 223) if inner else (255, 255, 255))
    draw.line([(x0, y1), (x1, y1), (x1, y0)], fill=(0, 0, 0))
    if inner:
        draw.line([(x0 + 1, y1 - 2), (x0 + 1, y0 + 1), (x1 - 2, y0 + 1)], fill=(255, 255, 255))
        draw.line([(x0 + 1, y1 - 1), (x1 - 1, y1 - 1), (x1 - 1, y0 + 1)], fill=(128, 128, 128))


def title_button(draw, x, y, kind, bold):
    # One of the three buttons at the right of the title bar: minimise, maximise or close.
    draw.rectangle([x, y, x + 23, y + 21], fill=GREY)
    raised(draw, (x, y, x + 23, y + 21), inner=False)
    draw.line([(x + 1, y + 20), (x + 22, y + 20), (x + 22, y + 1)], fill=(128, 128, 128))
    if kind == "min":
        draw.rectangle([x + 6, y + 14, x + 14, y + 15], fill=(0, 0, 0))
    elif kind == "max":
        draw.rectangle([x + 5, y + 4, x + 16, y + 15], outline=(0, 0, 0))
        draw.line([(x + 5, y + 5), (x + 16, y + 5)], fill=(0, 0, 0))
    else:
        draw.text((x + 6, y), "x", font=bold, fill=(0, 0, 0))


def window(card, fonts, address):
    # The Netscape window: frame, title bar with the site's icon, the three buttons and the Location bar.
    draw = ImageDraw.Draw(card)
    regular, bold = fonts
    draw.rectangle([X, Y, X + W - 1, Y + H - 1], fill=GREY)
    raised(draw, (X, Y, X + W - 1, Y + H - 1))
    draw.rectangle([X + 4, TITLE_TOP, X + W - 5, TITLE_TOP + TITLE_H - 1], fill=NAVY)
    icon = Image.open(ICON)
    icon.size = (16, 16)
    card.paste(icon.convert("RGB"), (X + 11, TITLE_TOP + 7))
    draw.text((X + 34, TITLE_TOP + 5), "LLM Functions - Netscape", font=bold, fill=(255, 255, 255))
    for n, kind in enumerate(("min", "max", "close")):
        title_button(draw, X + W - 88 + n * 26 + (4 if kind == "close" else 0), TITLE_TOP + 4, kind, bold)
    draw.text((X + 10, LOC_TOP + 4), "Location:", font=regular, fill=(0, 0, 0))
    draw.rectangle([X + 84, LOC_TOP + 2, X + W - 12, LOC_TOP + 25], fill=(255, 255, 255))
    draw.line([(X + 84, LOC_TOP + 25), (X + 84, LOC_TOP + 2), (X + W - 12, LOC_TOP + 2)], fill=(128, 128, 128))
    draw.text((X + 92, LOC_TOP + 5), address, font=regular, fill=(0, 0, 0))


def main():
    if not PAGE.exists():
        fail("build the site first: uv run -q --with markdown --with pygments python tools/build_site.py")
    font_dir = next((d for d in FONT_DIRS if (Path(d) / "Tahoma.ttf").exists()), None)
    if not font_dir:
        fail("Tahoma.ttf not found (it ships with macOS; on Linux install ttf-mscorefonts)")
    fonts = (ImageFont.truetype(str(Path(font_dir) / "Tahoma.ttf"), 15),
             ImageFont.truetype(str(Path(font_dir) / "Tahoma Bold.ttf"), 17))
    with tempfile.TemporaryDirectory() as tmp:
        shot = screenshot(tmp)
    card = Image.new("RGB", (1200, 630), TEAL)
    window(card, fonts, site_address())
    left, top, width, bottom = PANE
    page = shot.crop((0, 0, VIEW_W * 2, SHOW_H * 2)).resize((width, bottom - top), Image.LANCZOS)
    card.paste(page, (left, top))
    draw = ImageDraw.Draw(card)
    draw.line([(left - 2, bottom), (left - 2, top - 2), (left + width, top - 2)], fill=(128, 128, 128))
    card.save(OUT, optimize=True)
    print("wrote tools/assets/card.png (%d KB)" % (OUT.stat().st_size // 1024))


if __name__ == "__main__":
    main()
