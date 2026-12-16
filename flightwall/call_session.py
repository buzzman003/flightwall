"""Authenticated TV intercom, scoped to one visible Quick Share stream."""
import base64
import http.client
import json
import threading
import time

from .call_exchange import MAX_PCM
from .call_media import CallMedia


class CallSession:
    def __init__(self, connection, key, talkback):
        self.connection = connection
        self.key = key
        self.talkback = talkback
        self.state = "waiting" if talkback else "off"
        self.media = CallMedia()
        self.stopped = threading.Event()
        self.seen = time.monotonic()
        self.worker = threading.Thread(target=self._run, daemon=True, name="tv-call")
        self.worker.start()

    def _active(self):
        return not self.stopped.is_set() and time.monotonic() - self.seen < 1.5

    def answer(self, accept):
        if type(accept) is bool and self.state == "waiting" and self._active():
            self.state = "starting" if accept else "declined"

    def close(self):
        self.stopped.set()
        self.media.close()

    def _exchange(self, client, headers, audio, picture, state):
        client.request("POST", "/api/v1/quick-share/call", audio + picture, {
            **headers, "X-PCM-Length": str(len(audio)), "X-Return-State": state,
            "X-Playback-OK": "1" if self.media.playback_ok else "0",
        })
        with client.getresponse() as response:
            if response.status == 409:
                response.read(1024)
                raise ValueError
            if response.status != 200 or not 0 < response.length <= 22000:
                raise ValueError
            message = json.loads(response.read())
        if not isinstance(message, dict) or message.get("talkback") is not self.talkback:
            raise ValueError
        incoming = base64.b64decode(message["audio"], validate=True)
        if len(incoming) > MAX_PCM or len(incoming) % 2:
            raise ValueError
        return incoming

    def _run(self):
        client = None
        enabled = False
        try:
            client = http.client.HTTPConnection("127.0.0.1", self.connection.port, timeout=.8)
            token = (self.connection.data_dir / "control-token.txt").read_text().strip()
            headers = {"Authorization": "Bearer " + token, "X-Share-ID": self.key,
                       "Content-Type": "application/octet-stream"}
            while self._active():
                started = time.monotonic()
                audio = picture = b""
                if enabled:
                    audio, picture, self.state = self.media.read_return()
                state = self.state
                if not self._active():
                    break
                incoming = self._exchange(client, headers, audio, picture, state)
                if not self._active():
                    break
                if incoming:
                    self.media.play(incoming)
                # A fresh, local answer AND a successful round trip for this
                # exact call are both needed. Never take consent from a reply.
                if not enabled and self.talkback and state == "starting":
                    self.media.enable_return()
                    enabled = True
                self.stopped.wait(max(0, .05 - (time.monotonic() - started)))
        except (OSError, KeyError, ValueError, TypeError, http.client.HTTPException):
            pass
        finally:
            self.close()
            if client:
                client.close()
