"""Local TV playback only. Replay never changes the live card clock or settings."""
from __future__ import annotations

import math
from textwrap import wrap

from .radio_review import Review, markers
from .card_preferences import card_enabled
from .flight_history import FlightHistory, RETENTION


SPEEDS = (1, 2, 4, 8, 16, 32, 64, 128)


def _allowed(config):
    return (config.get("demo") is False and config.get("guest_mode") is False
            and card_enabled("flight_scene", config) and card_enabled("details", config)
            and card_enabled("buzz_board", config))


def _start_speed(flight):
    return 8 if flight.duration > 600 else 1


class PastFlights:
    """The two most recent operating tracks and a monotonic playhead."""

    def __init__(self, data_dir):
        self._data_dir = data_dir
        self.review = Review(data_dir)
        self._history = None
        self.seek_serial = 0
        self.radio_status = "ATC OFF / SETUP NEEDED"
        self.clear()

    def clear(self):
        self.review.close()
        self.stop()
        self.radio_summary = ""
        self.available_calls = {}
        self.flights = ()
        self.selected = 0
        self._refresh_at = 0
        self._failed = False

    def stop(self):
        if getattr(self, "show_calls", False):
            self.review.close()
        self.show_calls = False
        self._playing = None
        self._anchor = 0
        self._end_rendered = False
        self.elapsed = 0.
        self.paused = False
        self.speed = 1

    @property
    def active(self):
        return self._playing is not None

    def refresh(self, config, now, tick):
        if not _allowed(config):
            self.clear()
            return
        cutoff = now - RETENTION
        if self.active or (tick < self._refresh_at and all(cutoff <= f.start and f.end <= now for f in self.flights)):
            return
        self._refresh_at = tick + 5
        selected = self.flights[self.selected].key if self.flights else None
        try:
            if self._history is None and self._data_dir is not None:
                self._history = FlightHistory(self._data_dir)
            recordings = self._history.flights(now) if self._history is not None else []
            self.flights = tuple(f for f in recordings if cutoff <= f.start and f.end <= now
                                 and math.isfinite(f.duration) and f.duration > 0)[:2]
            self.selected = next((i for i, f in enumerate(self.flights) if f.key == selected), 0)
            self.available_calls = {f.key: len(markers(self._data_dir, f, now)) for f in self.flights}
            self._failed = False
        except (AttributeError, KeyError, OSError, OverflowError, TypeError, ValueError):
            self.flights, self.selected, self._failed = (), 0, True

    def hold(self, tick):
        """During a radio clip, leave the playhead where the clip started."""
        self._anchor = tick

    def _advance(self, tick):
        if not self.paused:
            self.elapsed += max(0., tick - self._anchor) * self.speed
        self.hold(tick)

    def handle(self, event, config, now, tick):
        """Consume replay controls. Leave settings navigation and app exit to the TV."""
        import pygame

        if event.type == pygame.KEYDOWN:
            key = event.key
            if getattr(event, "repeat", False) and key in (
                    pygame.K_SPACE, pygame.K_RETURN, pygame.K_ESCAPE, pygame.K_s, pygame.K_r, pygame.K_v,
                    pygame.K_m, pygame.K_KP_ENTER):
                return True
        elif event.type == pygame.JOYBUTTONDOWN:
            if event.button in (6, 8):
                return False
            key = {0: pygame.K_RETURN, 1: pygame.K_ESCAPE, 2: pygame.K_ESCAPE, 3: pygame.K_r}.get(event.button)
        elif event.type == pygame.JOYHATMOTION:
            x, y = event.value
            key = {(0, 1): pygame.K_UP, (0, -1): pygame.K_DOWN,
                   (1, 0): pygame.K_RIGHT, (-1, 0): pygame.K_LEFT}.get((x, y))
        elif event.type == pygame.JOYAXISMOTION:
            return self.active
        else:
            return False
        play = key in (pygame.K_RETURN, pygame.K_SPACE, pygame.K_KP_ENTER)
        vertical = key in (pygame.K_UP, pygame.K_DOWN)
        if not self.active:
            if self.review.opened:
                if not _allowed(config):
                    self.clear()
                elif key in (pygame.K_ESCAPE, pygame.K_s, pygame.K_r):
                    self.review.close()
                elif vertical:
                    self.review.select(1 if key == pygame.K_DOWN else -1)
                elif key == pygame.K_m and self.review.lookups:
                    self.review.lookup()
                elif key == pygame.K_v and self.review.rows and not self.review.busy:
                    # The visible, private GL frame below must recheck the lease
                    # before the first network request, even on a rapid double tap.
                    self.show_calls = True
                    self._playing = self.review.flight
                    self.started_call = False
                    self.seek_serial += 1
                    self.hold(tick)
                elif play:
                    self.review.toggle()
                else:
                    return False
                return True
            if not (play or vertical or key == pygame.K_r):
                return False
            self.refresh(config, now, tick)
            if self.flights:
                if key == pygame.K_r:
                    self.review.open(self.flights[self.selected], now)
                elif play:
                    self._playing = self.flights[self.selected]
                    self.speed = _start_speed(self._playing)
                    self.seek_serial += 1
                    self.hold(tick)
                else:
                    self.selected = (self.selected + (1 if key == pygame.K_DOWN else -1)) % len(self.flights)
            return True
        if not _allowed(config):
            self.clear()
            return True
        if self.show_calls:
            if key in (pygame.K_ESCAPE, pygame.K_s, pygame.K_v, pygame.K_r) or play:
                self.review.cancel.set()
                self.review.status = "STOPPED"
                self._end_calls()
            return True
        self._advance(tick)
        if key in (pygame.K_ESCAPE, pygame.K_s):
            self.stop()
        elif play:
            self.paused = not self.paused
        elif vertical:
            index = SPEEDS.index(self.speed) + (1 if key == pygame.K_UP else -1)
            self.speed = SPEEDS[max(0, min(index, len(SPEEDS)-1))]
        elif key in (pygame.K_LEFT, pygame.K_RIGHT, pygame.K_HOME):
            target = 0 if key == pygame.K_HOME else self.elapsed + (60 if key == pygame.K_RIGHT else -60)
            self.elapsed = max(0., min(target, self._playing.duration))
            self._end_rendered = False
            self.seek_serial += 1
        return True

    def _end_calls(self):
        # Leave the selector on the last call so a failed request is retryable.
        self.show_calls = False
        self.stop()

    def _call_scene(self, flight, now, tick):
        from datetime import datetime, timezone

        player = self.review
        player.check(flight, now)
        if not player.rows:
            self.stop()
            return None
        if self.started_call and not player.busy:
            # Only an unbroken run of successful outputs may advance. In
            # particular a 429 or changed recording stops the whole sequence.
            if not player.completed or player.index + 1 >= len(player.rows):
                self._end_calls()
                return None
            player.select(1)
            player.check(flight, now)
            if not player.rows:
                self.stop()
                return None
            self.started_call = False
            self.seek_serial += 1
        item = player.rows[player.index]
        delta = item.ts - flight.start.timestamp()
        self.elapsed = max(0., min(delta, flight.duration))
        view = flight.scene_at(self.elapsed)
        if not view or not view.get("history_replay") or view.get("history_key") != flight.key:
            self.stop()
            return None
        if not self.started_call:
            player.toggle()
            self.started_call = True
        label = f"Call {player.index+1} of {len(player.rows)}"
        if self.elapsed != delta:
            label += "  /  Nearest recorded frame"
        at = datetime.fromtimestamp(item.ts, timezone.utc).isoformat()
        caption = player.caption
        # The GL label cache keys on the radio ID. Invalidate on a status
        # change or loss of a caption without putting words in that key.
        radio = dict(id=(self.seek_serial, player.index, player.status, bool(caption)),
                     source="Broadcastify", channel=item.channel(),
                     at=at, playing=player.status == "PLAYING ON TV", replay=True,
                     text=caption or f"{label}   /   {player.status}   /   ESC to stop")
        self.hold(tick)
        return dict(view, chapter=f"{label}   /   ESC to stop",
                    history_label=flight.label, history_elapsed=self.elapsed,
                    history_duration=flight.duration, history_paused=False, history_speed=1, radio=radio)

    def scene(self, config, now, tick):
        if not _allowed(config):
            self.clear()
            return None
        flight = self._playing
        if flight is None:
            return None
        # Sample the last instant even at 128x. The TV may hold this final
        # scene while playing a clip queued in the last stretch of the leg.
        if flight.end > now or flight.start < now - RETENTION:
            self.clear()
            return None
        if self.show_calls:
            try:
                return self._call_scene(flight, now, tick)
            except (AttributeError, KeyError, OSError, OverflowError, TypeError, ValueError, RuntimeError):
                self.stop()
                return None
        if self._end_rendered and not self.paused and tick > self._anchor:
            self.stop()
            return None
        self._advance(tick)
        self.elapsed = min(self.elapsed, flight.duration)
        self._end_rendered = self.elapsed == flight.duration
        try:
            scene = flight.scene_at(self.elapsed)
            if isinstance(scene, dict) and scene.get("history_replay") is True:
                return dict(scene, history_label=flight.label, history_elapsed=self.elapsed,
                            history_duration=flight.duration, history_paused=self.paused,
                            history_speed=self.speed)
        except (AttributeError, KeyError, OSError, OverflowError, TypeError, ValueError):
            pass
        self.stop()
        self._failed = True
        return None


