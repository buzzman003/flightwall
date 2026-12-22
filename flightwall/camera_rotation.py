"""One bounded, local-date exception for the TV camera card only."""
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


def current(directory, today):
    if directory is None:
        return None
    try:
        path = Path(directory) / FILE
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 256:
            return None
        record = json.loads(path.read_bytes())
        if (isinstance(record, dict) and set(record) == {"start", "resume"}
                and _valid(record["start"], record["resume"])
                and record["start"] <= today.isoformat() < record["resume"]):
            return record["resume"]
    except (OSError, ValueError, TypeError, RecursionError):
        pass
    return None


def set_resume(directory, today, resume):
    start = today.isoformat()
    if resume is not None and not _valid(start, resume):
        raise ValueError
    private_json(Path(directory) / FILE, {} if resume is None else {"start": start, "resume": resume})
    return resume


def options(directory, today):
    return {"resume": current(directory, today), "latest": (today + timedelta(days=MAX_DAYS)).isoformat()}
