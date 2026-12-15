"""Native TV side of Quick Share. All I/O and image decode stay off the GUI loop."""
from datetime import datetime
import http.client
import io
import re
import threading
import time

from PIL import Image

from .quick_share import MAX_JPEG


class ShareViewer:
    def __init__(self, connection):
        self.connection = connection
        self._key = self._dismissed = self._picture = None
        self._alive = 0
        self._lock = threading.Condition()

    @property
    def active(self):
        return self._key is not None

    def _clear(self):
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
        with self._lock:
            if key == self._dismissed:
                return None
            if key != self._key:
                self._key, self._picture, self._alive = key, None, now
                threading.Thread(target=self._get, args=(key,), name="share-screen", daemon=True).start()
            if now - self._alive > 2:
                self.dismiss()
                return None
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
