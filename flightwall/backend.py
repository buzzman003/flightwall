"""One background owner for calendar refresh, feeds and remote settings."""
from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import threading
import time
from zoneinfo import ZoneInfo

from . import __version__
from .calendar_client import CalendarClient, CalendarError
from .config import ConfigStore
from .feeds import FlightFeeds, PRICING_CHECKED, PRICING_MAX_AGE_DAYS, parse_time
from .remote import RemoteServer
from .render import demo_snapshot
from .updater import UpdateManager
from .personal import PersonalStore, PersonalError, personal_card_visible
from .dinner_options import DinnerOptions
from .brief_focus import BriefFocus, HomeActionFocus
from .camera_count import CameraGroupCount
from .civic_alerts import CivicAlerts
from .flight_brief_view import brief_rows
from .commute import CommuteStore, attach_commute_plan
from .recipe_mail import RecipeMail, ShoppingMail
from .recipe_shopping import RecipeShopping
from .family_groceries import FamilyGroceries, pantry_snapshot
from .household_calendar import HouseholdCalendars
from .presence import PresenceStore
from .messages import MessageFeeds
from .content import SourceContent
from .household_policy import household_context, filter_personal_items, card_visible, dessert_dates, dessert_text
from .chris_agenda import ChrisAgenda, calendar_enabled as chris_calendar_enabled, permitted as chris_agenda_permitted
from .visit_activity import permitted as visit_activity_permitted
from .home_briefing import HomeBriefing, TV_PERMISSIONS, enabled as briefing_enabled, permitted as home_briefing_permitted, voice_summary
from .home_actions import action_rows, enabled as home_actions_enabled, focus_candidates
from .home_booking_actions import DirectBookingActions
from .home_action_mail import HomeActionMail
from .host_checkin import host_checkin_active
from .briefing_fallback import public_briefing_expiry
from .host_operations_focus import OperationsFocus
from .guest_message_brief import GuestMessageSummaries
from .timers import TimerStore, TimerError
from .shopping import ShoppingAlerts, ShoppingListStore
from .outlook import calendar_fresh, family_travel_labels, local_visits, planned_buzz_days, trip_preview
from .flight_watches import FlightWatchStore, tracking_available
from .personal_travel import PersonalTravel, visible_travel
from .personal_tracking import personal_tracking_enabled
from .delta_travel import DeltaTravel
from .airline_mail import AirlineMail
from .weather import WeatherFeed
from .trip_weather import TripWeatherFeed, airport_today_eligible, preview_airports, select_airports, trip_weather_eligible
from .flight_environment import FlightEnvironmentFeed, _radar_context as radar_context
from .flight_context import build_flight_context
from .flight_alerts import SOURCE as FLIGHT_SOURCE, fresh_status, stamp as flight_stamp


def choose_flight(snapshot, config, now=None):
    now = now or datetime.now(timezone.utc)
    candidates = []
    for flight in snapshot.get("flights", []):
        try:
            if not config.get("show_deadheads", True) and flight.get("deadhead"):
                continue
            start, end = parse_time(flight["start"]), parse_time(flight["end"])
            if end > now and end > start:
                candidates.append((start, flight))
        except (ValueError, KeyError, TypeError):
            continue
    return min(candidates, key=lambda item: item[0])[1] if candidates else None


def is_on_duty(flight, config, now=None):
    if not flight:
        return False
    now = now or datetime.now(timezone.utc)
    try:
        takeover = parse_time(flight.get("report") or flight["start"])
        return (takeover - now).total_seconds() <= config.get("takeover_hours", 18) * 3600 and now < parse_time(flight["end"])
    except (ValueError, KeyError, TypeError):
        return False


