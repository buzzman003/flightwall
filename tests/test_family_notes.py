"""No network, media devices or external decoders. Synthetic browser requests only."""
from datetime import datetime, timezone
import io
import json
import os
import stat
import subprocess
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from flightwall import family_media, family_notes as notes
from test_family_companion import phone, join
from test_onboarding import Handler


WEBM = b"\x1a\x45\xdf\xa3private-draft"
MP4 = b"\x00\x00\x00\x18ftypisom"
CONVERTED = MP4 + b"normalized"
HEADERS = {"Content-Type": "application/octet-stream", "X-Flight-Wall": "family",
           "X-Note-Kind": "voice", "X-Note-Expiry": "2h"}


@pytest.fixture
def board(phone, tmp_path, monkeypatch):
    join(phone, "lisa", device="tablet")
    monkeypatch.setattr(family_media, "_available", lambda: True)
    monkeypatch.setattr(family_media.shutil, "disk_usage", lambda _: SimpleNamespace(free=10 * 1024 ** 3))

    def convert(source, output, kind):
        source.seek(0)
        assert source.read() == WEBM
        output.write(CONVERTED)
        return 3.75

    monkeypatch.setattr(notes, "_normalize", convert)
    return tmp_path


def upload(phone, data=WEBM, **headers):
    handler = Handler(None, {"Cookie": phone.cookie, **HEADERS, **headers})
    handler.headers.replace_header("Content-Length", str(len(data)))
    handler.rfile = io.BytesIO(data)
    assert phone.router.handle(handler, "POST", "/companion/note-send")
    assert handler.close_connection and handler.reply_headers["Cache-Control"] == "no-store"
    return handler


def test_private_storage_sender_inventory_and_individual_dismissal(phone, board):
    assert upload(phone).value() == {"ok": True}
    assert upload(phone, **{"X-Note-Kind": "video", "X-Note-Expiry": "ack"}).value() == {"ok": True}
    voice, video = notes.list_notes(board)
    assert [voice["kind"], video["kind"]] == ["voice", "video"]
    assert voice["caller"] == video["caller"] == "Lisa"
    assert voice["seconds"] == video["seconds"] == 3.75
    assert video["until"] is None
    started = datetime.fromisoformat(voice["created"])
    assert started.tzinfo == timezone.utc
    assert (datetime.fromisoformat(voice["until"]) - started).total_seconds() == 7200
    private = notes.media_path(board, voice["id"])
    assert private.is_absolute() and private.read_bytes() == CONVERTED
    assert len(list(private.parent.iterdir())) == 2
    if os.name == "posix":
        assert stat.S_IMODE(private.stat().st_mode) == 0o600
        assert stat.S_IMODE(private.parent.stat().st_mode) == 0o700
    listing = phone("note-state").value()["notes"]
    assert listing == [{k: row[k] for k in ("id", "kind", "created", "until")} for row in (voice, video)]
    for path in ("note-state", "note-send", private.name, "family-notes/" + private.name):
        handler = Handler(None, {"Cookie": phone.cookie, "X-Flight-Wall": "family"})
        assert phone.router.handle(handler, "GET", "/companion/" + path)
        assert handler.status == 403 and CONVERTED not in handler.wfile.getvalue()
    # Different pairing for the same sender still owns their messages.
    join(phone, "lisa")
    assert phone("note-state").value()["notes"] == listing
    lisa = phone.cookie
    join(phone, "chris")
    assert phone("note-state").value()["notes"] == []
    assert phone("note-remove", {"id": voice["id"]}).value() == {"ok": True}
    assert private.exists()
    assert upload(phone).status == 200
    assert notes.list_notes(board)[-1]["caller"] == "Chris"
    assert phone("note-remove", {"id": voice["id"]}, Cookie=lisa).value() == {"ok": True}
    assert not private.exists()
    assert notes.acknowledge(board, video["id"]) and not notes.acknowledge(board, video["id"])
    with pytest.raises(ValueError):
        notes.media_path(board, video["id"])
    assert [note["caller"] for note in notes.list_notes(board)] == ["Chris"]


