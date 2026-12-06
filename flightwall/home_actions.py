"""Small TV-only action counts from verified owner sources."""
import json
import re
from datetime import timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .feeds import parse_time
from .guest_message_brief import actionable_message_brief, message_action_detail, message_brief
from .time_format import format_time


MAIL_CATEGORIES = ("legal", "military", "medical")
ACTION_LABELS = {
    "booking_review": ("DIRECT BOOKING TO REVIEW", "DIRECT BOOKINGS TO REVIEW", "OPEN HOSPITABLE"),
    "guest_reply": ("GUEST MESSAGE TO REVIEW", "GUEST MESSAGES TO REVIEW", ""),
    "booking_verification": ("DIRECT BOOKING REQUEST", "DIRECT BOOKING REQUESTS", "AWAITING GUEST VERIFICATION"),
    "appointment": ("PRIORITY APPOINTMENT", "PRIORITY APPOINTMENTS", "NEXT 6 HOURS"),
    "legal": ("LEGAL EMAIL TO REVIEW", "LEGAL EMAILS TO REVIEW", ""),
    "military": ("MILITARY EMAIL TO REVIEW", "MILITARY EMAILS TO REVIEW", ""),
    "medical": ("MEDICAL EMAIL TO REVIEW", "MEDICAL EMAILS TO REVIEW", ""),
}
HOME_FOCUS_CODES = {
    "guest_reply": "guest_question", "booking_verification": "awaiting_verification",
    "appointment": "upcoming_appointment",
    "legal": "inbox_a", "military": "inbox_b", "medical": "inbox_c",
}


def validate_senders(value):
    from .home_action_mail import sender_rules
    from .messages import MessageError

    try:
        rules = sender_rules(json.dumps(value) if isinstance(value, dict) else value)
        result = {}
        for address, category in sorted(rules.items()):
            result.setdefault(category, []).append(address)
        return json.dumps(result, separators=(",", ":"))
    except (TypeError, ValueError, MessageError, RecursionError, AttributeError):
        raise ValueError("Use exact email addresses grouped as legal, military, or medical.") from None


def enabled(config):
    return (config.get("home_actions_enabled") is True and config.get("demo") is False
            and config.get("presence_enabled") is True and config.get("guest_mode") is False)


def appointment_count(events, terms, synced, now):
    """Count only named, timed primary-calendar entries; never project a title."""
    try:
        expiry = parse_time(synced) + timedelta(minutes=30)
        if not timedelta(0) < expiry - now <= timedelta(minutes=30):
            return None
        rules = [re.compile(r"(?<!\w)" + re.escape(phrase.casefold()) + r"(?!\w)")
                 for phrase in json.loads(terms)]
    except (TypeError, ValueError, OverflowError):
        return None
    endings = []
    for row in events:
        try:
            if row.get("date") or not any(rule.search(row["title"].casefold()) for rule in rules):
                continue
            start, end = parse_time(row["start"]), parse_time(row["end"])
            if now < end and start < end and start <= now + timedelta(hours=6):
                endings.append(end)
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError):
            continue
    return (len(endings), min(expiry, *endings).isoformat()) if endings else None


def action_rows(booking, guest_messages, mail, appointments):
    """Keep only closed categories, bounded counts and source expirations."""
    rows = {}

    def collect(kind, count, expiry, **details):
        if type(count) is int and 0 < count <= 100 and isinstance(expiry, str):
            rows[kind] = {"kind": kind, "count": count, "expires_at": expiry, **details}

    if booking:
        collect("booking_review", booking.get("review_count"), booking.get("expires_at"))
        collect("booking_verification", booking.get("verification_count"), booking.get("expires_at"))
    if guest_messages:
        try:
            briefs = [brief for row in guest_messages["rows"] if (brief := actionable_message_brief(row))]
            if briefs:
                lead = next((brief for brief in briefs if brief["action"] == "investigate"), briefs[0])
                collect("guest_reply", len(briefs),
                        (parse_time(guest_messages["synced"]) + timedelta(minutes=20)).isoformat(),
                        action=lead["action"], topic=lead.get("topic"),
                        minutes=lead.get("minutes"), summary=lead.get("summary"))
        except (TypeError, ValueError, KeyError, OverflowError):
            pass
    if mail and isinstance(mail.get("counts"), dict):
        unread = mail.get("unread_counts")
        unread = unread if isinstance(unread, dict) else {}
        newest = mail.get("newest")
        newest = newest if isinstance(newest, dict) else {}
        for category in MAIL_CATEGORIES:
            collect(category, mail["counts"].get(category), mail.get("expires_at"),
                    unread=unread.get(category), newest=newest.get(category))
    if appointments:
        collect("appointment", *appointments)
    return [rows[kind] for kind in ACTION_LABELS if kind in rows]


