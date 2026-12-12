"""Turn explicitly selected Gmail threads into short-lived counts for the TV."""
from datetime import datetime, timedelta, timezone
from email.utils import getaddresses
import hashlib
import json
from pathlib import Path
import re
import threading

from .messages import GmailClient, MessageError, _address, _iso


CATEGORIES = ("legal", "military", "medical")
MAX_SENDERS = 30
MAX_THREADS = 24
MAX_PAGES = 2
MAX_THREAD_MESSAGES = 500
LOOKBACK = timedelta(days=7)
POLL_INTERVAL = timedelta(minutes=5)
SNAPSHOT_TTL = timedelta(minutes=15)
_EXCLUDED = {"DRAFT", "TRASH", "SPAM"}
_THREAD_ID = re.compile(r"[A-Za-z0-9_-]{1,256}")
_THREAD_METADATA = {"format": "metadata", "metadataHeaders": ["From"],
                    "fields": "messages(internalDate,labelIds,payload(headers(name,value)))"}


def sender_rules(value):
    """Validate a bounded private JSON object and match only exact senders."""
    if not isinstance(value, str) or len(value) > 8192:
        raise MessageError("Choose exact Home Today sender addresses by category.")
    try:
        source = json.loads(value)
    except (ValueError, RecursionError):
        raise MessageError("Choose exact Home Today sender addresses by category.") from None
    if not isinstance(source, dict) or source.keys() - set(CATEGORIES):
        raise MessageError("Use legal, military or medical Home Today sender categories.")
    result, size = {}, 0
    for category, entries in source.items():
        if not isinstance(entries, list) or size + len(entries) > MAX_SENDERS:
            raise MessageError("Choose up to 30 exact Home Today sender addresses.")
        size += len(entries)
        for value in entries:
            address = _address(value)
            if address in result and result[address] != category:
                raise MessageError("Choose a single Home Today category for each sender.")
            result[address] = category
    return result


def _sender(message):
    payload = message.get("payload")
    headers = payload.get("headers") if isinstance(payload, dict) else None
    if not isinstance(headers, list) or len(headers) > 32:
        return None
    values = [header.get("value") for header in headers if isinstance(header, dict)
              and isinstance(header.get("name"), str) and header["name"].casefold() == "from"]
    if (len(values) != 1 or not isinstance(values[0], str) or not 1 <= len(values[0]) <= 2048
            or any(ord(char) < 32 or ord(char) == 127 for char in values[0])):
        return None
    senders = getaddresses(values)
    try:
        return _address(senders[0][1]) if len(senders) == 1 else None
    except MessageError:
        return None


def _open_thread(thread, rules, start, now):
    messages = thread.get("messages")
    if not isinstance(messages, list) or not 1 <= len(messages) <= MAX_THREAD_MESSAGES:
        raise MessageError("Gmail did not return complete Home Today thread metadata.")
    latest_sent, latest_inbound = None, None
    for message in messages:
        labels = message.get("labelIds", []) if isinstance(message, dict) else None
        if not isinstance(labels, list) or any(not isinstance(label, str) for label in labels):
            raise MessageError("Gmail did not return complete Home Today thread metadata.")
        if _EXCLUDED.intersection(labels) or ("SENT" not in labels and "INBOX" not in labels):
            continue
        timestamp = message.get("internalDate")
        if not isinstance(timestamp, str) or not re.fullmatch(r"[0-9]{1,16}", timestamp):
            raise MessageError("Gmail did not return a valid Home Today thread time.")
        try:
            received = datetime.fromtimestamp(int(timestamp) / 1000, timezone.utc)
        except (ValueError, OSError, OverflowError):
            raise MessageError("Gmail did not return a valid Home Today thread time.") from None
        if not start <= received <= now:
            continue
        if "SENT" in labels:
            latest_sent = max(latest_sent, received) if latest_sent else received
        else:
            category = rules.get(_sender(message))
            if category and (latest_inbound is None or received >= latest_inbound[0]):
                latest_inbound = received, category, "UNREAD" in labels
    if latest_inbound is not None and (latest_sent is None or latest_sent < latest_inbound[0]):
        return latest_inbound
    return None