def test_timed_expiry_after_restart_only_touches_due_messages(phone, board, monkeypatch):
    # Put an expired and an indefinite message on disk with no in-memory index.
    clock = SimpleNamespace(time_ns=lambda: time.time_ns() - 7201 * 10 ** 9, monotonic=time.monotonic)
    monkeypatch.setattr(notes, "time", clock)
    assert upload(phone, **{"X-Note-Expiry": "ack"}).status == 200
    assert upload(phone).status == 200
    folder = board / "family-notes"
    assert len(list(folder.iterdir())) == 2
    (folder / ".pending-01234567").write_bytes(b"interrupted conversion")
    (folder / "unrelated.mp4").write_bytes(b"unrelated")
    row, = notes.list_notes(board)
    assert row["until"] is None
    assert {p.name for p in folder.iterdir()} == {"unrelated.mp4", notes.media_path(board, row["id"]).name}
    assert not notes.acknowledge(board, "../unrelated.mp4")
    assert phone("note-remove", {"id": "../unrelated.mp4"}).status == 400
    assert phone("note-remove", {"id": row["id"], "caller": "Chris"}).status == 400
    assert phone("note-state", {"caller": "Lisa"}).status == 400
    notes.media_path(board, row["id"]).write_bytes(b"truncated")
    assert notes.list_notes(board) == []


@pytest.mark.parametrize("headers, status", [
    ({"Cookie": ""}, 401), ({"Authorization": "Bearer dummy"}, 403),
    ({"Authorization": "", "X-Flight-Wall": "desktop"}, 403),
    ({"Origin": "https://elsewhere.example"}, 403), ({"Host": "127.0.0.1:80"}, 403),
    ({"Content-Encoding": "gzip"}, 400), ({"Transfer-Encoding": "chunked"}, 400),
    ({"Content-Type": "audio/webm"}, 400), ({"Content-Length": "1"}, 400),
    ({"X-Note-Expiry": "never"}, 400), ({"X-Note-Kind": "photo"}, 400),
    ({"X-Note-Expiry": None}, 400), ({"X-Note-Kind": None}, 400),
])
def test_rejected_before_read(phone, board, headers, status):
    result = upload(phone, **headers)
    assert result.status == status and result.rfile.tell() == 0
    assert not (board / "family-notes").exists()


def test_oversized_or_duplicate_headers_fail_before_body(phone, board):
    for header in (None, "X-Note-Kind", "X-Note-Expiry", "Cookie", "Origin", "Host", "Content-Type", "X-Flight-Wall"):
        h = Handler(None, {"Cookie": phone.cookie, **HEADERS})
        h.headers.replace_header("Content-Length", str(2 if header else notes.MAX_UPLOAD + 1))
        if header:
            h.headers[header] = h.headers[header]
        h.rfile = io.BytesIO(b"xx")
        assert phone.router.handle(h, "POST", "/companion/note-send")
        assert h.status in (400, 403) and h.rfile.tell() == 0
    assert not (board / "family-notes").exists()


@pytest.mark.parametrize("change", ["guest_mode", "demo", "revoke", "replace"])
def test_lost_permission_during_encode_never_publishes(phone, board, monkeypatch, change):
    convert = notes._normalize

    def interrupted(*args):
        if change == "revoke":
            phone.router.companion.admin({"action": "revoke", "person": "lisa", "device": "tablet"})
        elif change == "replace":
            join(phone, "lisa", device="tablet")
        else:
            phone.runtime.config.update({change: True})
        return convert(*args)

    monkeypatch.setattr(notes, "_normalize", interrupted)
    assert upload(phone).status == 403
    assert not list((board / "family-notes").iterdir())
    if change != "replace":
        assert phone("note-state").status in (401, 403)
        assert phone("note-remove", {"id": "a" * 32}).status in (401, 403)
        assert upload(phone).status in (401, 403)


def test_quota_busy_and_space_do_not_read_or_evict(phone, board, monkeypatch):
    monkeypatch.setattr(notes, "MAX_PER_CALLER", 1)
    with notes._UPLOAD:
        assert upload(phone).status == 409
    assert upload(phone).status == 200
    row, = notes.list_notes(board)
    response = upload(phone)
    assert response.status == 409 and response.rfile.tell() == 0
    join(phone, "chris")
    assert upload(phone).status == 200
    assert notes.acknowledge(board, row["id"])
    join(phone, "lisa")
    monkeypatch.setattr(family_media.shutil, "disk_usage", lambda _: SimpleNamespace(free=notes.MAX_UPLOAD))
    response = upload(phone)
    assert response.status == 503 and response.rfile.tell() == 0
    assert [r["caller"] for r in notes.list_notes(board)] == ["Chris"]


def test_failed_transcodes_leave_no_upload_or_partial_recording(phone, board, monkeypatch):
    for failure in (subprocess.TimeoutExpired("redacted", 12), ValueError(), OSError()):
        monkeypatch.setattr(notes, "_normalize", Mock(side_effect=failure))
        assert upload(phone).status in (400, 503)
        assert not list((board / "family-notes").iterdir())
    assert upload(phone, b"").status == 400


