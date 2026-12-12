import os
from pathlib import Path
import threading

from PIL import Image
import pytest

from flightwall import highlight_player


def test_ffmpeg_can_read_only_the_opened_descriptor_and_produces_bounded_muted_frames():
    args = highlight_player._decoder_args(17)
    assert Path(args[0]).as_posix() == "/usr/bin/ffmpeg"
    assert args[args.index("-protocol_whitelist") + 1] == "fd,pipe"
    assert args[args.index("-fd") + 1] == "17"
    assert args[args.index("-i") + 1] == "fd:"
    assert args[args.index("-enable_drefs") + 1] == "0"
    assert args[args.index("-vf") + 1].startswith("fps=24,scale=1280:720:")
    assert args[args.index("-t") + 1] == "120"
    assert "-an" in args and args[-1] == "pipe:1"


def test_reel_excerpt_seeks_the_same_descriptor_with_a_short_bound():
    args = highlight_player._decoder_args(17, 43123)
    assert args[args.index("-fd") + 1] == "17"
    assert args.index("-ss") < args.index("-i")
    assert args[args.index("-ss") + 1] == "43.123"
    assert args[args.index("-i") + 1] == "fd:"
    assert args[args.index("-t") + 1] == "8"
    assert "-an" in args and args[-1] == "pipe:1"
    for value in (-1, True, 112001, "5000"):
        with pytest.raises(ValueError):
            highlight_player._decoder_args(17, value)


@pytest.mark.parametrize("original", (None, "/host/lib"))
def test_frozen_player_passes_system_library_path_to_ffmpeg(monkeypatch, original):
    monkeypatch.setattr(highlight_player.sys, "frozen", True, raising=False)
    monkeypatch.setenv("LD_LIBRARY_PATH", "/app/_internal")
    if original is None:
        monkeypatch.delenv("LD_LIBRARY_PATH_ORIG", raising=False)
    else:
        monkeypatch.setenv("LD_LIBRARY_PATH_ORIG", original)
    received = []

    def start(_args, *, env, **_kwargs):
        received.append(env)
        raise OSError("Synthetic decoder failure")

    monkeypatch.setattr(highlight_player.subprocess, "Popen", start)
    with open(os.devnull, "rb") as source:
        highlight_player._play(highlight_player._Job(), os.dup(source.fileno()))
    assert len(received) == 1 and received[0].get("LD_LIBRARY_PATH") == original
    assert "LD_LIBRARY_PATH_ORIG" not in received[0]
    assert os.environ["LD_LIBRARY_PATH"] == "/app/_internal"


def test_player_hides_frames_immediately_and_signals_its_worker(monkeypatch):
    painting = threading.Event()
    stopped = threading.Event()
    picture = Image.new("RGB", highlight_player.FRAME_SIZE, "blue")

    def decode(job, fd):
        assert fd == 17
        job.picture, job.status = picture, "playing"
        painting.set()
        if job.stop.wait(2):
            stopped.set()

    monkeypatch.setattr(highlight_player, "_play", decode)
    monkeypatch.setattr(highlight_player, "_decoder_available", lambda: True)
    monkeypatch.setattr(highlight_player, "_open_clip", lambda path: 17)
    player = highlight_player.HighlightPlayer()
    assert player.start(Path("fixture.mp4"))
    assert painting.wait(2)
    assert player.active and player.frame() is picture
    player.close()
    assert player.status == "idle" and player.frame() is None
    assert stopped.wait(2)


def test_unavailable_decoder_and_invalid_clip_report_safe_states(monkeypatch):
    player = highlight_player.HighlightPlayer()
    monkeypatch.setattr(highlight_player, "_decoder_available", lambda: False)
    assert not player.start(Path("fixture.mp4"))
    assert player.status == "unavailable" and not player.active

    def reject(path):
        raise ValueError("Synthetic invalid clip")

    monkeypatch.setattr(highlight_player, "_decoder_available", lambda: True)
    monkeypatch.setattr(highlight_player, "_open_clip", reject)
    assert not player.start(Path("fixture.mp4"))
    assert player.status == "failed" and player.frame() is None


@pytest.mark.skipif(not hasattr(os, "O_NOFOLLOW"), reason="Linux file-descriptor containment")
@pytest.mark.parametrize("exchange_name", ("EXCHANGE", "MAIN_EXCHANGE"))
def test_only_one_private_regular_clip_in_the_exchange_can_be_opened(monkeypatch, tmp_path, exchange_name):
    exchange = tmp_path.resolve() / "exchange"
    exchange.mkdir(mode=0o700)
    monkeypatch.setattr(highlight_player, exchange_name, exchange)
    clip = exchange / ("clip-" + "a" * 32 + ".mp4")
    clip.write_bytes(b"synthetic fixture")
    clip.chmod(0o600)
    fd = highlight_player._open_clip(clip)
    with os.fdopen(fd, "rb") as stream:
        assert stream.read() == b"synthetic fixture"
    clip.chmod(0o644)
    with pytest.raises(ValueError):
        highlight_player._open_clip(clip)
    with pytest.raises(ValueError):
        highlight_player._open_clip(clip.relative_to(exchange))
    clip.chmod(0o600)
    alias = exchange / ("clip-" + "b" * 32 + ".mp4")
    alias.symlink_to(clip)
    with pytest.raises(OSError):
        highlight_player._open_clip(alias)
    hardlink = exchange / ("clip-" + "c" * 32 + ".mp4")
    os.link(clip, hardlink)
    with pytest.raises(ValueError):
        highlight_player._open_clip(clip)