class HomeActionMail:
    """Keep only grant-bound total and unread counts from Gmail read-only metadata."""

    def __init__(self, data_dir):
        self.client = GmailClient(Path(data_dir) / "accounts" / "chris")
        self._poll_lock = threading.Lock()
        self._attempt = None
        self._result = None

    def _binding(self, rules):
        token = self.client._token()
        refresh_token = token.get("refresh_token")
        if not isinstance(refresh_token, str) or not 1 <= len(refresh_token) <= 16384:
            raise MessageError("Connect Chris's Gmail in setup.")
        grant = [token["client_id"], refresh_token, sorted(rules.items())]
        return hashlib.sha256(json.dumps(grant, separators=(",", ":")).encode()).digest()

    @staticmethod
    def _rules(config):
        if config.get("home_actions_enabled") is not True or config.get("guest_mode") is True:
            return {}
        return sender_rules(config.get("home_action_senders", "{}"))

    def refresh(self, config, now):
        if not isinstance(now, datetime) or now.utcoffset() is None or not self._poll_lock.acquire(blocking=False):
            return
        try:
            rules = self._rules(config)
            if not rules:
                self._result = None
                self._attempt = None
                return
            binding = self._binding(rules)
            if (self._attempt and binding == self._attempt[0]
                    and timedelta(0) <= now - self._attempt[1] < POLL_INTERVAL):
                return
            self._attempt = binding, now
            counts, unread_counts, newest = self._fetch(rules, now)
            if binding == self._binding(rules):
                self._result = binding, now, counts, unread_counts, newest
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            # A transient failure does not extend a prior count's validity.
            pass
        finally:
            self._poll_lock.release()

    def _fetch(self, rules, now):
        start = now - LOOKBACK
        match = " ".join(f'from:"{address}"' for address in sorted(rules))
        query = f"in:inbox after:{int(start.timestamp())} before:{int(now.timestamp()) + 1} {{{match}}}"
        parameters = {"q": query, "labelIds": ["INBOX"], "includeSpamTrash": "false",
                      "maxResults": MAX_THREADS, "fields": "threads(id),nextPageToken,resultSizeEstimate"}
        summaries = []
        for _ in range(MAX_PAGES):
            page = self.client.api("/threads", dict(parameters))
            batch = page.get("threads", [])
            if not isinstance(batch, list):
                raise MessageError("Gmail returned an invalid Home Today thread list.")
            summaries.extend(batch[:MAX_THREADS])
            cursor = page.get("nextPageToken")
            if (not isinstance(cursor, str) or not 0 < len(cursor) <= 2048
                    or cursor == parameters.get("pageToken") or not 0 < len(batch) <= MAX_THREADS):
                break
            parameters["pageToken"] = cursor
        seen = set()
        counts = dict.fromkeys(CATEGORIES, 0)
        unread_counts = dict.fromkeys(CATEGORIES, 0)
        newest = {}
        for summary in summaries:
            identifier = summary.get("id") if isinstance(summary, dict) else None
            if not isinstance(identifier, str) or not _THREAD_ID.fullmatch(identifier) or identifier in seen:
                continue
            seen.add(identifier)
            state = _open_thread(self.client.api("/threads/" + identifier, _THREAD_METADATA), rules, start, now)
            if state:
                received, category, unread = state
                counts[category] += 1
                unread_counts[category] += unread
                newest[category] = max(newest.get(category, received), received)
        return counts, unread_counts, newest

    def snapshot(self, config, now):
        saved = self._result
        if not saved:
            return {}
        try:
            binding, observed, counts, unread_counts, newest = saved
            rules = self._rules(config)
            if rules and timedelta(0) <= now - observed < SNAPSHOT_TTL and binding == self._binding(rules):
                return {"counts": dict(counts), "unread_counts": dict(unread_counts),
                        "newest": {category: _iso(stamp) for category, stamp in newest.items()},
                        "expires_at": _iso(observed + SNAPSHOT_TTL)}
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError):
            pass
        return {}