def _mail_detail(row, count, now, timezone_name):
    unread = row.get("unread")
    if type(unread) is not int or not 0 <= unread <= count:
        return ""
    read = count - unread
    try:
        observed = parse_time(row.get("newest"))
        if timedelta(0) <= now - observed <= timedelta(days=7):
            stamp = observed.astimezone(ZoneInfo(timezone_name))
            age_label = f"{stamp:%b} {stamp.day} {format_time(stamp)}".upper()
            return f"{unread} UNREAD / LAST {age_label}" if unread else f"READ, NO REPLY / LAST {age_label}"
    except (TypeError, ValueError, OverflowError, ZoneInfoNotFoundError):
        pass
    return " / ".join(part for part in (f"{unread} UNREAD" if unread else "",
                                         f"{read} READ, NO REPLY" if read else "") if part)


def _active_rows(status, config, now):
    if status.get("backend_available") is not True or not enabled(config):
        return []
    snapshot = status.get("snapshot") or {}
    phone = (status.get("presence") or {}).get("chris") or {}
    if snapshot.get("demo") is not False or phone.get("stale") is not False or phone.get("state") != "home":
        return []
    try:
        age = now - parse_time(phone.get("last_seen") or phone.get("observed_at"))
        if not -timedelta(minutes=2) <= age < timedelta(minutes=config.get("presence_ttl_minutes", 90)):
            return []
    except (TypeError, ValueError, OverflowError):
        return []
    rows = status.get("home_actions")
    result = {}
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict) or not isinstance(row.get("kind"), str) or row["kind"] not in ACTION_LABELS:
            continue
        count = row.get("count")
        if type(count) is not int or not 0 < count <= 100:
            continue
        try:
            if not timedelta(0) < parse_time(row.get("expires_at")) - now <= timedelta(minutes=30):
                continue
        except (TypeError, ValueError, OverflowError):
            continue
        if row["kind"] == "guest_reply" and not message_action_detail(row.get("action"), row.get("topic")):
            continue
        result.setdefault(row["kind"], row)
    return list(result.values())


def _action_code(row):
    # A booking approval or a reported issue stays ahead of supporting items.
    if row["kind"] == "guest_reply" and row.get("action") == "investigate":
        return None
    return HOME_FOCUS_CODES.get(row["kind"])


def _focus_codes(rows):
    return sorted({code for row in rows if (code := _action_code(row)) is not None})


def focus_candidates(status, config, now):
    return _focus_codes(_active_rows(status, config, now)) if config.get("home_action_focus_enabled") is True else []


def _guest_detail(row, config):
    action, topic = row.get("action"), row.get("topic")
    detail = message_action_detail(action, topic)
    if (config.get("guest_message_summaries_enabled") is True
            and config.get("guest_message_text_ai_enabled") is True):
        brief = message_brief({"action": action, "summary": row.get("summary")})
        if brief:
            return brief["summary"].upper()
    minutes = row.get("minutes")
    if topic in {"checkout_time", "checkin_time"} and type(minutes) is int and 0 <= minutes < 1440:
        hours, mins = divmod(minutes, 60)
        detail += f" / {hours % 12 or 12}:{mins:02d} {'AM' if hours < 12 else 'PM'}"
    return detail


def visible_actions(status, config, now):
    """Recheck presence and per-source expiration on every Home Today frame."""
    rows = _active_rows(status, config, now)
    preference = status.get("home_action_focus")
    codes = _focus_codes(rows)
    if (config.get("home_action_focus_enabled") is True and isinstance(preference, dict)
            and preference.get("candidates") == codes and preference.get("focus") in codes):
        choice = preference["focus"]
        rows.sort(key=lambda row: (_action_code(row) is not None, _action_code(row) != choice))
    result = []
    for row in rows:
        kind, count = row["kind"], row["count"]
        single, plural, detail = ACTION_LABELS[kind]
        if kind in MAIL_CATEGORIES:
            detail = _mail_detail(row, count, now, config.get("timezone", "UTC"))
        elif kind == "guest_reply":
            detail = _guest_detail(row, config)
        result.append({"label": f"{count} {single if count == 1 else plural}", "detail": detail})
    return result
