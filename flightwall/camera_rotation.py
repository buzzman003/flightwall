"""Local family-hours exception. Legacy saves affect cameras only."""
from datetime import date, timedelta
import json
from pathlib import Path

from .config import private_json

FILE = "camera-rotation.json"
MAX_DAYS = 31


def _valid(start, resume):
    if type(start) is not str or type(resume) is not str:
        return False
    first, last = date.fromisoformat(start), date.fromisoformat(resume)
    return (start == first.isoformat() and resume == last.isoformat()
            and 0 < (last - first).days <= MAX_DAYS)


def load(directory):
    if directory is None:
        return None
    try:
        path = Path(directory) / FILE
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 256:
            return None
        record = json.loads(path.read_bytes())
        if not isinstance(record, dict):
            return None
        if set(record) == {"start", "resume"}:
            record["scope"] = "camera"
        if (set(record) == {"start", "resume", "scope"} and record["scope"] in ("camera", "all")
                and _valid(record["start"], record["resume"])):
            return record
    except (OSError, ValueError, TypeError, RecursionError):
        pass
    return None


def includes(record, day, *, cameras=False):
    """Recheck the exclusive local return date even on paused frames."""
    return bool(record and (record["scope"] == "all" or cameras)
                and record["start"] <= day < record["resume"])


def current(directory, today):
    return options(directory, today)["resume"]


def set_resume(directory, today, resume, *, scope="camera"):
    start = today.isoformat()
    if scope not in ("camera", "all") or (resume is not None and not _valid(start, resume)):
        raise ValueError
    record = {} if resume is None else {"start": start, "resume": resume}
    if record and scope == "all":
        record["scope"] = scope
    private_json(Path(directory) / FILE, record)
    return resume


def options(directory, today):
    record = load(directory)
    active = includes(record, today.isoformat(), cameras=True)
    return {"resume": record["resume"] if active else None,
            "scope": record["scope"] if active else None,
            "latest": (today + timedelta(days=MAX_DAYS)).isoformat()}
