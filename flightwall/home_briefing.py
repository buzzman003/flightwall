"""Presence-gated public briefing and private guest operations."""
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .briefing_public import HEADLINE_MAX_AGE, MAX_EVENT_ROWS, fetch_events, fetch_headline_candidates, select_headlines
from .feeds import parse_time
from .guest_message_brief import message_brief, message_priority
from .guest_operations import (GUEST_CALENDAR_DAYS, GUEST_CALENDAR_STATES, LISTING_LABEL_LIMIT,
                               MAX_CALENDAR_LISTINGS, MESSAGE_LOOKBACK_DAYS, fetch_host_operations, fetch_operations)


SEED_FILE = "guest-ops-snapshot.json"
PUBLIC_SECTIONS = {"headlines": fetch_headline_candidates, "events": fetch_events}
REFRESH = {"headlines": timedelta(minutes=30), "events": timedelta(hours=2),
           "guest_ops": timedelta(minutes=15), "guest_support": timedelta(minutes=15)}
HOST_THREAD_RETRY = timedelta(seconds=90)
FRESHNESS = {"headlines": timedelta(hours=3), "events": timedelta(hours=8),
             "guest_ops": timedelta(hours=2), "guest_staying": timedelta(minutes=35),
             "guest_messages": timedelta(minutes=20), "guest_calendar": timedelta(minutes=35)}
HOST_SECTIONS = {"guest_ops", "guest_staying", "guest_messages", "guest_calendar"}
TV_PERMISSIONS = ("guest_ops_details_enabled", "guest_ops_support_mail_enabled", "guest_ops_summary_enabled",
                  "guest_message_summaries_enabled", "guest_message_text_ai_enabled",
                  "guest_calendar_enabled", "home_briefing_public_fallback_enabled",
                  "home_briefing_public_fallback_all_day")
MAX_HOST_ROWS = 128
SUPPORT_MAIL = "guest_support"


def enabled(config):
    return (config.get("demo") is False and config.get("presence_enabled") is True
            and config.get("guest_mode") is False
            and (config.get("home_briefing_enabled") is True or config.get("guest_ops_enabled") is True))


def permitted(config, context):
    return enabled(config) and isinstance(context, dict) and context.get("chris_home") is True


