"""Small TV-only action counts from verified owner sources."""
import json
import re
from datetime import timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .feeds import parse_time
from .guest_message_brief import actionable_message_brief, message_action_detail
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
                        action=lead["action"], topic=lead.get("topic"))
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


def visible_actions(status, config, now):
    """Recheck presence and per-source expiration on every Home Today frame."""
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
    result = []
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
        single, plural, detail = ACTION_LABELS[row["kind"]]
        if row["kind"] in MAIL_CATEGORIES:
            detail = _mail_detail(row, count, now, config.get("timezone", "UTC"))
        elif row["kind"] == "guest_reply":
            detail = message_action_detail(row.get("action"), row.get("topic"))
            if not detail:
                continue
        result.append({"label": f"{count} {single if count == 1 else plural}", "detail": detail})
    return result[:len(ACTION_LABELS)]
