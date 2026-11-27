"""Generate a calendar heatmap from WorkBuddy local session counts."""

from __future__ import annotations

import sqlite3
from collections import Counter
from datetime import date, timedelta
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

DB_PATH = Path.home() / ".workbuddy" / "workbuddy.db"
OUTPUT = Path(__file__).resolve().parent / "usage-heatmap.png"

CELL = 24
GAP = 4
LEFT = 74
TOP = 86
BOTTOM = 104
RIGHT = 28
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTHS = [
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
]
COLORS = ["#ebedf0", "#c6e48b", "#7bc96f", "#239a3b", "#196127"]
LEGEND = ["0", "1-4", "5-9", "10-15", "16+"]


def load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in (
        Path("C:/Windows/Fonts/arial.ttf"),
        Path("C:/Windows/Fonts/segoeui.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    ):
        if path.exists():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def color_index(count: int) -> int:
    if count == 0:
        return 0
    if count <= 4:
        return 1
    if count <= 9:
        return 2
    if count <= 15:
        return 3
    return 4


def main() -> None:
    connection = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        values = [row[0] for row in connection.execute("select created_at from sessions")]
    finally:
        connection.close()
    if not values:
        raise RuntimeError("sessions table is empty")

    dates = [date.fromtimestamp(value / 1000.0) for value in values]
    counts = Counter(dates)
    first_day = min(counts)
    last_day = max(counts)
    start = first_day - timedelta(days=first_day.weekday())
    end = last_day + timedelta(days=6 - last_day.weekday())
    weeks = (end - start).days // 7 + 1

    width = LEFT + weeks * (CELL + GAP) + RIGHT
    height = TOP + 7 * (CELL + GAP) + BOTTOM
    image = Image.new("RGB", (width, height), "#ffffff")
    draw = ImageDraw.Draw(image)
    font_title = load_font(20)
    font_sub = load_font(12)
    font_small = load_font(10)
    font_label = load_font(12)

    draw.text((LEFT, 18), "WorkBuddy Agent Usage Heatmap", fill="#17202a", font=font_title)
    draw.text(
        (LEFT, 50),
        f"{first_day.isoformat()} to {last_day.isoformat()} | daily session count",
        fill="#566573",
        font=font_sub,
    )

    for row, name in enumerate(WEEKDAYS):
        y = TOP + row * (CELL + GAP) + 6
        draw.text((12, y), name, fill="#34495e", font=font_label)

    seen_months: set[int] = set()
    for week in range(weeks):
        week_start = start + timedelta(weeks=week)
        month = week_start.month
        if month not in seen_months:
            seen_months.add(month)
            draw.text(
                (LEFT + week * (CELL + GAP), 72),
                MONTHS[month - 1],
                fill="#1f618d",
                font=font_label,
            )

    for week in range(weeks):
        for row in range(7):
            day = start + timedelta(weeks=week, days=row)
            x = LEFT + week * (CELL + GAP)
            y = TOP + row * (CELL + GAP)
            if day < first_day or day > last_day:
                draw.rectangle([x, y, x + CELL, y + CELL], fill="#f7f9f9", outline="#d5d8dc")
                continue
            count = counts.get(day, 0)
            index = color_index(count)
            draw.rectangle([x, y, x + CELL, y + CELL], fill=COLORS[index], outline="#d5d8dc")
            text_color = "#ffffff" if index >= 3 else "#17202a"
            draw.text(
                (x + CELL // 2, y + CELL - 10),
                str(day.day),
                fill=text_color,
                font=font_small,
                anchor="mm",
            )

    legend_y = TOP + 7 * (CELL + GAP) + 18
    draw.text((LEFT, legend_y - 2), "Legend", fill="#34495e", font=font_label)
    for index, label in enumerate(LEGEND):
        x = LEFT + 70 + index * 78
        draw.rectangle([x, legend_y, x + CELL, legend_y + CELL], fill=COLORS[index], outline="#d5d8dc")
        draw.text((x + CELL + 6, legend_y + 6), label, fill="#34495e", font=font_small)
    draw.text(
        (LEFT, legend_y + 46),
        "Source: WorkBuddy local sessions table",
        fill="#566573",
        font=font_sub,
    )

    image.save(OUTPUT)
    print(f"saved {OUTPUT} size={image.size} bytes={OUTPUT.stat().st_size}")
    print(f"range={first_day.isoformat()}..{last_day.isoformat()} days={len(counts)}")


if __name__ == "__main__":
    main()