def _day(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("Use a calendar date")
    return parsed


def _label(value, limit):
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and bool(value.strip())


def _host_rows(section, rows, today):
    projected = []
    for row in rows:
        if not isinstance(row, dict):
            return None
        try:
            day = _day(row.get("date"))
        except (TypeError, ValueError):
            return None
        kind = row.get("kind")
        if section == "guest_ops" and (kind not in ("arrival", "departure") or not 0 <= (day - today).days <= 1):
            return None
        if section == "guest_staying" and day < today:
            return None
        if section == "guest_messages" and (kind not in ("pending", "support") or day > today):
            return None
        if section == "guest_messages" and kind == "pending" and (today - day).days > MESSAGE_LOOKBACK_DAYS:
            continue
        item = {"date": day.isoformat()}
        if section != "guest_staying":
            item["kind"] = kind
        if section == "guest_messages" and kind == "support" and row.get("source") == "airbnb_mail":
            item["source"] = "airbnb_mail"
        if section == "guest_messages" and kind == "pending":
            brief = message_brief(row.get("message_brief"))
            if brief is not None:
                item["message_brief"] = brief
        for key, limit in (("guest", 70), ("listing", 90), ("platform", 24)):
            if _label(row.get(key), limit):
                item[key] = row[key]
        projected.append(item)
    return projected


def _guest_calendar_rows(rows):
    if not 0 < len(rows) <= MAX_CALENDAR_LISTINGS:
        return None
    projected = []
    for row in rows:
        if not isinstance(row, dict):
            return None
        listing, days = row.get("listing"), row.get("days")
        if not _label(listing, LISTING_LABEL_LIMIT) or not isinstance(days, list) or len(days) != GUEST_CALENDAR_DAYS:
            return None
        if not all(isinstance(day, str) and day in GUEST_CALENDAR_STATES for day in days):
            return None
        projected.append({"listing": listing, "days": days.copy()})
    return projected


def visible_sections(payload, now, timezone_name):
    """Validate a fresh snapshot and project only the presentation fields."""
    if not isinstance(payload, dict):
        return {}
    try:
        zone = ZoneInfo(timezone_name)
        today = now.astimezone(zone).date()
    except (TypeError, ValueError, ZoneInfoNotFoundError):
        return {}
    result = {}
    for section, max_age in FRESHNESS.items():
        data = payload.get(section)
        if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
            continue
        try:
            synced = parse_time(data.get("synced"))
        except (TypeError, ValueError, OverflowError):
            continue
        if not timedelta(0) <= now - synced < max_age:
            continue
        if section == "guest_calendar":
            if data.get("detail") is True and data.get("day") == today.isoformat():
                rows = _guest_calendar_rows(data["rows"])
                if rows:
                    result[section] = {"synced": synced.isoformat(), "day": today.isoformat(), "detail": True, "rows": rows}
            continue
        detail = section in HOST_SECTIONS and data.get("detail") is True
        if detail:
            if data.get("day") != today.isoformat() or len(data["rows"]) > MAX_HOST_ROWS:
                continue
            rows = _host_rows(section, data["rows"], today)
            if rows is not None and (rows or section in {"guest_ops", "guest_staying"}):
                result[section] = {"synced": synced.isoformat(), "day": today.isoformat(), "detail": True, "rows": rows}
            continue
        row_limit = MAX_EVENT_ROWS if section == "events" else 6
        if section in {"guest_staying", "guest_messages"} or len(data["rows"]) > row_limit:
            continue
        rows = []
        for row in data["rows"]:
            if not isinstance(row, dict):
                continue
            try:
                day = _day(row.get("date"))
            except (TypeError, ValueError):
                continue
            if section == "guest_ops":
                counts = [row.get(key) for key in ("arrivals", "departures")]
                if all(type(n) is int and 0 <= n <= 1000 for n in counts):
                    rows.append({"date": day.isoformat(), "arrivals": counts[0], "departures": counts[1]})
            elif _label(row.get("title"), 160) and _label(row.get("source"), 48):
                public = {key: row[key] for key in ("title", "source", "date")}
                if section == "headlines":
                    if not today - timedelta(days=3) <= day <= today:
                        continue
                    if "published_at" in row:
                        try:
                            stamp = parse_time(row["published_at"])
                            if (not timedelta(0) <= now - stamp <= HEADLINE_MAX_AGE
                                    or stamp.astimezone(zone).date() != day):
                                continue
                        except (TypeError, ValueError, OverflowError):
                            continue
                        public["published_at"] = stamp.isoformat()
                    rows.append(public)
                elif today <= day <= today + timedelta(days=30):
                    if _label(row.get("location"), 160):
                        public["location"] = row["location"]
                    if row.get("all_day") is True:
                        public["all_day"] = True
                    elif row.get("start"):
                        try:
                            start = parse_time(row["start"])
                            if start.astimezone(zone).date() == day:
                                public["start"] = start.isoformat()
                            end = parse_time(row["end"]) if "start" in public and row.get("end") else None
                            if end is not None and timedelta(0) < end - start <= timedelta(days=7):
                                if end <= now:
                                    continue
                                public["end"] = end.isoformat()
                        except (TypeError, ValueError, OverflowError):
                            pass
                    rows.append(public)
        if section == "guest_ops" and sorted(r["date"] for r in rows) != [
            (today + timedelta(days=offset)).isoformat() for offset in range(4)
        ]:
            continue
        if rows:
            result[section] = {"synced": synced.isoformat(), "rows": rows}
    return result


def voice_summary(sections, today):
    """Project the public headlines and numeric host totals without guest data."""
    response = {}
    headlines = sections.get("headlines", {}).get("rows", [])
    if headlines:
        response["headlines"] = [{"title": row["title"], "source": row["source"]} for row in headlines[:3]]
    operations = sections.get("guest_ops")
    if operations is not None:
        summary = {}
        for key, day in (("today", today), ("tomorrow", today + timedelta(days=1))):
            rows = [row for row in operations["rows"] if row["date"] == day.isoformat()]
            if operations.get("detail") is True:
                summary[key] = {"arrivals": sum(row["kind"] == "arrival" for row in rows),
                                "departures": sum(row["kind"] == "departure" for row in rows)}
            elif rows:
                summary[key] = {field: rows[0][field] for field in ("arrivals", "departures")}
        if "guest_staying" in sections:
            summary["staying"] = len(sections["guest_staying"]["rows"])
        if summary:
            response["guest_ops"] = summary
    return response


def voice_payload(value):
    """Enforce the separate voice route's public headline and numeric-only schema."""
    if not isinstance(value, dict):
        return {}
    response = {}
    headlines = value.get("headlines")
    if isinstance(headlines, list):
        rows = [{"title": row["title"], "source": row["source"]} for row in headlines[:3]
                if isinstance(row, dict) and _label(row.get("title"), 160) and _label(row.get("source"), 48)]
        if rows:
            response["headlines"] = rows
    operations = value.get("guest_ops")
    if isinstance(operations, dict):
        def count(value):
            return type(value) is int and 0 <= value <= 1000

        summary = {}
        for day in ("today", "tomorrow"):
            values = operations.get(day)
            if isinstance(values, dict) and all(count(values.get(key)) for key in ("arrivals", "departures")):
                summary[day] = {key: values[key] for key in ("arrivals", "departures")}
        if count(operations.get("staying")):
            summary["staying"] = operations["staying"]
        if summary:
            response["guest_ops"] = summary
    return response


class HomeBriefing:
    """Refresh on a single worker and expose only validated rows to the TV."""

    def __init__(self, data_dir, config_getter, *, message_summary=None):
        self.data_dir = Path(data_dir)
        self.config = config_getter
        self.message_summary = message_summary
        self.sections = {}
        self.attempts = {}
        self.host_retry_scope = None

    def _token(self):
        try:
            with (self.data_dir / "hospitable.key").open(encoding="utf-8") as stream:
                token = stream.read(4097).strip()
            if 4 <= len(token) <= 4096 and token.isascii() and token.isprintable() and not any(c.isspace() for c in token):
                return token
        except (OSError, ValueError):
            pass
        return None

    def _seed(self):
        try:
            with (self.data_dir / SEED_FILE).open("rb") as stream:
                raw = stream.read(8193)
            return json.loads(raw) if len(raw) <= 8192 else None
        except (OSError, ValueError, RecursionError):
            return None

    def _due(self, section, now, scope):
        last = self.attempts.get(section)
        if last and last[0] == scope and timedelta(0) <= now - last[1] < REFRESH[section]:
            return False
        self.attempts[section] = scope, now
        return True

    def refresh(self, now, *, allow_host=True):
        config = self.config()
        if not enabled(config):
            return
        zone_name = config["timezone"]
        if config.get("home_briefing_enabled") is True:
            local = now.astimezone(ZoneInfo(zone_name))
            for section, fetch in PUBLIC_SECTIONS.items():
                if section == "headlines":
                    edition = zone_name, local.date(), local.hour // 6
                    if self._due(section, now, edition):
                        self._refresh_headlines(now, lambda: fetch(now, zone_name), edition)
                elif self._due(section, now, zone_name):
                    self._refresh_section(section, now, lambda: fetch(now, zone_name))
        if allow_host and config.get("guest_ops_enabled") is True:
            today = now.astimezone(ZoneInfo(zone_name)).date()
            token = self._token()
            if token:
                binding = hashlib.sha256(token.encode("ascii")).digest()
                detail = config.get("guest_ops_details_enabled") is True
                summaries = config.get("guest_message_summaries_enabled") is True
                text_ai = summaries and config.get("guest_message_text_ai_enabled") is True
                calendar = detail and config.get("guest_calendar_enabled") is True
                scope = zone_name, today, binding, detail, summaries, text_ai, calendar
                if self._due("guest_ops", now, scope):
                    retry = self.host_retry_scope == scope
                    self.host_retry_scope = None
                    if detail:
                        section_missing = self._refresh_host(token, today, now.astimezone(ZoneInfo(zone_name)),
                                                             binding, summaries, text_ai, calendar)
                        if section_missing and not retry:
                            # Make one early retry when some of the host feed succeeded.
                            self.attempts["guest_ops"] = scope, now - REFRESH["guest_ops"] + HOST_THREAD_RETRY
                            self.host_retry_scope = scope
                    else:
                        self._refresh_section("guest_ops", now, lambda: fetch_operations(token, today), binding)
                if (detail and config.get("guest_ops_support_mail_enabled") is True
                        and self._due(SUPPORT_MAIL, now, (zone_name, today, binding))):
                    self._refresh_support(now, zone_name, today, binding)

    def _refresh_host(self, token, today, now, binding, summaries, text_ai, calendar):
        try:
            options = {"message_summary": self.message_summary} if summaries and self.message_summary else {}
            if text_ai and self.message_summary is not None:
                options["message_text_summary"] = self.message_summary.summarize_text
            if calendar:
                options["include_calendar"] = True
            sections = fetch_host_operations(token, today, now=now, **options)
        except (OSError, TypeError, ValueError, OverflowError, RecursionError):
            sections = None
        if not isinstance(sections, dict):
            # A new reply could have closed yesterday's task. Never keep
            # prompting the host after an unsuccessful inbox refresh.
            self.sections = {key: value for key, value in self.sections.items() if key != "guest_messages"}
            return True
        rest = {key: value for key, value in self.sections.items() if key not in HOST_SECTIONS}
        for key in HOST_SECTIONS:
            if isinstance(sections.get(key), list):
                rest[key] = {"synced": now.isoformat(), "day": today.isoformat(), "detail": True,
                             "rows": sections[key], "binding": binding}
        self.sections = rest
        return bool(sections) and ("guest_messages" not in sections
                                   or calendar and "guest_calendar" not in sections)

    def _refresh_support(self, now, zone_name, today, binding):
        from .host_support_mail import fetch_airbnb_support

        # Clear a failed/empty inbox check instead of continuing to show an old task.
        try:
            rows = fetch_airbnb_support(self.data_dir / "accounts" / "chris", now, zone_name)
        except (OSError, TypeError, ValueError, OverflowError, RecursionError):
            rows = []
        rows = [dict(row, source="airbnb_mail") for row in rows]
        self.sections = self.sections | {SUPPORT_MAIL: {"synced": now.isoformat(), "day": today.isoformat(),
                                                        "detail": True, "rows": rows, "binding": binding}}

    def _refresh_headlines(self, now, fetch, edition):
        try:
            candidates = fetch()
            if candidates:
                previous = self.sections.get("headlines", {})
                recent = {title: seen_at for title, seen_at in previous.get("recent", {}).items()
                          if timedelta(0) <= now - seen_at <= HEADLINE_MAX_AGE}
                rows = select_headlines(candidates, previous.get("rows", ()),
                                        new_edition=previous.get("edition") != edition, recently_shown=recent)
                recent.update((row["title"].casefold(), now) for row in rows)
                self.sections = self.sections | {"headlines": {"synced": now.isoformat(), "rows": rows,
                                                                "edition": edition, "recent": recent}}
        except (OSError, TypeError, ValueError, OverflowError, RecursionError):
            # Let the prior verified edition expire normally on a failed publisher check.
            pass

    def _refresh_section(self, section, now, fetch, binding=None):
        try:
            rows = fetch()
            if isinstance(rows, list):
                self.sections = self.sections | {section: {"synced": now.isoformat(), "rows": rows, "binding": binding}}
        except (OSError, TypeError, ValueError, OverflowError, RecursionError):
            # Credentials, provider responses and failure details stay out of logs.
            pass

    def snapshot(self, now, config, *, allow_host=True):
        sections = self.sections.copy()
        if config.get("home_briefing_enabled") is not True:
            sections.pop("headlines", None)
            sections.pop("events", None)
        if not allow_host:
            return visible_sections({key: sections[key] for key in PUBLIC_SECTIONS if key in sections},
                                    now, config["timezone"])
        host_enabled = config.get("guest_ops_enabled") is True
        detail_enabled = host_enabled and config.get("guest_ops_details_enabled") is True
        token = self._token() if host_enabled else None
        binding = hashlib.sha256(token.encode("ascii")).digest() if token else None
        for key in HOST_SECTIONS:
            section = sections.get(key, {})
            if (not token or section.get("binding") != binding
                    or (section.get("detail") is True and not detail_enabled)):
                sections.pop(key, None)
        if config.get("guest_calendar_enabled") is not True:
            sections.pop("guest_calendar", None)
        if host_enabled and not token:
            seed = self._seed()
            if isinstance(seed, dict):
                # Existing files remain a counts-only format, independent of the live opt-in.
                sections["guest_ops"] = {key: seed.get(key) for key in ("synced", "rows")}
        zone_name = config["timezone"]
        result = visible_sections(sections, now, zone_name)
        for row in result.get("guest_messages", {}).get("rows", []):
            if (config.get("guest_message_summaries_enabled") is not True
                    or (config.get("guest_message_text_ai_enabled") is not True
                        and "summary" in row.get("message_brief", {}))):
                row.pop("message_brief", None)
        support = sections.get(SUPPORT_MAIL, {})
        if (detail_enabled and token and support.get("binding") == binding
                and config.get("guest_ops_support_mail_enabled") is True):
            mail = visible_sections({"guest_messages": support}, now, zone_name).get("guest_messages")
            if mail:
                pending = result.get("guest_messages")
                if pending:
                    combined = pending["rows"] + mail["rows"]
                    pending["rows"] = sorted(combined, key=lambda row: row["date"], reverse=True)[:MAX_HOST_ROWS]
                    pending["synced"] = min(pending["synced"], mail["synced"])
                else:
                    result["guest_messages"] = mail
        if "guest_messages" in result:
            result["guest_messages"]["rows"].sort(key=message_priority)
        return result
