#!/usr/bin/env python3
"""Numbered contact sheets for choosing gallery photos, plus the CSV the
choices are recorded in. Not part of the site build.

Reads the per-rider day folders and their landscape / people sorting.

Sheets go to contact-sheets/ (gitignored). Picks go in data/gallery-picks.csv:
put 1, 2, 3 ... in the `order` column next to the photos you want, in the
order they should appear. Re-running keeps what you have typed in `order`,
`caption` and `alt`. Originals are only ever read.

Needs Pillow; HEIC is converted with macOS `sips`.
"""
import csv
import hashlib
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parent.parent
SOURCE = Path.home() / "Pictures" / "LA to LA Photos"
OUT_DIR = ROOT / "contact-sheets"
CSV_PATH = ROOT / "data" / "gallery-picks.csv"
FIELDS = ["day", "number", "group", "source", "order", "caption", "alt", "note"]

PHOTO_EXTS = {".jpg", ".jpeg", ".heic", ".png"}
CELL = 320
COLS, ROWS = 6, 7
LABEL_H = 26
PAD = 6
# Narrower than this on the long side is too soft for a full-width lead photo.
LEAD_MIN = 2000


DAY_DIR = re.compile(r"Day (\d) - 2026-09-\d\d")


def wanted(path):
    """Only the sorted day folders; the loose copies, Pre-tour, Post-tour,
    Undated and Site Shortlist are left out."""
    return any(DAY_DIR.fullmatch(part) for part in path.relative_to(SOURCE).parts)


def classify(photo):
    """(day, group), both read from the folders the photo is filed in."""
    parts = photo["path"].relative_to(SOURCE).parts
    day = next(m.group(1) for m in map(DAY_DIR.fullmatch, parts) if m)
    folder = photo["path"].parent.name
    return day, folder if folder in ("landscape", "people") else "unsorted"


def inspect(path):
    """Thumbnail, capture time, long side and content hash for one photo."""
    digest = hashlib.md5(path.read_bytes()).hexdigest()
    with tempfile.TemporaryDirectory() as tmp:
        readable = path
        long_side = None
        if path.suffix.lower() == ".heic":
            dims = subprocess.run(
                ["sips", "-g", "pixelWidth", "-g", "pixelHeight", str(path)],
                capture_output=True, text=True, check=True,
            ).stdout.split()
            long_side = max(int(dims[i + 1]) for i, w in enumerate(dims) if w.startswith("pixel"))
            readable = Path(tmp) / "preview.jpg"
            subprocess.run(
                ["sips", "-s", "format", "jpeg", "-Z", str(CELL * 2), str(path), "--out", str(readable)],
                capture_output=True, check=True,
            )
        with Image.open(readable) as im:
            exif = im.getexif()
            # DateTimeOriginal is the camera's own wall-clock time.
            taken = exif.get_ifd(0x8769).get(36867) or exif.get(306) or ""
            long_side = long_side or max(im.size)
            im.draft("RGB", (CELL * 2, CELL * 2))
            thumb = ImageOps.contain(ImageOps.exif_transpose(im).convert("RGB"), (CELL, CELL), Image.LANCZOS)
    return {"path": path, "thumb": thumb, "taken": str(taken), "long": long_side, "hash": digest}


def load_font(size):
    try:
        return ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", size)
    except OSError:
        return ImageFont.load_default()


def write_sheets(day, group, photos):
    font = load_font(18)
    per_page = COLS * ROWS
    cell_w, cell_h = CELL + PAD * 2, CELL + LABEL_H + PAD * 2
    for page, start in enumerate(range(0, len(photos), per_page), 1):
        chunk = photos[start:start + per_page]
        rows = (len(chunk) + COLS - 1) // COLS
        sheet = Image.new("RGB", (cell_w * COLS, cell_h * rows), "white")
        draw = ImageDraw.Draw(sheet)
        for i, p in enumerate(chunk):
            x = (i % COLS) * cell_w + PAD
            y = (i // COLS) * cell_h + PAD
            t = p["thumb"]
            sheet.paste(t, (x + (CELL - t.width) // 2, y + (CELL - t.height) // 2))
            label = f"{p['number']}" + ("  small" if p["long"] < LEAD_MIN else "")
            draw.rectangle([x, y + CELL, x + CELL, y + CELL + LABEL_H], fill="black")
            draw.text((x + 6, y + CELL + 3), label, fill="white", font=font)
        name = "-".join(filter(None, [f"day-{day}", group, f"{page:02d}"]))
        sheet.save(OUT_DIR / f"{name}.jpg", quality=80, optimize=True)


def previous_picks():
    if not CSV_PATH.exists():
        return {}
    with CSV_PATH.open(newline="", encoding="utf-8-sig") as f:
        return {row["source"]: row for row in csv.DictReader(f)}


def main():
    if not SOURCE.is_dir():
        raise SystemExit(f"Photo folder not found: {SOURCE}")
    files = sorted(p for p in SOURCE.rglob("*") if p.suffix.lower() in PHOTO_EXTS)
    files = [p for p in files if wanted(p)]
    print(f"reading {len(files)} photos ...", flush=True)
    with ThreadPoolExecutor(max_workers=6) as pool:
        photos = list(pool.map(inspect, files))

    seen, unique = set(), []
    for p in photos:
        if p["hash"] not in seen:
            seen.add(p["hash"])
            unique.append(p)
    print(f"{len(photos) - len(unique)} exact duplicates skipped")

    old = previous_picks()
    OUT_DIR.mkdir(exist_ok=True)
    for stale in OUT_DIR.glob("day-*.jpg"):
        stale.unlink()

    by_day = {}
    for p in unique:
        p["day"], p["group"] = classify(p)
        by_day.setdefault(p["day"], []).append(p)

    rows = []
    for day in sorted(by_day):
        day_photos = sorted(by_day[day], key=lambda p: (p["group"], p["taken"], p["path"].name))
        groups = {}
        for number, p in enumerate(day_photos, 1):
            p["number"] = number
            groups.setdefault(p["group"], []).append(p)
            source = str(p["path"].relative_to(SOURCE))
            kept = old.get(source, {})
            notes = []
            if p["long"] < LEAD_MIN:
                notes.append("small")
            if not p["taken"]:
                notes.append("no capture time")
            rows.append({
                "day": day, "number": number, "group": p["group"], "source": source,
                "order": kept.get("order", ""), "caption": kept.get("caption", ""),
                "alt": kept.get("alt", ""), "note": "; ".join(notes),
            })
        for group, members in groups.items():
            write_sheets(day, group, members)
        print(f"day {day}: {len(day_photos)} photos")

    # A row that has been picked but whose file has moved must not vanish quietly.
    listed = {r["source"] for r in rows}
    for source, row in old.items():
        if source not in listed and any(row.get(k) for k in ("order", "caption", "alt")):
            raise SystemExit(f"Not writing the CSV: picked photo is no longer found: {source}")

    CSV_PATH.parent.mkdir(exist_ok=True)
    with CSV_PATH.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} rows -> {CSV_PATH}")


if __name__ == "__main__":
    main()
