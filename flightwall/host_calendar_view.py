"""Render a read-only booking calendar for the private television display."""
from datetime import date, timedelta
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from .guest_operations import GUEST_CALENDAR_DAYS
from .household_policy import GUEST_CALENDAR_PER_PAGE, home_briefing_sections


BOOKING_GRID_BOX = (14, 54, 484, 170)
_COLORS = {
    "clear": "#e9eef4",
    "booked": "#356acc",
    "arrival": "#198563",
    "departure": "#e69a36",
    "turnover": "#8261c5",
    "overlap": "#ca5366",
}


def calendar_page(state, config, now):
    section = home_briefing_sections(state, config, now).get("guest_calendar")
    page = state.get("briefing_page", 0)
    if section is None or type(page) is not int or page < 0:
        return None
    start = page * GUEST_CALENDAR_PER_PAGE
    rows = section["rows"][start:start + GUEST_CALENDAR_PER_PAGE]
    if not rows:
        return None
    pages = (len(section["rows"]) + GUEST_CALENDAR_PER_PAGE - 1) // GUEST_CALENDAR_PER_PAGE
    return (section["day"], tuple((row["listing"], tuple(row["days"])) for row in rows), page + 1, pages)


def _fit(draw, label, font, width):
    if draw.textlength(label, font=font) <= width:
        return label
    while label and draw.textlength(label + "…", font=font) > width:
        label = label[:-1]
    return label.rstrip() + "…" if label else ""


@lru_cache(maxsize=2)
def draw_booking_grid(day, rows, size):
    image = Image.new("RGB", size, "#f6f8fc")
    draw = ImageDraw.Draw(image)
    width, height = size
    margin = max(5, round(width * .02))
    label_width = round(width * .32)
    col_width = (width - margin - label_width) / GUEST_CALENDAR_DAYS
    header_height = round(height * .16)
    footer_height = round(height * .12)
    row_height = (height - header_height - footer_height) / GUEST_CALENDAR_PER_PAGE
    text_font = ImageFont.load_default(max(8, round(row_height * .58)))
    small_font = ImageFont.load_default(max(7, round(row_height * .45)))
    number_font = ImageFont.load_default(max(9, round(row_height * .66)))
    draw.rectangle((0, 0, width, header_height), fill="#132842")
    draw.text((margin, header_height / 2), "Listing", fill="#e5eef9", font=text_font, anchor="lm")
    first = date.fromisoformat(day)
    for offset in range(GUEST_CALENDAR_DAYS):
        current = first + timedelta(days=offset)
        middle = label_width + (offset + .5) * col_width
        draw.text((middle, header_height * .28), current.strftime("%a").upper(),
                  fill="#bacde4", font=small_font, anchor="mm")
        draw.text((middle, header_height * .70), f"{current.month}/{current.day}",
                  fill="white", font=number_font, anchor="mm")
    for index, (listing, days) in enumerate(rows):
        top = header_height + index * row_height
        draw.rectangle((0, top, width, top + row_height), fill="#edf2f8" if index % 2 else "#f6f8fc")
        label = _fit(draw, listing, text_font, label_width - 2 * margin)
        draw.text((margin, top + row_height / 2), label, fill="#152940", font=text_font, anchor="lm")
        gap = max(1, round(row_height * .11))
        for offset, state in enumerate(days):
            left = label_width + offset * col_width + gap
            right = label_width + (offset + 1) * col_width - gap
            draw.rounded_rectangle((left, top + gap, right, top + row_height - gap), radius=gap,
                                   fill=_COLORS[state])
    entries = (("booked", "Booked"), ("arrival", "Check-in"), ("departure", "Checkout"),
               ("turnover", "Turnover"), ("overlap", "Overlap"))
    cell_width = (width - 2 * margin) / len(entries)
    y = height - footer_height / 2
    chip = max(4, round(row_height * .43))
    for index, (key, label) in enumerate(entries):
        x = margin + index * cell_width
        draw.rectangle((x, y - chip / 2, x + chip, y + chip / 2), fill=_COLORS[key])
        draw.text((x + chip + margin / 2, y), label, fill="#28425f", font=small_font, anchor="lm")
    return image