def draw_past_flights(draw, config, past):
    from .render import _text, _width, AMBER, CYAN, LINE, MUTED, WHITE

    allowed = _allowed(config)
    flights = past.flights if allowed and past else ()
    if flights and past.review.opened:
        review = past.review
        _text(draw, (48, 49), "RADIO ONLY  /  " + flights[past.selected].label, CYAN, max_width=364)
        _text(draw, (462, 49), "ATC", AMBER, align="right")
        if not review.rows:
            _text(draw, (256, 99), review.empty, WHITE, 2, align="center")
            detail = ("This flight needs private listening and review access." if review.empty == "REVIEW NOT ENABLED"
                      else "No verified call was bookmarked for this flight.")
            _text(draw, (256, 123), detail, MUTED, align="center")
        caption = review.caption
        first = review.index if caption else review.index // 5 * 5
        for j, item in enumerate(review.rows[first:first + (1 if caption else 5)]):
            y = 64 + j*20
            chosen = review.index == first + j
            if chosen:
                draw.rectangle((48, y, 462, y+16), fill=(20, 34, 37), outline=AMBER)
            _text(draw, (57, y+5), f"{first+j+1:02}   {item.label()}", AMBER if chosen else WHITE)
            if chosen:
                _text(draw, (453, y+5), "STOP" if review.busy else "PLAY", CYAN, align="right")
        if caption:
            _text(draw, (48, 90), "Broadcastify Calls   /   AI caption may be wrong", CYAN)
            for i, line in enumerate(wrap(caption, width=67, max_lines=5, placeholder="...")):
                _text(draw, (48, 104 + i*12), line, WHITE, max_width=412)
        _text(draw, (48, 172), review.status or "Broadcastify Calls / Archive may take 11 minutes", CYAN)
        draw.line((48, 185, 462, 185), fill=LINE)
        _text(draw, (48, 192), "UP/DOWN SELECT   ENTER/A PLAY OR STOP   ESC/B BACK", WHITE)
        if review.rows:
            _text(draw, (48, 207), "V  PLAY FROM HERE IN 3D", AMBER)
        if review.lookups:
            hint = review.lookups[0][0]
            from datetime import datetime, timezone
            heard = datetime.fromtimestamp(hint.heard, timezone.utc)
            label = "ATC CAPTION" if hint.duration_ms else "AIRFRAMES.IO"
            _text(draw, (48, 221), f"M  CHECK {label} {heard:%H:%M:%S} UTC / METERED AUDIO + AI", AMBER)
        elif review.rows:
            _text(draw, (48, 221), "Both modes use metered archive audio and AI captions.", MUTED)
        return
    _text(draw, (48, 49), "LAST TWO OPERATING FLIGHTS", MUTED, tracking=1)
    _text(draw, (462, 49), "LOCAL REPLAY", AMBER, align="right")
    if not flights:
        if not allowed:
            message = "REPLAY HIDDEN"
            detail = "Family board only. Enable Operating flights, Buzz and Buzz in 3D."
        elif past and past._failed:
            message, detail = "CANNOT READ REPLAY", "Try opening Past Flights again in a moment."
        else:
            message, detail = "NO RECORDINGS YET", "Flights appear here once a track is saved."
        _text(draw, (256, 95), message, WHITE, 2, align="center")
        _text(draw, (256, 119), detail, MUTED, align="center")
    for i, flight in enumerate(flights):
        y = 64 + 46*i
        selected = i == past.selected
        color = AMBER if selected else WHITE
        draw.rectangle((48, y, 462, y+40), outline=color if selected else LINE,
                       fill=(20, 34, 37) if selected else (6, 14, 20))
        _text(draw, (57, y+8), ">" if selected else str(i+1), color, 2)
        label = flight.label.replace("→", ">")
        scale = 2 if _width(label, 2) <= 374 else 1
        _text(draw, (79, y+7), label, color, scale, max_width=374)
        minutes, seconds = divmod(int(flight.duration), 60)
        _text(draw, (79, y+27), f"{minutes//60}:{minutes%60:02}:{seconds:02}  /  STARTS AT {_start_speed(flight)}X", MUTED)
        if selected:
            _text(draw, (453, y+27), "ENTER/A PLAY  R/Y RADIO", CYAN, align="right")
    if allowed and past:
        _text(draw, (48, 159), past.radio_status, CYAN, max_width=412)
        count = past.available_calls.get(flights[past.selected].key, 0) if flights else 0
        summary = (f"BROADCASTIFY   {count} VERIFIED CALL{'S' if count != 1 else ''}   /   R FOR RADIO ONLY"
                   if count else past.radio_summary if flights else "")
        _text(draw, (48, 172), summary or "Replay waits for radio clips to finish.", CYAN if count else MUTED)
    draw.line((48, 185, 462, 185), fill=LINE)
    _text(draw, (48, 192), "UP/DOWN SELECT   TAB/RB NEXT GROUP   ESC/B CLOSE", WHITE)
    _text(draw, (48, 207), "IN REPLAY   SPACE/A PAUSE   UP/DOWN SPEED   ESC/B BACK", MUTED)
    _text(draw, (48, 219), "LEFT/RIGHT SEEK 1 MIN   HOME RESTART   R/Y RADIO ONLY", MUTED)