class Runtime:
    def __init__(self, data_dir, install_dir):
        self.data_dir = Path(data_dir)
        self.install_dir = Path(install_dir)
        self.config = ConfigStore(data_dir)
        self.lock = threading.RLock()
        self.stop_event = threading.Event()
        self.refresh_event = threading.Event()
        self._snapshot = None
        self._snapshot_selection = None
        self._snapshot_cache_stamp = None
        self._demo_snapshot = demo_snapshot(datetime.now(timezone.utc))
        self.feeds = FlightFeeds(data_dir, nearby_view_active=self.nearby_view_is_active)
        from .flight_radio import FlightRecorder
        self.recorder = FlightRecorder(data_dir)
        from .flight_reports import FlightReports
        self.flight_reports = FlightReports(data_dir)
        self.weather = WeatherFeed(data_dir, self.config.get)
        self.trip_weather = TripWeatherFeed(data_dir, self.config.get)
        self.environment = FlightEnvironmentFeed(data_dir, self.config.get)
        self.personal = PersonalStore(data_dir, self.config.get)
        self.presence = PresenceStore(data_dir, self.config.get)
        self.dinner_options = DinnerOptions(data_dir, self.config.get, self.personal,
                                            presence_getter=self.presence.snapshot)
        self.brief_focus = BriefFocus(self.data_dir, self.config.get, self.personal._locked, self.dinner_options._key,
                                      presence_getter=self.presence.snapshot)
        self.home_action_focus = HomeActionFocus(self.data_dir, self.config.get, self.personal._locked,
                                                self.dinner_options._key, presence_getter=self.presence.snapshot)
        self.camera_group_count = CameraGroupCount(self.data_dir, self.config.get, self.personal._locked)
        self._photo_focus = None
        self.commute = CommuteStore(self.data_dir)
        self.recipe_mail = RecipeMail(data_dir, self.personal._locked, enabled=self._recipe_mail_enabled)
        self.shopping_mail = ShoppingMail(data_dir, self.personal._locked, enabled=self._shopping_mail_enabled)
        self.recipe_shopping = RecipeShopping(data_dir, self._shopping_mail_enabled,
                                              self.shopping_mail.schedule_recipe_list)
        self.timers = TimerStore(data_dir, self.config.get)
        self.flight_watches = FlightWatchStore(data_dir, self.config.get)
        self.personal_travel = PersonalTravel(data_dir, self.config.get)
        self.delta_travel = DeltaTravel(data_dir, self.config.get)
        self.delta_travel_lisa = DeltaTravel(data_dir, self.config.get, person="lisa")
        self.airline_mail = AirlineMail(data_dir, self.config.get)
        self.breeze_mail = AirlineMail(data_dir, self.config.get, person="chris")
        self.shopping_list = ShoppingListStore(data_dir)
        self.groceries = FamilyGroceries(data_dir, self._shopping_mail_enabled, self.shopping_list,
                                        self._check_grocery)
        self.shopping_alerts = ShoppingAlerts(data_dir, self.config.get, list_source=self.shopping_list)
        self.household = HouseholdCalendars(data_dir, self.config.get)
        self.chris_agenda = ChrisAgenda(data_dir, self.config.get, lambda: self.household.client_for("chris"))
        self.guest_message_summaries = GuestMessageSummaries(
            data_dir, self.config.get, self.personal._locked, self.dinner_options._key, home_check=self._host_home)
        self.home_briefing = HomeBriefing(data_dir, self.config.get, message_summary=self.guest_message_summaries)
        self.direct_booking_actions = DirectBookingActions(data_dir)
        self.home_action_mail = HomeActionMail(data_dir)
        self.civic_alerts = CivicAlerts(data_dir)
        self.operations_focus = OperationsFocus(data_dir, self.config.get, self.personal._locked,
                                               self.dinner_options._key, home_check=self._host_home)
        self.messages = MessageFeeds(data_dir, self.config.get)
        self.content = SourceContent(data_dir, self.config.get)
        self.updater_status = {"status": "disabled"}
        self.last_error = None
        self.remote = None
        self.worker = None
        self._sync_lock = threading.Lock()
        self._update_lock = threading.Lock()
        self._mail_lock = threading.Lock()
        self._content_lock = threading.Lock()
        self._mail_worker = None
        self._agenda_worker = None
        self._home_briefing_worker = None
        self._content_worker = None
        self._weather_worker = None
        self._trip_weather_worker = None
        self._environment_worker = None
        self._dinner_worker = None
        self._recipe_worker = None
        self._brief_worker = None
        self._camera_count_worker = None
        # One transient confirmed arrival, never a location/presence history.
        self._recent_vps_arrival = None
        self._nearby_activity = ("other", None)
        self._mail_refresh = threading.Event()
        self._content_refresh = threading.Event()

    @staticmethod
    def _calendar_selection(config):
        mycrew_id = config.get("mycrew_calendar_id")
        return (bool(config.get("demo")),
                str(config.get("calendar_id") or config.get("calendar_name") or "FC View"),
                mycrew_id, config.get("mycrew_clock"), config.get("airline") if mycrew_id else None)

    def note_display_activity(self, view):
        """A short, in-memory admin GUI lease; never a remote setting or history."""
        if type(view) is not str or view not in {"nearby", "nearby-paused", "other"}:
            raise ValueError("Unsupported display activity")
        with self.lock:
            self._nearby_activity = (view, time.monotonic() if view != "other" else None)

    def nearby_view_activity(self):
        with self.lock:
            view, observed = self._nearby_activity
        return view if observed is not None and 0 <= time.monotonic() - observed < 6 else "other"

    def note_agenda_display(self, ids, shown_at):
        now = datetime.now(timezone.utc)
        shown = flight_stamp(shown_at)
        if not timedelta(0) <= now - shown < timedelta(seconds=10):
            return
        config = self.config.get()
        if self.snapshot().get("demo") is not False:
            return
        context = household_context({"presence": self.presence.snapshot(now),
                                     "kids": self.household.status(now=now)["kids"]}, config, now)
        if chris_agenda_permitted(config, context):
            self.chris_agenda.mark_displayed(ids, shown)

    def nearby_view_is_active(self):
        return self.nearby_view_activity() != "other"

    def _calendar_cache_stamp(self):
        try:
            metadata = (self.data_dir / "calendar-cache.json").stat()
            return metadata.st_mtime_ns, metadata.st_ino, metadata.st_size
        except OSError:
            return None

    def snapshot(self):
        config = self.config.get()
        with self.lock:
            if config["demo"]:
                return copy.deepcopy(self._demo_snapshot)
            household = self.household.flight_snapshot()
            if self.household.path.exists() and household.get("last_sync") is not None:
                selection = self._calendar_selection(config)
                if selection != self._snapshot_selection:
                    self.refresh_event.set()
                    self._snapshot_selection = selection
                return copy.deepcopy(household)
            selection = self._calendar_selection(config)
            stamp = self._calendar_cache_stamp()
            changed = selection != self._snapshot_selection
            if self._snapshot is None or changed or stamp != self._snapshot_cache_stamp:
                self._snapshot = CalendarClient(self.data_dir, config).snapshot()
                self._snapshot_selection = selection
                self._snapshot_cache_stamp = stamp
                if changed:
                    self.refresh_event.set()
            return copy.deepcopy(self._snapshot)

    def display_status(self, now=None):
        now = now or datetime.now(timezone.utc)
        config = self.config.get()
        snapshot = attach_commute_plan(self.snapshot(), self.data_dir, config, now)
        flight = choose_flight(snapshot, config, now)
        operating = self.feeds.select_operating_flight(snapshot, config, now)
        operating_status = self.feeds.operating_status_for_config(config, operating, now)
        recent_arrival = self._vps_arrival(snapshot, config, operating, operating_status, now)
        if ((operating_status.get("status") == "fresh"
             or config.get("flight_focus_only") is True and operating_status.get("status") == "stale")
                and operating_status.get("phase") in {"departed_gate", "airborne", "landed"}):
            flight = operating
        personal_error = None
        try:
            personal_all = self.personal.list_items(now) if config["personal_enabled"] else []
            personal_items = [item for item in personal_all if personal_card_visible(item, config, now)]
        except PersonalError as exc:
            personal_all, personal_items, personal_error = [], [], str(exc)
        with self.lock:
            live = self.feeds.live
            operating_live = live
            if (not isinstance(operating, dict) or not isinstance(operating_live, dict)
                    or operating_live.get("flight_id") != operating.get("id")
                    or not operating_status.get("provider_flight_id")
                    or operating_live.get("provider_flight_id") != operating_status.get("provider_flight_id")):
                operating_live = None
            if (not flight or not live or live.get("flight_id") != flight.get("id")
                    or operating_status.get("phase") == "landed"):
                live = None
            tv_config = self.config.public() | {name: config.get(name) is True for name in TV_PERMISSIONS}
            for name in ("camera_group_count_enabled", "camera_activity_enabled"):
                tv_config[name] = config.get(name) is True
            tv_config["home_actions_enabled"] = config.get("home_actions_enabled") is True
            tv_config["home_action_focus_enabled"] = config.get("home_action_focus_enabled") is True
            status = {"version": __version__, "snapshot": snapshot, "config": tv_config,
                    "selected_flight": flight, "on_duty": is_on_duty(flight, config, now),
                    "live": copy.deepcopy(live), "nearby": self.feeds.nearby_for_config(config, now),
                    "nearby_outer": self.feeds.nearby_outer_for_config(config, now),
                    "nearby_status": self.feeds.nearby_status_for_config(config, now),
                    "updater": copy.deepcopy(self.updater_status), "last_live_error": self.feeds.error,
                    "last_error": self.last_error,
                    "personal_items": personal_items, "personal_error": personal_error}
        if (self._photo_focus and config.get("guest_mode") is False and snapshot.get("demo") is False
                and config.get("demo") is False):
            status["photo_focus"] = self._photo_focus
        status["operating_status"] = operating_status
        status["operating_flight"] = operating
        status["operating_live"] = copy.deepcopy(operating_live)
        try:
            if briefing := self.flight_reports.display(status, config, now):
                status["operating_brief"] = briefing
        except (OSError, ValueError, KeyError, TypeError, OverflowError):
            pass
        tv_config["taxi_tracking_enabled"] = config.get("taxi_tracking_enabled") is True
        tv_config["datalink_enabled"] = config.get("datalink_enabled") is True
        if (tv_config["taxi_tracking_enabled"] and snapshot.get("demo") is False
                and calendar_fresh(snapshot.get("last_sync"), now, config.get("kids_stale_minutes", 30),
                                   failed=bool(snapshot.get("error")))):
            taxi = self.feeds.taxi_for_display(config, operating, operating_status, now)
            if taxi:
                status["operating_taxi"] = taxi
            if tv_config["datalink_enabled"]:
                link = self.feeds.datalink_for_display(config, operating, operating_status, now)
                if link:
                    status["operating_datalink"] = link
        status["recent_vps_arrival"] = recent_arrival
        household = self.household.status(now=now)
        status.update(presence=self.presence.snapshot(now), kids=household.get("kids", {}))
        outlook = dict(household.get("custody_outlook", {})) if config["family_calendar_id"] else {}
        if config.get("guest_mode") or config.get("demo") or snapshot.get("demo") is not False:
            outlook.pop("custody_trip_days", None)
        if outlook and not config.get("guest_mode"):
            plan = planned_buzz_days(snapshot, config, now)
            if plan:
                outlook.update(buzz_plan=plan, roster_last_sync=snapshot.get("last_sync"))
            travel = family_travel_labels(config, now)
            if travel and not snapshot.get("demo"):
                outlook["travel_labels"] = travel
        status["custody_outlook"] = outlook
        status["local_visits"] = local_visits(snapshot, now) if config["local_visits_enabled"] else []
        status["trip_preview"] = trip_preview(snapshot, config, now)
        try:
            status["weather"] = self.weather.status(now)
        except Exception:
            status["weather"] = {"status": "unavailable", "source": "National Weather Service",
                                 "error": "Weather status is unavailable."}
        try:
            airport_weather = copy.deepcopy(self.trip_weather.status(now))
            if not isinstance(airport_weather, dict) or not isinstance(airport_weather.get("airports"), list):
                raise ValueError("Invalid airport weather status")
            status["trip_weather"] = airport_weather
        except Exception:
            status["trip_weather"] = {"status": "unavailable", "source": "AviationWeather.gov",
                                      "airports": [], "error": "Airport weather status is unavailable."}
        try:
            environment = copy.deepcopy(self.environment.status(now))
            if (not isinstance(environment, dict) or not isinstance(environment.get("radar"), dict)
                    or not isinstance(environment.get("airport_alerts"), dict)
                    or not isinstance(environment["airport_alerts"].get("events"), list)):
                raise ValueError("Invalid flight environment status")
            status["national_radar"] = environment["radar"]
            status["airport_alerts"] = environment["airport_alerts"]
        except Exception:
            status["national_radar"] = {"status": "unavailable", "source": "NOAA",
                                        "image_available": False, "error": "National radar status is unavailable."}
            status["airport_alerts"] = {"status": "unavailable", "source": "FAA",
                                        "events": [], "error": "Airport advisory status is unavailable."}
        # Context is reselected without network I/O. A calendar switch need not
        # wait for the independent workers to discard a previous airport batch.
        try:
            airports = {row["iata"] for row in select_airports(snapshot, now, timezone=config.get("timezone", "UTC"))}
        except (KeyError, TypeError, ValueError, OSError, OverflowError):
            airports = set()
        weather_airports = set(airports)
        if trip_weather_eligible(status, config, now):
            weather_airports.update(row["iata"] for row in preview_airports(snapshot, config, now))
        trip_weather = status["trip_weather"]
        trip_weather["airports"] = [row for row in trip_weather.get("airports", [])
                                    if isinstance(row, dict) and row.get("iata") in weather_airports]
        if not airport_today_eligible(status, config):
            trip_weather.pop("today_airport", None)
        status["airport_alerts"]["events"] = [row for row in status["airport_alerts"].get("events", [])
                                              if isinstance(row, dict) and row.get("airport") in airports]
        if not weather_airports and not trip_weather.get("today_airport"):
            if trip_weather.get("status") not in {"demo", "off"}:
                trip_weather["status"] = "idle"
        if not airports:
            if status["airport_alerts"].get("status") not in {"demo", "off"}:
                status["airport_alerts"]["status"] = "outside_window"
        status["flight_context"] = build_flight_context(status, config, now)
        # Global radar has a broader day/day-before context, including shown
        # deadheads and legs without a supported METAR station. Do not couple
        # it to the narrower operating-airport weather/advisory selection.
        try:
            radar_eligible = radar_context(snapshot, config, now)
        except (KeyError, TypeError, ValueError, OSError, OverflowError):
            radar_eligible = False
        if not radar_eligible:
            if status["national_radar"].get("status") not in {"demo", "off"}:
                status["national_radar"]["status"] = "outside_window"
            status["national_radar"].update(image_available=False, image_sha256=None)
        try:
            results = copy.deepcopy(self.feeds.watch_results)
            available = tracking_available(self.data_dir, config)
            status["flight_watches"] = [{**watch, **results.get(watch["id"],
                 {"status": "pending" if available else "unconfigured"})}
                 for watch in self.flight_watches.list_watches(now)]
        except (ValueError, OSError):
            status["flight_watches"] = []
        try:
            status["timers"] = self.timers.list_timers(now) if config["timers_enabled"] else []
        except TimerError:
            status["timers"] = []
        try:
            status["shopping_list"] = self.get_shopping_list()
        except (ValueError, OSError):
            status["shopping_list"] = {"items": [], "enabled": False, "visible": False}
        context = household_context(status, config, now)
        status["household_context"] = context
        if snapshot.get("demo") is False:
            civic_alerts = self.civic_alerts.snapshot(now)
            if civic_alerts:
                status["civic_alerts"] = civic_alerts
        if snapshot.get("demo") is False and chris_agenda_permitted(config, context):
            try:
                status["chris_agenda"] = self.chris_agenda.snapshot(now)
            except (OSError, ValueError):
                pass
        if snapshot.get("demo") is False and visit_activity_permitted(config, context):
            activity = self.chris_agenda.visit_activity(now)
            if activity is not None:
                status["visit_activity"] = activity
        allow_host, checkin, public_expiry = self._briefing_access(config, snapshot, status["presence"], now, operating_status)
        if allow_host or public_expiry is not None:
            briefing = self.home_briefing.snapshot(now, config, allow_host=allow_host)
            if briefing:
                status["home_briefing"] = briefing
                if checkin is not None:
                    status["host_checkin_until"] = checkin.isoformat()
                if public_expiry is not None:
                    status["public_briefing_fallback_until"] = public_expiry.isoformat()
                if allow_host:
                    focus = self.operations_focus.selection(briefing, now)
                    if focus is not None:
                        status["guest_ops_focus"] = focus
        if snapshot.get("demo") is False and home_actions_enabled(config) and context["chris_home"]:
            status["home_actions"] = action_rows(
                self.direct_booking_actions.snapshot(now) if config.get("guest_ops_enabled") is True else None,
                status.get("home_briefing", {}).get("guest_messages"), self.home_action_mail.snapshot(config, now),
                self.chris_agenda.home_appointments(now),
            )
            codes = focus_candidates(status | {"backend_available": True}, config, now)
            focus = self.home_action_focus.selection(codes, now.date().isoformat())
            if focus:
                status["home_action_focus"] = {"candidates": codes, "focus": focus}
        status["personal_travel"] = []
        status["personal_tracking"] = []
        if (snapshot.get("demo") is False and config.get("guest_mode") is False
                and config.get("personal_travel_cards_visible") is True):
            try:
                travel_records = self.personal_travel.list_records()
                status["personal_travel"] = visible_travel(travel_records, config, now)
            except ValueError:
                travel_records = []
            if personal_tracking_enabled(config):
                try:
                    status["personal_tracking"] = self.feeds.personal_tracking.snapshot(config, travel_records, now,
                                                                                      operating=operating)
                except (ValueError, OSError, TypeError):
                    pass
        status["personal_items"] = filter_personal_items(personal_items, status, config, now)
        for item in status["personal_items"]:
            if item.get("kind") == "dinner":
                picture = self.dinner_options.picture_for(item, now)
                if picture:
                    item["image_data"] = picture
        try:
            from .personal import dinner_meal_date
            from zoneinfo import ZoneInfo
            today = now.astimezone(ZoneInfo(config["timezone"])).date()
            status["dinner_today_selected"] = any(not item.get("cancelled") and item.get("kind") == "dinner"
                and dinner_meal_date(item, config) == today for item in personal_all)
            if personal_error:
                status["dinner_today_selected"] = True
            status["dinner_options"] = self.dinner_options.status(now)
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            status["dinner_today_selected"] = True
            status["dinner_options"] = {"status": "unavailable", "options": []}
        # Project only displayable titles, independently of the main meal or
        # current generation. Maintenance strips the whole options payload.
        if not personal_error and (days := dessert_dates(status, config, now)):
            try:
                selected = self.dinner_options.selected_desserts(now)
                titles = {}
                for day in days:
                    row = selected.get(day) if isinstance(selected, dict) else None
                    title = dessert_text(row.get("title")) if isinstance(row, dict) else None
                    if title:
                        titles[day] = title
                if titles:
                    status["dinner_options"] = dict(status["dinner_options"], selected_desserts=titles)
            except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
                pass  # Losing an optional dessert must not hide a saved meal.
        status["messages"] = {"chris": [], "lisa": []}
        for person in ("chris", "lisa"):
            eligible = context["chris_home"] if person == "chris" else context["private_lisa"]
            if eligible and config["messages_enabled"]:
                candidates = self.messages.status(person).get("items", [])
                status["messages"][person] = [item for item in candidates if card_visible("message", item, context, config, now)]
        source_content = self.content.status()
        status["inspiration"] = [item for item in source_content["inspiration"] if card_visible("inspiration", item, context, config, now)]
        status["health"] = [item for item in source_content["health"] if card_visible("health", item, context, config, now)]
        for item in status["inspiration"]:
            if item.get("image_id"):
                data = self.content.image_data(item)
                if data:
                    item["image_data"] = data
        status["layovers"] = self.content.layovers(snapshot, now) if context["chris_away"] else []
        setup_url = (config["public_url"] or f"http://127.0.0.1:{config['control_port']}") + "/setup"
        status["setup_required"] = not (self.data_dir / "setup-complete.json").exists()
        setup_body = ("Open the setup page on your phone or laptop to connect calendars and household cards."
                      if config["public_url"] else "Use the setup guide to open this address through a localhost SSH tunnel.")
        status["setup"] = {"url": setup_url, "title": "Make this wall yours", "body": setup_body}
        if self.brief_focus.enabled():
            rows = brief_rows(status.get("flight_context"), config)
            status["brief_focus"] = self.brief_focus.selection((row[0] for row in rows if not row[3]), now.date().isoformat())
        return status

    def _vps_arrival(self, snapshot, config, operating, provider, now):
        """Retain one actual VPS arrival for at most one hour, without presence.

        The calendar identity is internal only. Switching accounts/calendars or
        disabling tracking invalidates this exception immediately. A schedule,
        estimated arrival, diversion or stale first observation cannot create it.
        """
        identity = self._calendar_selection(config), config.get("airline")
        flights = snapshot.get("flights", []) if isinstance(snapshot, dict) else []
        if not isinstance(flights, list):
            flights = []
        enabled = (isinstance(snapshot, dict) and snapshot.get("demo") is False
                   and config.get("flightaware_enabled") is True)
        with self.lock:
            retained = self._recent_vps_arrival
            if (not enabled or not retained or retained[0] != identity
                    or not any(isinstance(row, dict) and row.get("id") == retained[1]["flight_id"]
                               and row.get("destination") == "VPS" and not row.get("deadhead") for row in flights)):
                retained = None
            current = fresh_status(provider, now)
            if (enabled and isinstance(operating, dict) and not operating.get("deadhead")
                    and operating.get("destination") == "VPS" and current.get("status") == "fresh"
                    and current.get("source") == FLIGHT_SOURCE and current.get("phase") in {"landed", "at_gate"}
                    and current.get("flight_id") == operating.get("id")
                    and current.get("provider_flight_id")
                    and current.get("origin") == operating.get("origin") and current.get("destination") == "VPS"
                    and current.get("cancelled") is not True and current.get("diverted") is not True
                    and any(isinstance(row, dict) and row == operating for row in flights)):
                times = current.get("times") if isinstance(current.get("times"), dict) else {}
                basis = "actual_on" if times.get("actual_on") else "actual_in"
                try:
                    arrived = flight_stamp(times.get(basis))
                    if timedelta(0) <= now - arrived < timedelta(hours=1):
                        record = {"flight_id": operating["id"], "destination": "VPS", "arrived_at": arrived.isoformat(),
                                  "basis": basis, "source": FLIGHT_SOURCE}
                        retained = identity, record
                except (TypeError, ValueError, OverflowError):
                    pass
            if retained:
                try:
                    if not timedelta(0) <= now - flight_stamp(retained[1]["arrived_at"]) < timedelta(hours=1):
                        retained = None
                except (TypeError, KeyError, ValueError, OverflowError):
                    retained = None
            self._recent_vps_arrival = retained
            return copy.deepcopy(retained[1]) if retained else None

    def status(self, now=None):
        """Maintenance/MCP never receives Lisa's private cards or mailbox data."""
        status = self.display_status(now)
        status.pop("operating_taxi", None)
        status.pop("operating_datalink", None)
        status.pop("operating_brief", None)
        status["config"].pop("taxi_tracking_enabled", None)
        status["config"].pop("datalink_enabled", None)
        status.pop("photo_focus", None)
        if status.get("operating_status", {}).get("phase") == "landed":
            status["operating_live"] = None  # Rollout positions belong only to the family display.
        for name in ("camera_activity_enabled", "camera_group_count_enabled"):
            status["config"].pop(name, None)
        status.pop("chris_agenda", None)
        status.pop("visit_activity", None)
        status.pop("home_briefing", None)
        status.pop("home_actions", None)
        status.pop("civic_alerts", None)
        status.pop("home_action_focus", None)
        status["config"].pop("home_actions_enabled", None)
        status["config"].pop("home_action_focus_enabled", None)
        status.pop("host_checkin_until", None)
        status.pop("public_briefing_fallback_until", None)
        status.pop("guest_ops_focus", None)
        for name in TV_PERMISSIONS:
            status["config"].pop(name, None)
        status.pop("personal_travel", None)
        status.pop("personal_tracking", None)
        status["messages"]["lisa"] = []
        status["health"] = []
        for item in status["personal_items"]:
            item.pop("image_data", None)
        status["custody_outlook"] = {key: value for key, value in status.get("custody_outlook", {}).items()
                                     if key not in {"activities", "activity_last_sync", "buzz_plan", "roster_last_sync",
                                                    "travel_labels", "custody_trip_days"}}
        # Absolute aircraft positions plus home-relative offsets would reveal
        # the private home pin. Maintenance needs only the relative local view;
        # the separate admin TV route retains validated provider coordinates.
        for group in ("nearby", "nearby_outer"):
            status[group] = [{key: value for key, value in row.items()
                              if key not in {"latitude", "longitude", "lat", "lon"}}
                             if "east_miles" in row or "north_miles" in row else row
                             for row in status[group]]
        shopping = status.get("shopping_list", {})
        status["shopping_list"] = {"enabled": shopping.get("enabled", False),
                                   "visible": shopping.get("visible", False),
                                   "item_count": len(shopping.get("items", []))}
        status["inspiration"] = [{k: v for k, v in item.items() if k != "image_data"}
                                 for item in status["inspiration"] if item.get("owner", item.get("profile")) == "public"]
        ideas = status.get("dinner_options", {})
        status["dinner_options"] = {"status": ideas.get("status"), "date": ideas.get("date"),
                                   "option_count": len(ideas.get("options", []))}
        status.pop("flight_context", None)
        status.pop("brief_focus", None)
        for name in ("gate_origin", "gate_destination", "changes", "aircraft_type"):
            status["operating_status"].pop(name, None)
        return status

    def setup_get(self):
        household = self.household.status()
        content = self.content.status()
        return {"version": __version__, "profiles": household["connected_profiles"],
                "delta_travel": self.delta_travel.status(),
                "delta_travel_lisa": self.delta_travel_lisa.status(),
                "airline_mail": self.airline_mail.status(),
                "breeze_mail": self.breeze_mail.status(),
                "nearby_route_diagnostics": {
                    **self.feeds.nearby_route_diagnostics(), "viewer_active": self.nearby_view_is_active(),
                    "pricing_valid_through": (PRICING_CHECKED + timedelta(days=PRICING_MAX_AGE_DAYS)).isoformat(),
                },
                "kids": household["kids"], "presence": self.presence.snapshot(),
                "presence_attempts": self.presence.latest_attempts(),
                "messages": {person: {key: value for key, value in self.messages.status(person).items() if key != "items"}
                             for person in ("chris", "lisa")},
                "research": {"last_sync": content.get("research_last_sync"), "error": content.get("research_error")},
                "setup_complete": (self.data_dir / "setup-complete.json").exists(),
                "remote": {"https_configured": bool(self.config.get()["public_url"]), "service_running": self.remote is not None}}

    def setup_save(self, patch):
        result = self.config.update(patch)
        self.refresh_event.set()
        self._mail_refresh.set()
        self._content_refresh.set()
        return {"saved": True}

    def update_presence(self, person, payload):
        result = self.presence.update(person, payload)
        if result.get("updated") and person == "lisa":
            # Only fresh authenticated reports accepted by PresenceStore reach
            # the opt-in alert engine. Coordinates are never written here.
            try:
                self.shopping_alerts.consume_location(person, payload)
            except (ValueError, OSError):
                pass
        return result

    def set_photo_focus(self, mode, until):
        with self.lock:
            self._photo_focus = {"mode": mode, "until": until} if mode != "normal" else None

    def get_timers(self):
        return {"timers": self.timers.list_timers()}

    def create_flight_watch(self, payload):
        return self.flight_watches.create(payload)

    def start_timer(self, payload):
        if not self.config.get()["timers_enabled"]:
            raise TimerError("TV timers are disabled")
        return self.timers.start(payload)

    def cancel_timer(self, payload):
        return self.timers.cancel(payload.get("id"), number=payload.get("number"), label=payload.get("label"),
                                  request_id=payload.get("request_id"))

    def get_shopping_list(self):
        config = self.config.get()
        return {**self.shopping_list.snapshot(), "enabled": config["shopping_ticker_enabled"],
                "visible": config["shopping_ticker_visible"]}

    def _shopping_edit(self, operation, payload):
        result = getattr(self.shopping_list, operation)(payload)
        if result.get("changed"):
            self._sample_local_pantry()
        return {"changed": result.get("changed", False), **self.get_shopping_list()}

    def _check_grocery(self, payload):
        """Only a confirmed check-off can record a purchase. Remove and Clear stay separate."""
        import hashlib
        result = self.shopping_list.remove({"id": payload["id"]})
        if result.get("changed"):
            item = result["item"]
            key = hashlib.sha256(("local-check/" + item["id"]).encode()).hexdigest()[:32]
            self._sample_local_pantry(purchases=[{"id": key, "name": item["name"]}])
        return result

    def _sample_local_pantry(self, *, purchases=()):
        from .family_pantry import Pantry
        try:
            config = self.config.get()
            if (config.get("demo") is False and config.get("guest_mode") is False
                    and config.get("dinner_options_enabled") is True):
                items = self.shopping_list.snapshot()["items"]
                Pantry(self.data_dir).observe((row["name"] for row in items),
                                              datetime.now(ZoneInfo(config["timezone"])).date(),
                                              local=True, purchases=purchases)
        except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
            pass  # Never retry an already committed shopping edit for an estimate.

    def clear_shopping_list(self, payload):
        return self._shopping_edit("clear", {"confirmation": payload.get("confirmed"),
                                              **({"request_id": payload["request_id"]} if "request_id" in payload else {})})

    def show_shopping_list(self, payload):
        visible = payload.get("visible", True)
        if type(visible) is not bool:
            raise ValueError("Choose whether the shopping list is visible")
        self.config.update({"shopping_ticker_visible": visible})
        return {"changed": True, **self.get_shopping_list()}

    def receive_notification(self, person, payload):
        return self.messages.receive_notification(person, payload)

    def update_settings(self, patch):
        result = self.config.update(patch, remote=True)
        return {"updated": True, "config": result}

    def refresh_calendar(self):
        self.refresh_event.set()
        self._mail_refresh.set()
        self._content_refresh.set()
        return {"queued": True, "message": "Calendar refresh queued."}

    def create_personal_item(self, payload):
        from .card_preferences import card_enabled
        result = self.personal.create(payload)
        config = self.config.get()
        result["display_enabled"] = (config["personal_enabled"]
                                     and card_enabled("personal", config, result.get("item")))
        return result

    def cancel_personal_item(self, payload):
        if not isinstance(payload, dict) or set(payload) - {"id", "request_id"}:
            raise ValueError("Provide the personal card ID to cancel")
        return self.personal.cancel(payload.get("id"))

    def get_voice_context(self):
        return {**self.personal.voice_context(), **self.dinner_options.voice_context()}

    def get_voice_briefing(self, now=None):
        now = now or datetime.now(timezone.utc)
        config = self.config.get()
        context = household_context({"presence": self.presence.snapshot(now)}, config, now)
        if not home_briefing_permitted(config, context) or self.snapshot().get("demo") is not False:
            return {}
        return voice_summary(self.home_briefing.snapshot(now, config), now.astimezone(ZoneInfo(config["timezone"])).date())

    def select_dinner_option(self, payload, *, companion=False):
        from functools import partial
        from .card_preferences import card_enabled

        recipe_status = None

        def queue(option, day, generation, *, create=True):
            nonlocal recipe_status
            recipe_status = "unavailable" if create else "unconfirmed"
            try:
                if self._recipe_mail_enabled():
                    extras = {}
                    if create and self._shopping_mail_enabled():
                        try:
                            selected = self.recipe_shopping.selected_items(option, day, generation)
                            if selected:
                                extras["groceries"] = selected
                        except (OSError, ValueError, KeyError, TypeError, RecursionError):
                            pass  # Keep the actual recipe deliverable if a checklist needs repair.
                    status = self.recipe_mail.queue(option, day, generation, create=create, **extras)
                    if status in ("queued", "accepted", "unconfirmed", "expired"):
                        recipe_status = status
            except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError, PersonalError):
                pass  # A mail setup or queue error must never undo the saved meal.

        result = self.dinner_options.select(payload, on_selected=queue, on_replay=partial(queue, create=False),
                                            companion=companion)
        if recipe_status is not None:
            result["recipe_status"] = recipe_status
        config = self.config.get()
        result["display_enabled"] = (config["personal_enabled"]
                                     and card_enabled("personal", config, result.get("item")))
        return result

    def sync(self):
        if not self._sync_lock.acquire(blocking=False):
            return
        try:
            config = self.config.get()
            profiles_ready = any((self.data_dir / "accounts" / person / "google-token.json").exists() for person in ("chris", "lisa"))
            if profiles_ready or config["family_calendar_id"] or config["secondary_calendar_id"] or config["mycrew_calendar_id"]:
                result = self.household.sync()
                if not config["demo"]:
                    with self.lock:
                        self._snapshot = result["flight_snapshot"]
                        self.last_error = None
                return
            if config["demo"]:
                return
            snapshot = CalendarClient(self.data_dir, config).sync()
            with self.lock:
                if self._calendar_selection(config) != self._calendar_selection(self.config.get()):
                    # A separate authorize/select-calendar command may finish
                    # while the previous calendar's network request is running.
                    self.refresh_event.set()
                    return
                self._snapshot = snapshot
                self._snapshot_selection = self._calendar_selection(config)
                self._snapshot_cache_stamp = self._calendar_cache_stamp()
                self.last_error = None
        except CalendarError as exc:
            with self.lock:
                config = self.config.get()
                cached = CalendarClient(self.data_dir, config).snapshot()
                cached["error"] = str(exc)
                self._snapshot = cached
                self._snapshot_selection = self._calendar_selection(config)
                self._snapshot_cache_stamp = self._calendar_cache_stamp()
        except Exception:
            with self.lock:
                self.last_error = "Calendar refresh failed. Run diagnose locally; cached flights remain available."
        finally:
            self._sync_lock.release()

    def check_updates(self):
        config = self.config.get()
        if not config["updates_enabled"]:
            return {"status": "disabled", "message": "Configure a signed release channel locally first."}
        if not self._update_lock.acquire(blocking=False):
            return {"status": "busy"}
        try:
            status = UpdateManager(self.install_dir, self.data_dir, config).stage()
            with self.lock:
                self.updater_status = status
            return status
        except Exception:
            with self.lock:
                self.updater_status = {"status": "error", "message": "Signed update check failed. See local updater status; the current release is unchanged."}
            return self.updater_status
        finally:
            self._update_lock.release()

    def _host_home(self, now):
        config = self.config.get()
        context = household_context({"presence": self.presence.snapshot(now)}, config, now)
        return self.snapshot().get("demo") is False and home_briefing_permitted(config, context)

    def _briefing_access(self, config, snapshot, presence, now, operating_status=None):
        if snapshot.get("demo") is not False or not briefing_enabled(config):
            return False, None, None
        chris = presence.get("chris", {})
        if chris.get("stale") is False:
            if chris.get("state") == "home":
                return True, None, None
            if chris.get("state") == "away":
                return False, None, None
        checkin = host_checkin_active(self.data_dir, config, presence, now)
        if checkin is not None:
            return True, checkin, None
        if config.get("home_briefing_public_fallback_enabled") is not True or config.get("home_briefing_enabled") is not True:
            return False, None, None
        try:
            bookings = self.personal_travel.list_records()
        except (OSError, ValueError):
            return False, None, None
        expiry = public_briefing_expiry(config, snapshot, bookings, chris, now, operating_status=operating_status)
        return False, None, expiry

    def _refresh_home_briefing(self, now, operating_status):
        config = self.config.get()
        allow_host, _, public_expiry = self._briefing_access(config, self.snapshot(), self.presence.snapshot(now), now, operating_status)
        if not allow_host and public_expiry is None:
            return
        if allow_host and home_actions_enabled(config) and config.get("guest_ops_enabled") is True and self._host_home(now):
            self.direct_booking_actions.refresh(now)
        self.home_briefing.refresh(now, allow_host=allow_host)
        current = datetime.now(timezone.utc)
        config = self.config.get()
        if allow_host and config.get("guest_ops_summary_enabled") is True:
            if self._host_home(current):
                self.operations_focus.poll(self.home_briefing.snapshot(current, config), current)

    def _run(self):
        last_sync, last_update, last_mail, last_content = -1000, time.monotonic(), -1000, -1_000_000
        last_briefing = -1000
        while not self.stop_event.is_set():
            config = self.config.get()
            tick = time.monotonic()
            if tick - last_sync >= 300 or self.refresh_event.is_set():
                self.refresh_event.clear()
                if chris_calendar_enabled(config) and (self._agenda_worker is None or not self._agenda_worker.is_alive()):
                    self._agenda_worker = threading.Thread(target=self.chris_agenda.refresh,
                                                           args=(datetime.now(timezone.utc),),
                                                           name="flightwall-chris-agenda", daemon=True)
                    self._agenda_worker.start()
                self.sync()
                last_sync = time.monotonic()
            now = datetime.now(timezone.utc)
            snapshot = self.snapshot()
            roster_selected = choose_flight(snapshot, config, now)
            selected = self.feeds.select_operating_flight(snapshot, config, now)
            provider = self.feeds.operating_status_for_config(config, selected, now)
            recent = self._vps_arrival(snapshot, config, selected, provider, now)
            context = household_context({"presence": self.presence.snapshot(now), "snapshot": snapshot,
                                         "recent_vps_arrival": recent, "operating_status": provider}, config, now)
            if (snapshot.get("demo") is False and briefing_enabled(config)
                    and tick - last_briefing >= 30
                    and (self._home_briefing_worker is None or not self._home_briefing_worker.is_alive())):
                self._home_briefing_worker = threading.Thread(target=self._refresh_home_briefing, args=(now, provider),
                                                               name="flightwall-home-briefing", daemon=True)
                self._home_briefing_worker.start()
                last_briefing = tick
            try:
                watches = self.flight_watches.list_watches()
            except (ValueError, OSError):
                watches = []
            personal_flights = []
            if personal_tracking_enabled(config):
                try:
                    personal_flights = self.personal_travel.list_records()
                except (ValueError, OSError):
                    pass
            try:
                nearby_activity = self.nearby_view_activity()
                self.feeds.poll(config, selected, on_duty=context["flight_priority"] or
                                (not context["recent_vps_arrival"] and
                                 (is_on_duty(roster_selected, config, now) or context["chris_away"])),
                                watches=watches, personal_flights=personal_flights,
                                arrival_allowed=(snapshot.get("demo") is False and calendar_fresh(
                                    snapshot.get("last_sync"), now, config.get("kids_stale_minutes", 30),
                                    failed=bool(snapshot.get("error")))),
                                nearby_visible=nearby_activity != "other", nearby_fast=nearby_activity == "nearby-paused")
                provider = self.feeds.operating_status_for_config(config, selected, now)
                self._vps_arrival(snapshot, config, selected, provider, now)
            except Exception:
                self.recorder.latest = None
                self.feeds.error = "Optional traffic feed is unavailable."
            else:
                # Capture even when a different card is visible. Recheck the
                # event clock after network I/O. A replay never buys a fix.
                try:
                    captured = datetime.now(timezone.utc)
                    self.recorder.update(self.feeds, snapshot, self.config.get(), selected,
                                         self.feeds.operating_status_for_config(config, selected, captured), captured)
                except Exception:
                    self.recorder.latest = None  # Damaged optional media must not stop live updates.
            try:
                self.flight_reports.update({"snapshot": snapshot, "operating_status": provider},
                                           self.config.get(), datetime.now(timezone.utc))
            except Exception:
                pass  # Never interrupt live tracking for an optional airport report.
            if config["updates_enabled"] and tick - last_update >= config["update_interval_minutes"] * 60:
                self.check_updates()
                last_update = time.monotonic()
            if tick-last_mail >= 300 or self._mail_refresh.is_set():
                if self._mail_worker is None or not self._mail_worker.is_alive():
                    self._mail_worker = threading.Thread(target=self._sync_messages, name="flightwall-messages", daemon=True)
                    self._mail_worker.start()
                    self._mail_refresh.clear()
                    last_mail = tick
            if tick-last_content >= 21600 or self._content_refresh.is_set():
                if self._content_worker is None or not self._content_worker.is_alive():
                    self._content_worker = threading.Thread(target=self._sync_content, name="flightwall-content", daemon=True)
                    self._content_worker.start()
                    self._content_refresh.clear()
                    last_content = tick
            self.stop_event.wait(2)

    def _sync_messages(self):
        if not self._mail_lock.acquire(blocking=False):
            return
        try:
            config = self.config.get()
            now = datetime.now(timezone.utc)
            if (not self.stop_event.is_set() and home_actions_enabled(config) and self.snapshot().get("demo") is False
                    and household_context({"presence": self.presence.snapshot(now)}, config, now)["chris_home"]):
                try:
                    self.home_action_mail.refresh(config, now)
                except Exception:
                    pass  # Action counts may expire without blocking travel and other mail feeds.
            if not self.stop_event.is_set() and config.get("delta_travel_enabled"):
                try:
                    self.delta_travel.sync()
                except Exception:
                    pass  # Never let an optional booking import interrupt other feeds.
            if not self.stop_event.is_set() and config.get("delta_travel_lisa_mail_enabled"):
                try:
                    self.delta_travel_lisa.sync()
                except Exception:
                    pass  # Lisa's separately consented mailbox has its own error state.
            # One worker per profile, even when the older Breeze-only option
            # remains selected alongside the broader reservation scope.
            for enabled, feed in ((config.get("lisa_airline_mail_enabled"), self.airline_mail),
                                  (config.get("chris_airline_mail_enabled") or config.get("chris_breeze_mail_enabled"),
                                   self.breeze_mail)):
                if not self.stop_event.is_set() and enabled:
                    try:
                        feed.sync()
                    except Exception:
                        pass  # Keep each opt-in independent of the other mailbox.
            if config["messages_enabled"]:
                for person in ("chris", "lisa"):
                    if not self.stop_event.is_set() and config[f"{person}_gmail_enabled"]:
                        self.messages.sync(person)
        except Exception:
            pass  # The feed keeps its own sanitized cache/error; flights remain available.
        finally:
            self._mail_lock.release()

    def _run_weather(self):
        # Weather has its own bounded network poller and provider cadence.
        # A slow forecast cannot delay calendar refresh, controls, or rendering.
        while not self.stop_event.is_set():
            try:
                self.weather.poll()
            except Exception:
                pass  # Provider/cache errors remain sanitized in weather status.
            self.stop_event.wait(2)

    def _run_trip_weather(self):
        # Airport batches/forecasts cannot block home weather or paid tracking.
        while not self.stop_event.is_set():
            try:
                now = datetime.now(timezone.utc)
                snapshot = self.snapshot()
                config = self.config.get()
                presence = self.presence.snapshot(now)
                self.commute.poll(snapshot, config, self.feeds, now, presence=presence)
                snapshot = attach_commute_plan(snapshot, self.data_dir, config, now)
                context = {"snapshot": snapshot, "presence": presence}
                config = self.config.get()
                self.trip_weather.poll(snapshot, now, preview=trip_weather_eligible(context, config, now),
                                       today=airport_today_eligible(context, config))
            except Exception:
                pass
            self.stop_event.wait(2)

    def _run_environment(self):
        # FAA advisories and national radar have their own bounded provider I/O.
        while not self.stop_event.is_set():
            try:
                self.environment.poll(self.snapshot(), datetime.now(timezone.utc))
            except Exception:
                pass
            self.stop_event.wait(2)

    def _run_dinner_options(self):
        # Slow optional generation cannot block calendars, Alexa or rendering.
        next_meals = 0
        while not self.stop_event.is_set():
            try:
                if self.config.get().get("dinner_options_enabled") is True:
                    if time.monotonic() >= next_meals:
                        kids = self.household.status().get("kids", {})
                        self.dinner_options.poll(kids, datetime.now(timezone.utc))
                        self.dinner_options.poll_picture(kids, datetime.now(timezone.utc))
                        next_meals = time.monotonic() + 60
                    self.dinner_options.pantry_pick.poll(self.dinner_options)
            except Exception:
                pass  # The generator exposes bounded, nonsecret status only.
            self.stop_event.wait(5)

    def _recipe_mail_enabled(self):
        config = self.config.get()
        return config.get("demo") is False and config.get("personal_enabled") is True

    def _shopping_mail_enabled(self):
        config = self.config.get()
        return config.get("demo") is False and config.get("guest_mode") is False and config.get("alexa_enabled") is True

    def email_shopping_list(self, payload):
        from .echo_shopping import read_shopping_items
        return {"status": self.shopping_mail.queue_list(payload.get("request_id"),
                                                        lambda: read_shopping_items(self.data_dir))}

    def _run_brief_focus(self):
        while not self.stop_event.is_set():
            try:
                if self.brief_focus.enabled() or self.home_action_focus.enabled():
                    now = datetime.now(timezone.utc)
                    status = self.display_status(now)
                    config = self.config.get()
                    day = now.date().isoformat()
                    rows = brief_rows(status.get("flight_context"), config)
                    if not self.stop_event.is_set():
                        self.brief_focus.poll((row[0] for row in rows if not row[3]), day)
                    if not self.stop_event.is_set():
                        codes = focus_candidates(status | {"backend_available": True}, config, now)
                        if any(not code.startswith("inbox_") for code in codes):
                            self.home_action_focus.poll(codes, day)
            except Exception:
                pass  # The optional model never blocks the board or logs response content.
            self.stop_event.wait(60)

    def _sample_alexa_pantry(self):
        from .family_pantry import Pantry
        config = self.config.get()
        if self._shopping_mail_enabled() and config.get("dinner_options_enabled") is True:
            now = datetime.now(timezone.utc)
            names, purchases = pantry_snapshot(self.data_dir, now)
            if names is not None:
                Pantry(self.data_dir).observe(names, now.astimezone(ZoneInfo(config["timezone"])).date(),
                                              purchases=purchases)

    def _run_recipe_mail(self):
        next_sample = 0
        while not self.stop_event.is_set():
            for mail in (self.recipe_shopping, self.groceries, self.recipe_mail, self.shopping_mail):
                try:
                    mail.poll()
                except Exception:
                    pass  # Never log addresses, credentials, or SMTP bodies.
            if time.monotonic() >= next_sample:
                next_sample = time.monotonic() + 30
                if self.shopping_list.path.exists():
                    self._sample_local_pantry()
            try:
                self._sample_alexa_pantry()  # Local mirror only, no extra Amazon calls.
            except (OSError, ValueError, TypeError, KeyError, OverflowError, RecursionError):
                pass  # A broken or unavailable list must never hold up recipe mail.
            self.stop_event.wait(5)

    def _run_camera_group_count(self):
        try:
            while not self.stop_event.is_set():
                try:
                    self.camera_group_count.poll()
                except Exception:
                    pass  # A private sample or optional API failure cannot interrupt the display.
                self.stop_event.wait(3)
        finally:
            self.camera_group_count.close()

    def _sync_content(self):
        if not self._content_lock.acquire(blocking=False):
            return
        try:
            self.content.refresh()
            # Design interests are the only input used for optional AI generation.
            # Neither mailbox contents nor health topics are sent to this endpoint.
            config = self.config.get()
            if config["openai_enabled"] and config["inspiration_enabled"] and config["inspiration_topics"]:
                self.content.generate_inspiration()
        except Exception:
            pass
        finally:
            self._content_lock.release()

    def start(self):
        self.remote = RemoteServer(self.data_dir, self.config.get, {
            "display_activity": self.note_display_activity,
            "observe_board": self.feeds.observe_board,
            "agenda_displayed": self.note_agenda_display,
            "get_status": self.status, "update_settings": self.update_settings,
            "refresh_calendar": self.refresh_calendar, "check_updates": self.check_updates,
            "create_personal_item": self.create_personal_item,
            "cancel_personal_item": self.cancel_personal_item,
            "get_voice_context": self.get_voice_context,
            "get_voice_briefing": self.get_voice_briefing,
            "select_dinner_option": self.select_dinner_option,
            "start_timer": self.start_timer, "cancel_timer": self.cancel_timer, "get_timers": self.get_timers,
            "create_flight_watch": self.create_flight_watch,
            "get_shopping_list": self.get_shopping_list,
            "email_shopping_list": self.email_shopping_list,
            "add_shopping_item": lambda payload: self._shopping_edit("add", payload),
            "remove_shopping_item": lambda payload: self._shopping_edit("remove", payload),
            "clear_shopping_list": self.clear_shopping_list, "show_shopping_list": self.show_shopping_list,
            "get_display_status": self.display_status,
            "companion_flight_report": self.flight_reports.companion,
            "companion_photo_focus": self.set_photo_focus,
            "companion_key": self.dinner_options._key,
            "companion_meals": self.personal.list_items,
            "companion_selected_dinner": self.personal.selected_dinner,
            "companion_dinner_options": self.dinner_options.companion_dinner_options,
            "companion_select_option": lambda payload: self.select_dinner_option(payload, companion=True),
            "companion_recipe": self.recipe_mail.selection_status,
            "companion_checklist": self.recipe_shopping.checklist,
            "companion_groceries": self.groceries.view,
            "companion_unpack": self.groceries.unpack,
            "update_presence": self.update_presence,
            "receive_notification": self.receive_notification,
            "setup_get": self.setup_get, "setup_save": self.setup_save,
            "setup_tasks": self.chris_agenda.tasks, "setup_task_edit": self.chris_agenda.edit,
            "get_dinner_options": lambda: self.dinner_options.status(include_recipes=True),
            "focus_display": lambda: self._focus_display(),
            "setup_calendars": self.household.list_calendars,
            "setup_kids_preview": self.household.preview_kids,
            "setup_refresh": self.refresh_calendar,
            "content_add": self.content.add_card,
            "content_generate": self.content.generate_inspiration,
            "setup_layover": self.content.add_layover,
        })
        self.remote.start()
        self.worker = threading.Thread(target=self._run, name="flightwall-sync", daemon=True)
        self.worker.start()
        self._weather_worker = threading.Thread(target=self._run_weather, name="flightwall-weather", daemon=True)
        self._weather_worker.start()
        self._trip_weather_worker = threading.Thread(target=self._run_trip_weather, name="flightwall-trip-weather", daemon=True)
        self._trip_weather_worker.start()
        self._environment_worker = threading.Thread(target=self._run_environment, name="flightwall-environment", daemon=True)
        self._environment_worker.start()
        self._dinner_worker = threading.Thread(target=self._run_dinner_options, name="flightwall-dinner-options", daemon=True)
        self._dinner_worker.start()
        self._recipe_worker = threading.Thread(target=self._run_recipe_mail, name="flightwall-recipe-mail", daemon=True)
        self._recipe_worker.start()
        self._brief_worker = threading.Thread(target=self._run_brief_focus, name="flightwall-brief-focus", daemon=True)
        self._brief_worker.start()
        self._camera_count_worker = threading.Thread(target=self._run_camera_group_count,
                                                     name="flightwall-camera-count", daemon=True)
        self._camera_count_worker.start()
        return self

    def _focus_display(self):
        from .window_focus import focus_window
        return focus_window(self.install_dir, self.data_dir)

    def stop(self):
        self.stop_event.set()
        self.recorder.latest = None
        self.feeds.datalink.close()
        if self.remote:
            self.remote.stop()
        if self.worker:
            self.worker.join(timeout=2)
        if self._agenda_worker:
            self._agenda_worker.join(timeout=2)
        if self._home_briefing_worker:
            self._home_briefing_worker.join(timeout=2)
        if self._weather_worker:
            self._weather_worker.join(timeout=2)
        if self._trip_weather_worker:
            self._trip_weather_worker.join(timeout=2)
        if self._environment_worker:
            self._environment_worker.join(timeout=2)
        if self._dinner_worker:
            self._dinner_worker.join(timeout=2)
        if self._recipe_worker:
            self._recipe_worker.join(timeout=2)
        if self._brief_worker:
            self._brief_worker.join(timeout=2)
        if self._camera_count_worker:
            self._camera_count_worker.join(timeout=2)
