"""Native TV side of Quick Share. All I/O and image decode stay off the GUI loop."""
from datetime import datetime
import http.client
import io
import re
import threading
import time

from PIL import Image

from .call_session import CallSession
from .quick_share import MAX_JPEG


class ShareViewer:
    def __init__(self, connection):
        self.connection = connection
        self._key = self._dismissed = self._picture = None
        self._session = self._identity = None
        self._picture_at = 0.
        self._alive = 0
        self._lock = threading.Condition()

    @property
    def active(self):
        return self._key is not None

    @property
    def return_state(self):
        session = self._session
        return session.state if session else "off"

    @property
    def playback_ok(self):
        session = self._session
        return not session or session.media.playback_ok

    def answer(self, accept):
        with self._lock:
            if (self._session and self._session.key == self._key
                    and self._picture is not None and time.monotonic() - self._picture_at < 1):
                self._session.answer(accept)

    def _clear(self):
        if self._session:
            self._session.close()
        self._session = self._identity = None
        self._picture_at = 0.
        self._key = self._picture = None
        self._lock.notify_all()

    def wait_for_frame(self, previous_pil_image, timeout_seconds):
        """Sleep only until the next immutable image, dismissal or UI deadline."""
        with self._lock:
            self._lock.wait_for(lambda: not self.active or self._picture is not previous_pil_image,
                                timeout=max(0., min(timeout_seconds, .05)))

    def _stop(self, key):
        try:
            self.connection.request("quick-share/stop", {"id": key})
        except Exception:
            pass

    def dismiss(self, incoming=None):
        with self._lock:
            key = incoming or self._key
            self._clear()
            if key and key != self._dismissed:
                self._dismissed = key
                threading.Thread(target=self._stop, args=(key,), daemon=True, name="share-stop").start()

    def close(self):
        with self._lock:
            key = self._key
            self._clear()
        if key:
            self._stop(key)

    def frame(self, status, config, now, wall_now, *, allowed):
        info = status.get("quick_share")
        if not isinstance(info, dict) or info.get("kind") not in ("photo", "video", "live"):
            self.dismiss()
            return None
        key = info.get("id")
        if not isinstance(key, str) or not re.fullmatch("[0-9a-f]{32}", key):
            self.dismiss()
            return None
        if not allowed or config.get("guest_mode") is not False or config.get("demo") is not False:
            # Do not queue a persistent screenshot for the next person to wake the TV.
            self.dismiss(key)
            return None
        try:
            if info["until"] is not None and datetime.fromisoformat(info["until"]) <= wall_now:
                self.dismiss()
                return None
        except (TypeError, ValueError, KeyError, OverflowError):
            self.dismiss()
            return None
        identity = None
        if info.get("call") is True:
            if (info["kind"] != "live" or info.get("caller") not in ("Chris", "Lisa")
                    or type(info.get("talkback")) is not bool):
                self.dismiss(key)
                return None
            identity = (info["caller"], info["talkback"])
        with self._lock:
            if key == self._dismissed:
                return None
            if key != self._key:
                self._clear()
                self._identity = identity
                self._key, self._picture, self._alive = key, None, now
                threading.Thread(target=self._get, args=(key,), name="share-screen", daemon=True).start()
            if now - self._alive > 2 or self._identity != identity:
                self.dismiss()
                return None
            if identity and self._picture is not None:
                tick = time.monotonic()
                if tick - self._picture_at >= 2 or (self._session and not self._session._active()):
                    self.dismiss()
                    return None
                if not self._session:
                    self._session = CallSession(self.connection, key, info["talkback"])
                self._session.seen = tick
            return self._picture

    def _get(self, key):
        # Fixed loopback host. No proxy, redirects, filesystem paths or URLs
        # supplied by the sender. A single most-recent image bounds memory use.
        client = None
        try:
            client = http.client.HTTPConnection("127.0.0.1", self.connection.port, timeout=1.6)
            token = (self.connection.data_dir / "control-token.txt").read_text().strip()
            sequence = 0
            while self._key == key:
                client.request("GET", f"/api/v1/quick-share/{key}/{sequence}",
                               headers={"Authorization": "Bearer " + token})
                with client.getresponse() as response:
                    image = None
                    if response.status == 204:
                        response.read()
                    elif response.status == 410:
                        # The sender stopped or replaced this stream.
                        response.read(1024)
                        return
                    elif (response.status == 200 and response.getheader("Content-Type") == "image/jpeg"
                          and 0 < response.length <= MAX_JPEG):
                        sequence = int(response.getheader("X-Frame"))
                        source = Image.open(io.BytesIO(response.read()), formats=["JPEG"])
                        if max(source.size) > 3840:
                            source.close()
                            return
                        # load() detaches the image's pixels from the stream.
                        # Avoid a second full-size RGB copy on every frame.
                        source.load()
                        image = source if source.mode == "RGB" else source.convert("RGB")
                        image.info.clear()
                    else:
                        return
                with self._lock:
                    if self._key != key:
                        return
                    self._alive = time.monotonic()
                    if image is not None:
                        self._picture_at = self._alive
                        self._picture = image
                        self._lock.notify_all()
        except (OSError, ValueError, TypeError, http.client.HTTPException, Image.DecompressionBombError):
            pass
        finally:
            if client:
                client.close()
            with self._lock:
                if self._key == key:
                    self.dismiss()