def test_unpublished_media_is_never_visible_or_reaped_while_encoding(phone, board, monkeypatch):
    convert = notes._normalize

    def during_upload(source, output, kind):
        seconds = convert(source, output, kind)
        assert notes.list_notes(board) == []
        assert upload(phone).status == 409
        return seconds

    monkeypatch.setattr(notes, "_normalize", during_upload)
    assert upload(phone).status == 200
    record, = notes.list_notes(board)
    assert notes.media_path(board, record["id"]).read_bytes() == CONVERTED


@pytest.mark.parametrize("source, kind", [(MP4, "voice"), (WEBM, "voice"), (WEBM, "video"), (MP4, "video")])
def test_normalize_limits_inputs_drops_metadata_and_preserves_audio(tmp_path, monkeypatch, source, kind):
    tracks = [{"codec_type": "audio", "channels": 2, "codec_name": "opus" if source == WEBM else "aac"}]
    final = [{"codec_type": "audio", "channels": 1, "codec_name": "aac", "duration": "8"}]
    if kind == "video":
        tracks.append({"codec_type": "video", "width": 1920, "height": 1080,
                       "codec_name": "vp8" if source == WEBM else "h264"})
        final.append({"codec_type": "video", "width": 1280, "height": 720, "codec_name": "h264"})
    monkeypatch.setenv("FFREPORT", "forbidden")
    monkeypatch.setenv("SYNTHETIC_SECRET", "forbidden")
    seen = []

    def fake(args, **options):
        seen.append(args)
        fd = options["pass_fds"][0]
        assert os.lseek(fd, 0, os.SEEK_CUR) == 0
        os.lseek(fd, 0, os.SEEK_END)  # Simulate the subprocess consuming the descriptor.
        assert not options.get("shell") and options["check"] and options["timeout"] <= 150
        assert not {"FFREPORT", "SYNTHETIC_SECRET"}.intersection(options["env"])
        assert args[args.index("-protocol_whitelist") + 1] == "fd"
        assert args[args.index("-i") + 1] == "fd:"
        assert args[args.index("-f") + 1] == ("matroska" if source == WEBM and len(seen) < 3 else "mov")
        if "mov" in args:
            assert args[args.index("-enable_drefs") + 1] == "0"
        if len(seen) == 2:
            assert options["pass_fds"] == (raw.fileno(), out.fileno())
            assert float(args[args.index("-t") + 1]) <= notes.MAX_SECONDS
            assert int(args[args.index("-fs") + 1]) <= notes.MAX_OUTPUT
            assert args[args.index("-map_metadata") + 1] == "-1"
            assert "0:a:0" in args and "aac" in args and ("libx264" in args) == (kind == "video")
            out.write(CONVERTED)
            out.flush()
            return
        data = {"streams": tracks if len(seen) == 1 else final,
                "format": {} if len(seen) == 1 else {"duration": "8"}}
        return SimpleNamespace(stdout=json.dumps(data).encode())

    monkeypatch.setattr(notes.subprocess, "run", fake)
    with (tmp_path / "in").open("wb+") as raw, (tmp_path / "out").open("wb+") as out:
        raw.write(source + bytes(16384))
        assert notes._normalize(raw, out, kind) == 8
    assert len(seen) == 3


@pytest.mark.parametrize("tracks, seconds", [
    ([{"codec_type": "video", "codec_name": "h264", "width": 720, "height": 1280}], "10"),
    ([{"codec_type": "audio", "codec_name": "aac", "channels": 1}], "120.9"),
    ([{"codec_type": "audio", "codec_name": "aac", "channels": 1}], "nan"),
    ([{"codec_type": "audio", "codec_name": "pcm", "channels": 1}], "10"),
    ([{"codec_type": "audio", "codec_name": "opus", "channels": 2},
      {"codec_type": "video", "codec_name": "vp8", "width": 19200, "height": 1080}], "10"),
])
def test_invalid_input_never_reaches_encoder(tmp_path, monkeypatch, tracks, seconds):
    payload = {"streams": tracks, "format": {"duration": seconds}}
    run = Mock(return_value=SimpleNamespace(stdout=json.dumps(payload).encode()))
    monkeypatch.setattr(notes, "_run", run)
    with (tmp_path / "in").open("wb+") as src:
        src.write(b"#EXTM3U\nhttp://example.invalid")
        with pytest.raises(ValueError):
            notes._probe(src, "voice")
        run.assert_not_called()
        src.seek(0)
        src.write(WEBM)
        with pytest.raises(ValueError):
            notes._probe(src, "video" if len(tracks) == 2 else "voice")
