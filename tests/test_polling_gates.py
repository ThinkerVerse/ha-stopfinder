"""Pins the promise that nothing is requested outside a trip window.

Two timers run: a slow schedule tick that only computes window state, and an
in-window timer that carries every recurring request. These tests assert the
division, since a stray call on the slow tick would be invisible in normal use
but would poll the API around the clock.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta, timezone

from homeassistant.config_entries import ConfigEntry

from sf.api import GpsFix, StudentSchedule, Trip
from sf.const import (
    CONF_DELAYED_START,
    CONF_ANNOUNCEMENT_LEAD_HOURS,
    CONF_ANNOUNCEMENT_POLL_MINUTES,
    CONF_ANNOUNCEMENT_TRAIL_HOURS,
    CONF_GEO_ALERT_POLL_SECONDS,
    CONF_LAST_BUS_NUMBERS,
    CONF_ROSTER_REFRESH_MINUTES,
    CONF_SCHEDULE_TICK_SECONDS,
    CONF_SUBSCRIBER_ID,
    CONF_SUBSTITUTION_NOTIFICATION,
    EVENT_VEHICLE_SUBSTITUTION,
    GEO_ALERT_POLL_SECONDS,
    ROSTER_REFRESH_MINUTES,
    SCHEDULE_TICK_SECONDS,
)
from sf.coordinator import RiderState, StopfinderCoordinator

RIDER_ID = 1234567
NOW = datetime(2026, 8, 11, 12, 0, tzinfo=timezone.utc)


class _CountingApi:
    """Records every endpoint the coordinator reaches for.

    `roster` is what /students will return, so a test can leave it alone (the
    schedule is unchanged, as on most refreshes) or swap it to model dispatch
    reassigning the bus.
    """

    def __init__(self, roster: list[StudentSchedule] | None = None) -> None:
        self.calls: list[str] = []
        self.roster = roster if roster is not None else []
        self.client_id = "bartholomew"
        self.client_keys = "bartholomew"

    async def fetch_gps(self, group):
        self.calls.append("gps")
        return GpsFix(latitude=39.1, longitude=-85.9, fix_time=NOW, raw={})

    async def fetch_geo_alerts(self, subscriber_id, requests, language):
        self.calls.append("geo_alerts")
        return []

    async def fetch_announcements(self):
        self.calls.append("announcements")
        return []

    async def fetch_students(self, day=None):
        self.calls.append("students")
        return list(self.roster)

    async def fetch_client_identity(self):
        self.calls.append("apiversions")
        return {}


class _FakeBus:
    def async_fire(self, event_type, data) -> None:
        pass


class _FakeConfigEntries:
    """Just enough to let the coordinator persist the bus-number baseline."""

    def async_update_entry(self, entry, data=None, **_kwargs) -> None:
        if data is not None:
            entry.data = data


class _FakeHass:
    def __init__(self) -> None:
        self.bus = _FakeBus()
        self.config = type("Config", (), {"language": "en"})()
        self.config_entries = _FakeConfigEntries()


def _trip(*, start: datetime, finish: datetime) -> Trip:
    return Trip(
        trip_id=303,
        name="233 AM",
        bus_number="233",
        vehicle_id=100,
        to_school=True,
        start_time=start,
        finish_time=finish,
        pickup_stop_id=1,
        dropoff_stop_id=2,
        pickup_stop_name="Elm St & 3rd",
        dropoff_stop_name="School",
        before_trip_min=15,
        after_trip_min=15,
    )


def _schedule(*trips: Trip) -> StudentSchedule:
    return StudentSchedule(
        rider_id=RIDER_ID,
        first_name="Test",
        last_name="Student",
        school="School",
        client_id=577,
        data_source_id=45,
        display_vehicle_on_map=True,
        tz_offset_minutes=-240.0,
        trips=list(trips),
    )


def _coordinator(*, trip: Trip, options: dict | None = None, roster=None):
    entry = ConfigEntry(
        data={CONF_SUBSCRIBER_ID: 2058262}, options=options or {}
    )
    coordinator = StopfinderCoordinator(hass=_FakeHass(), entry=entry)
    # By default /students returns the same schedule, so a refresh is a no-op.
    coordinator.api = _CountingApi(
        roster=roster if roster is not None else [_schedule(trip)]
    )
    coordinator.data = {RIDER_ID: RiderState(schedule=_schedule(trip))}
    # Pretend the roster is already current, so the rollover fetch is not due.
    coordinator._schedule_day = date.today()
    coordinator._roster_refreshed_at = NOW

    async def _no_auth_needed() -> None:
        return None

    coordinator._ensure_token = _no_auth_needed
    return coordinator


# A window that is closed at NOW, and one that is open.
CLOSED_TRIP = _trip(
    start=NOW + timedelta(hours=5), finish=NOW + timedelta(hours=6)
)
OPEN_TRIP = _trip(start=NOW - timedelta(minutes=5), finish=NOW + timedelta(minutes=30))


class TestOutsideAWindow:
    def test_the_schedule_tick_makes_no_request(self) -> None:
        coordinator = _coordinator(trip=CLOSED_TRIP)

        asyncio.run(coordinator._async_schedule_tick(NOW))

        assert coordinator.api.calls == []

    def test_no_in_window_timer_is_armed(self) -> None:
        coordinator = _coordinator(trip=CLOSED_TRIP)

        asyncio.run(coordinator._async_schedule_tick(NOW))

        assert coordinator._unsub_gps is None

    def test_repeated_ticks_stay_silent(self) -> None:
        """A whole quiet day of ticks must not accumulate any traffic."""
        coordinator = _coordinator(trip=CLOSED_TRIP)

        for _ in range(60):
            asyncio.run(coordinator._async_schedule_tick(NOW))

        assert coordinator.api.calls == []

    def test_the_in_window_tick_is_a_no_op_if_it_somehow_fires(self) -> None:
        coordinator = _coordinator(trip=CLOSED_TRIP)

        asyncio.run(coordinator._async_gps_tick(NOW))

        assert coordinator.api.calls == []


class TestInsideAWindow:
    def test_opening_a_window_fetches_everything_at_once(self) -> None:
        """No waiting out an interval at the moment the bus starts running."""
        coordinator = _coordinator(trip=OPEN_TRIP)

        asyncio.run(coordinator._async_schedule_tick(NOW))

        # The roster goes first: a substitution decided before the run starts
        # has to be known before the first group name is built.
        assert coordinator.api.calls == [
            "students", "gps", "geo_alerts", "announcements",
        ]
        assert coordinator._unsub_gps is not None

    def test_later_ticks_poll_gps_but_throttle_the_rest(self) -> None:
        coordinator = _coordinator(trip=OPEN_TRIP)
        asyncio.run(coordinator._async_schedule_tick(NOW))
        coordinator.api.calls.clear()

        # One second later: GPS is due every tick, the others are not.
        asyncio.run(coordinator._async_gps_tick(NOW + timedelta(seconds=1)))

        assert coordinator.api.calls == ["gps"]

    def test_geo_alerts_come_round_again_on_their_own_interval(self) -> None:
        coordinator = _coordinator(trip=OPEN_TRIP)
        asyncio.run(coordinator._async_schedule_tick(NOW))
        coordinator.api.calls.clear()

        later = NOW + timedelta(seconds=GEO_ALERT_POLL_SECONDS)
        asyncio.run(coordinator._async_gps_tick(later))

        assert coordinator.api.calls == ["gps", "geo_alerts"]

    def test_the_geo_alert_interval_is_configurable(self) -> None:
        coordinator = _coordinator(
            trip=OPEN_TRIP, options={CONF_GEO_ALERT_POLL_SECONDS: 120}
        )
        asyncio.run(coordinator._async_schedule_tick(NOW))
        coordinator.api.calls.clear()

        asyncio.run(coordinator._async_gps_tick(NOW + timedelta(seconds=30)))
        assert coordinator.api.calls == ["gps"]

        asyncio.run(coordinator._async_gps_tick(NOW + timedelta(seconds=120)))
        assert coordinator.api.calls == ["gps", "gps", "geo_alerts"]

    def test_announcements_do_not_ride_the_in_window_timer(self) -> None:
        """They answer to a wider window, so they live on the schedule tick."""
        coordinator = _coordinator(trip=OPEN_TRIP)
        asyncio.run(coordinator._async_schedule_tick(NOW))
        coordinator.api.calls.clear()

        asyncio.run(coordinator._async_gps_tick(NOW + timedelta(hours=1)))

        assert "announcements" not in coordinator.api.calls


class TestWindowClosing:
    def test_closing_disarms_the_timer(self) -> None:
        coordinator = _coordinator(trip=OPEN_TRIP)
        asyncio.run(coordinator._async_schedule_tick(NOW))
        assert coordinator._unsub_gps is not None

        # Two hours on, the window has closed.
        asyncio.run(coordinator._async_schedule_tick(NOW + timedelta(hours=2)))

        assert coordinator._unsub_gps is None

    def test_reopening_fetches_immediately_again(self) -> None:
        coordinator = _coordinator(trip=OPEN_TRIP)
        asyncio.run(coordinator._async_schedule_tick(NOW))
        coordinator._stop_gps_polling()
        coordinator.api.calls.clear()

        asyncio.run(coordinator._async_schedule_tick(NOW))

        # Announcements are already primed and not due again yet.
        assert coordinator.api.calls == ["students", "gps", "geo_alerts"]


class TestAnnouncementWindow:
    """A wider bracket than the trip windows, anchored on the route itself."""

    def test_opens_the_configured_lead_before_the_first_trip(self) -> None:
        # Route starts 07:21 local; a 3h lead means polling from 04:21.
        start = datetime(2026, 8, 11, 7, 21, tzinfo=timezone.utc)
        coordinator = _coordinator(
            trip=_trip(start=start, finish=start + timedelta(hours=1))
        )

        window_start, _ = coordinator.announcement_window

        assert window_start == datetime(2026, 8, 11, 4, 21, tzinfo=timezone.utc)

    def test_closes_the_configured_trail_after_the_last_trip(self) -> None:
        start = datetime(2026, 8, 11, 7, 21, tzinfo=timezone.utc)
        finish = datetime(2026, 8, 11, 15, 12, tzinfo=timezone.utc)
        coordinator = _coordinator(trip=_trip(start=start, finish=finish))

        _, window_end = coordinator.announcement_window

        assert window_end == datetime(2026, 8, 11, 18, 12, tzinfo=timezone.utc)

    def test_the_lead_and_trail_are_configurable(self) -> None:
        start = datetime(2026, 8, 11, 7, 0, tzinfo=timezone.utc)
        coordinator = _coordinator(
            trip=_trip(start=start, finish=start + timedelta(hours=1)),
            options={
                CONF_ANNOUNCEMENT_LEAD_HOURS: 1,
                CONF_ANNOUNCEMENT_TRAIL_HOURS: 0,
            },
        )

        window_start, window_end = coordinator.announcement_window

        assert window_start == datetime(2026, 8, 11, 6, 0, tzinfo=timezone.utc)
        assert window_end == datetime(2026, 8, 11, 8, 0, tzinfo=timezone.utc)

    def test_a_day_with_no_trips_has_no_window(self) -> None:
        """A weekend or snow day stays completely silent."""
        coordinator = _coordinator(trip=CLOSED_TRIP)
        coordinator.data[RIDER_ID].schedule.trips = []

        assert coordinator.announcement_window is None
        assert not coordinator._in_announcement_window(NOW)

    def test_announcements_poll_before_the_trip_window_opens(self) -> None:
        """The whole point: caught two hours before the bus is due."""
        start = NOW + timedelta(hours=2)
        coordinator = _coordinator(
            trip=_trip(start=start, finish=start + timedelta(hours=1))
        )

        asyncio.run(coordinator._async_schedule_tick(NOW))

        # No trip is running, so no GPS or geo alerts — but the notice is caught.
        assert coordinator.api.calls == ["announcements"]
        assert coordinator._unsub_gps is None

    def test_nothing_polls_outside_the_wider_window_either(self) -> None:
        start = NOW + timedelta(hours=9)
        coordinator = _coordinator(
            trip=_trip(start=start, finish=start + timedelta(hours=1))
        )

        asyncio.run(coordinator._async_schedule_tick(NOW))

        assert coordinator.api.calls == []

    def test_announcements_repeat_on_their_own_interval(self) -> None:
        start = NOW + timedelta(hours=2)
        coordinator = _coordinator(
            trip=_trip(start=start, finish=start + timedelta(hours=1)),
            options={CONF_ANNOUNCEMENT_POLL_MINUTES: 15},
        )
        asyncio.run(coordinator._async_schedule_tick(NOW))
        coordinator.api.calls.clear()

        asyncio.run(coordinator._async_schedule_tick(NOW + timedelta(minutes=14)))
        assert coordinator.api.calls == []

        asyncio.run(coordinator._async_schedule_tick(NOW + timedelta(minutes=15)))
        # The schedule re-read shares the bracket; only announcements are asserted.
        assert [c for c in coordinator.api.calls if c != "students"] == [
            "announcements"
        ]


class TestScheduleTickInterval:
    def test_defaults_and_override(self) -> None:
        assert _coordinator(trip=CLOSED_TRIP).schedule_tick_interval == timedelta(
            seconds=SCHEDULE_TICK_SECONDS
        )
        coordinator = _coordinator(
            trip=CLOSED_TRIP, options={CONF_SCHEDULE_TICK_SECONDS: 120}
        )
        assert coordinator.schedule_tick_interval == timedelta(seconds=120)

    def test_applying_options_rearms_the_schedule_timer(self) -> None:
        coordinator = _coordinator(trip=CLOSED_TRIP)
        coordinator._start_schedule_timer()
        assert coordinator._schedule_interval == timedelta(
            seconds=SCHEDULE_TICK_SECONDS
        )

        coordinator.entry.options = {CONF_SCHEDULE_TICK_SECONDS: 120}
        coordinator.async_apply_options()

        assert coordinator._schedule_interval == timedelta(seconds=120)
        assert coordinator._unsub_schedule is not None


class TestVehicleSubstitution:
    """Dispatch swaps the bus mid-day; the roster is the only place that shows."""

    def _running(self, bus: str) -> Trip:
        trip = _trip(
            start=NOW - timedelta(minutes=5), finish=NOW + timedelta(minutes=30)
        )
        trip.bus_number = bus
        return trip

    def test_the_group_name_follows_the_new_bus(self) -> None:
        """The whole bug: /gps was still being asked for the old bus."""
        coordinator = _coordinator(trip=self._running("233"))
        asyncio.run(coordinator._async_schedule_tick(NOW))
        assert list(coordinator._groups_to_poll()) == ["577_45_233"]

        # Dispatch reassigns the trip to 242.
        coordinator.api.roster = [_schedule(self._running("242"))]
        coordinator._roster_refreshed_at = None
        asyncio.run(coordinator._async_gps_tick(NOW))

        assert list(coordinator._groups_to_poll()) == ["577_45_242"]

    def test_an_event_is_raised_for_the_swap(self) -> None:
        coordinator = _coordinator(trip=self._running("233"))
        asyncio.run(coordinator._async_schedule_tick(NOW))
        fired: list[tuple[str, dict]] = []
        coordinator.hass.bus.async_fire = lambda t, d: fired.append((t, d))

        coordinator.api.roster = [_schedule(self._running("242"))]
        coordinator._roster_refreshed_at = None
        asyncio.run(coordinator._async_gps_tick(NOW))

        [(event_type, data)] = [e for e in fired if e[0] == EVENT_VEHICLE_SUBSTITUTION]
        assert event_type == EVENT_VEHICLE_SUBSTITUTION
        assert data["previous_bus_number"] == "233"
        assert data["bus_number"] == "242"
        assert data["trip_id"] == 303
        assert data["student"] == "Test Student"

    def test_an_unchanged_roster_raises_nothing(self) -> None:
        coordinator = _coordinator(trip=self._running("233"))
        asyncio.run(coordinator._async_schedule_tick(NOW))
        fired: list[tuple[str, dict]] = []
        coordinator.hass.bus.async_fire = lambda t, d: fired.append((t, d))

        coordinator._roster_refreshed_at = None
        asyncio.run(coordinator._async_gps_tick(NOW))

        assert [e for e in fired if e[0] == EVENT_VEHICLE_SUBSTITUTION] == []

    def test_a_change_across_the_day_boundary_is_caught(self) -> None:
        """The reported case: yesterday's bus is not the one running today.

        The app learns this from a message thread the integration does not read,
        so the roster comparison is the only signal available.
        """
        coordinator = _coordinator(trip=self._running("233"))
        asyncio.run(coordinator._refresh_schedule(NOW))  # seeds the baseline
        fired: list[tuple[str, dict]] = []
        coordinator.hass.bus.async_fire = lambda t, d: fired.append((t, d))

        # Next morning, same trip, different bus.
        coordinator._schedule_day = date.today() - timedelta(days=1)
        coordinator.api.roster = [_schedule(self._running("242"))]
        asyncio.run(coordinator._refresh_schedule(NOW + timedelta(hours=20)))

        [(_, data)] = [e for e in fired if e[0] == EVENT_VEHICLE_SUBSTITUTION]
        assert data["previous_bus_number"] == "233"
        assert data["bus_number"] == "242"

    def test_the_roster_is_throttled_like_everything_else(self) -> None:
        coordinator = _coordinator(trip=self._running("233"))
        asyncio.run(coordinator._async_schedule_tick(NOW))
        coordinator.api.calls.clear()

        # Well inside the interval: no refetch.
        asyncio.run(coordinator._async_gps_tick(NOW + timedelta(minutes=5)))
        assert "students" not in coordinator.api.calls

        asyncio.run(
            coordinator._async_gps_tick(NOW + timedelta(minutes=ROSTER_REFRESH_MINUTES))
        )
        assert "students" in coordinator.api.calls

    def test_the_roster_interval_is_configurable(self) -> None:
        coordinator = _coordinator(
            trip=self._running("233"), options={CONF_ROSTER_REFRESH_MINUTES: 60}
        )
        asyncio.run(coordinator._async_schedule_tick(NOW))
        coordinator.api.calls.clear()

        asyncio.run(coordinator._async_gps_tick(NOW + timedelta(minutes=30)))
        assert "students" not in coordinator.api.calls

        asyncio.run(coordinator._async_gps_tick(NOW + timedelta(minutes=60)))
        assert "students" in coordinator.api.calls

    def test_the_roster_is_not_refetched_outside_a_window(self) -> None:
        """Still silent when no bus is running."""
        coordinator = _coordinator(trip=CLOSED_TRIP)
        coordinator._roster_refreshed_at = None

        asyncio.run(coordinator._async_gps_tick(NOW))

        assert coordinator.api.calls == []


class TestSubstitutionBaseline:
    """The comparison has to outlive the day boundary and a restart."""

    def _running(self, bus: str) -> Trip:
        trip = _trip(
            start=NOW - timedelta(minutes=5), finish=NOW + timedelta(minutes=30)
        )
        trip.bus_number = bus
        return trip

    def test_the_baseline_is_written_to_the_entry(self) -> None:
        coordinator = _coordinator(trip=self._running("233"))
        asyncio.run(coordinator._refresh_schedule(NOW))

        stored = coordinator.entry.data[CONF_LAST_BUS_NUMBERS]
        assert stored == {f"{RIDER_ID}:303": "233"}

    def test_a_restart_still_notices_the_swap(self) -> None:
        """Fresh coordinator, no in-memory history — only the stored baseline."""
        entry = ConfigEntry(
            data={
                CONF_SUBSCRIBER_ID: 2058262,
                CONF_LAST_BUS_NUMBERS: {f"{RIDER_ID}:303": "233"},
            }
        )
        coordinator = StopfinderCoordinator(hass=_FakeHass(), entry=entry)
        coordinator.api = _CountingApi(roster=[_schedule(self._running("242"))])

        async def _no_auth_needed() -> None:
            return None

        coordinator._ensure_token = _no_auth_needed
        fired: list[tuple[str, dict]] = []
        coordinator.hass.bus.async_fire = lambda t, d: fired.append((t, d))

        asyncio.run(coordinator._refresh_schedule(NOW))

        [(_, data)] = [e for e in fired if e[0] == EVENT_VEHICLE_SUBSTITUTION]
        assert data["previous_bus_number"] == "233"
        assert data["bus_number"] == "242"

    def test_a_trip_seen_for_the_first_time_only_seeds(self) -> None:
        """Nothing to have changed from, so no event on a first install."""
        coordinator = _coordinator(trip=self._running("233"))
        fired: list[tuple[str, dict]] = []
        coordinator.hass.bus.async_fire = lambda t, d: fired.append((t, d))

        asyncio.run(coordinator._refresh_schedule(NOW))

        assert [e for e in fired if e[0] == EVENT_VEHICLE_SUBSTITUTION] == []
        assert coordinator._last_bus_numbers == {f"{RIDER_ID}:303": "233"}

    def test_a_no_service_day_does_not_wipe_the_baseline(self) -> None:
        """Otherwise a weekend would erase it and Monday's swap would be missed."""
        coordinator = _coordinator(trip=self._running("233"))
        asyncio.run(coordinator._refresh_schedule(NOW))

        coordinator.api.roster = []  # weekend: student present, no trips
        asyncio.run(coordinator._refresh_schedule(NOW + timedelta(days=1)))

        assert coordinator._last_bus_numbers == {f"{RIDER_ID}:303": "233"}

    def test_the_stale_position_is_dropped_on_a_swap(self) -> None:
        """It belongs to the other bus, and its timestamp would look fresh."""
        coordinator = _coordinator(trip=self._running("233"))
        asyncio.run(coordinator._refresh_schedule(NOW))
        coordinator.data[RIDER_ID].fix = GpsFix(
            latitude=39.1, longitude=-85.9, fix_time=NOW, raw={}
        )

        coordinator.api.roster = [_schedule(self._running("242"))]
        asyncio.run(coordinator._refresh_schedule(NOW + timedelta(minutes=20)))

        assert coordinator.data[RIDER_ID].fix is None

    def test_an_unchanged_bus_keeps_the_position(self) -> None:
        coordinator = _coordinator(trip=self._running("233"))
        asyncio.run(coordinator._refresh_schedule(NOW))
        coordinator.data[RIDER_ID].fix = GpsFix(
            latitude=39.1, longitude=-85.9, fix_time=NOW, raw={}
        )

        asyncio.run(coordinator._refresh_schedule(NOW + timedelta(minutes=20)))

        assert coordinator.data[RIDER_ID].fix is not None


class TestSubstitutionNotification:
    def _running(self, bus: str) -> Trip:
        trip = _trip(
            start=NOW - timedelta(minutes=5), finish=NOW + timedelta(minutes=30)
        )
        trip.bus_number = bus
        return trip

    def _swap(self, options: dict | None = None):
        from homeassistant.components import persistent_notification

        persistent_notification.created.clear()
        coordinator = _coordinator(trip=self._running("233"), options=options)
        asyncio.run(coordinator._refresh_schedule(NOW))
        coordinator.api.roster = [_schedule(self._running("242"))]
        asyncio.run(coordinator._refresh_schedule(NOW + timedelta(minutes=20)))
        return persistent_notification.created

    def test_a_notification_is_raised(self) -> None:
        [note] = self._swap()

        assert note["title"] == "Bus change for Test Student"
        assert "242" in note["message"] and "233" in note["message"]
        assert note["notification_id"] == f"stopfinder_substitution_{RIDER_ID}_303"

    def test_it_can_be_turned_off(self) -> None:
        assert self._swap({CONF_SUBSTITUTION_NOTIFICATION: False}) == []

    def test_the_substitution_is_recorded_on_the_rider(self) -> None:
        coordinator = _coordinator(trip=self._running("233"))
        asyncio.run(coordinator._refresh_schedule(NOW))
        coordinator.api.roster = [_schedule(self._running("242"))]
        asyncio.run(coordinator._refresh_schedule(NOW + timedelta(minutes=20)))

        change = coordinator.data[RIDER_ID].substitution
        assert change.previous_bus_number == "233"
        assert change.bus_number == "242"
        assert change.detected_at == NOW + timedelta(minutes=20)


class TestRosterRereadKeepsTheRunningTrip:
    """A roster re-read mid-trip must not publish a moment of "no trip".

    Seen in the field as the GPS status going unknown and straight back to
    ValidGPS every time the roster was re-read.
    """

    def test_listeners_never_see_the_trip_drop(self) -> None:
        coordinator = _coordinator(trip=OPEN_TRIP)
        coordinator.data[RIDER_ID].active_trip = OPEN_TRIP
        seen: list[object] = []
        publish = coordinator.async_set_updated_data

        def _record(data) -> None:
            seen.append(data[RIDER_ID].active_trip)
            publish(data)

        coordinator.async_set_updated_data = _record
        asyncio.run(coordinator._refresh_schedule(NOW))

        assert seen and seen[0] is not None
        assert seen[0].trip_id == OPEN_TRIP.trip_id

    def test_a_hidden_map_still_has_no_trip(self) -> None:
        schedule = _schedule(OPEN_TRIP)
        schedule.display_vehicle_on_map = False
        coordinator = _coordinator(trip=OPEN_TRIP, roster=[schedule])
        asyncio.run(coordinator._refresh_schedule(NOW))

        assert coordinator.data[RIDER_ID].active_trip is None


def _morning_trip() -> Trip:
    """07:20-08:10, as the observed route. NOW (12:00 UTC) is inside it."""
    return _trip(
        start=NOW - timedelta(minutes=10), finish=NOW + timedelta(minutes=40)
    )


class TestDelayedStart:
    """A snow delay the district never put into the schedule.

    Observed: the bus ran two hours late with adjustMinutes still 0, so the
    tracker watched the normal window and stopped before the bus set out.
    """

    def _coordinator(self, *, to_school: bool = True):
        trip = _morning_trip()
        trip.to_school = to_school
        coordinator = _coordinator(trip=trip)
        coordinator.data[RIDER_ID].active_trip = trip
        return coordinator

    def test_setting_it_moves_the_window_later(self) -> None:
        coordinator = self._coordinator()
        asyncio.run(coordinator.async_set_delayed_start(120))

        trip = coordinator.data[RIDER_ID].schedule.trips[0]
        assert trip.delay_minutes == 120
        assert not trip.is_running(NOW)
        assert trip.is_running(NOW + timedelta(hours=2))

    def test_an_open_window_closes_at_once(self) -> None:
        coordinator = self._coordinator()
        asyncio.run(coordinator._async_schedule_tick(NOW))
        assert coordinator._unsub_gps is not None

        asyncio.run(coordinator.async_set_delayed_start(120))

        assert coordinator._unsub_gps is None
        assert coordinator.data[RIDER_ID].active_trip is None

    def test_it_is_persisted_for_today(self) -> None:
        coordinator = self._coordinator()
        asyncio.run(coordinator.async_set_delayed_start(90))

        assert coordinator.entry.data[CONF_DELAYED_START] == {
            "day": date.today().isoformat(),
            "minutes": 90,
        }
        assert coordinator.delayed_start_minutes == 90

    def test_it_survives_a_roster_reread(self) -> None:
        coordinator = self._coordinator()
        asyncio.run(coordinator.async_set_delayed_start(120))

        asyncio.run(coordinator._refresh_schedule(NOW))

        assert coordinator.data[RIDER_ID].schedule.trips[0].delay_minutes == 120

    def test_yesterdays_delay_has_lapsed(self) -> None:
        coordinator = self._coordinator()
        yesterday = date.today() - timedelta(days=1)
        coordinator.entry.data = {
            **coordinator.entry.data,
            CONF_DELAYED_START: {"day": yesterday.isoformat(), "minutes": 120},
        }
        assert coordinator.delayed_start_minutes == 0

        coordinator._schedule_day = yesterday  # the next refresh rolls over
        asyncio.run(coordinator._refresh_schedule(NOW))

        assert CONF_DELAYED_START not in coordinator.entry.data
        assert coordinator.data[RIDER_ID].schedule.trips[0].delay_minutes == 0

    def test_dismissal_is_not_moved(self) -> None:
        coordinator = self._coordinator(to_school=False)
        asyncio.run(coordinator.async_set_delayed_start(120))

        assert coordinator.data[RIDER_ID].schedule.trips[0].delay_minutes == 0

    def test_clearing_it_restores_the_schedule(self) -> None:
        coordinator = self._coordinator()
        asyncio.run(coordinator.async_set_delayed_start(120))
        asyncio.run(coordinator.async_set_delayed_start(0))

        assert CONF_DELAYED_START not in coordinator.entry.data
        assert coordinator.data[RIDER_ID].schedule.trips[0].is_running(NOW)

    def test_it_does_not_stack_on_the_districts_own_shift(self) -> None:
        trip = _morning_trip()
        trip.adjust_minutes = 120
        trip.delay_minutes = 120
        assert trip.shift_minutes == 120

    def test_a_district_shift_earlier_still_applies_without_a_delay(self) -> None:
        trip = _morning_trip()
        trip.adjust_minutes = -30
        assert trip.shift_minutes == -30


class TestScheduleRereadDuringSchoolHours:
    """Outside a trip but inside the bracket, the schedule is re-read.

    So a delay the district publishes after the midnight read still moves the
    window before the bus runs.
    """

    def test_a_late_published_shift_opens_the_window(self) -> None:
        # Scheduled two hours ago and over; the district then delays it 2h.
        earlier = _trip(
            start=NOW - timedelta(hours=2), finish=NOW - timedelta(hours=1)
        )
        coordinator = _coordinator(trip=earlier)
        coordinator._roster_refreshed_at = NOW - timedelta(hours=1)
        shifted = _trip(
            start=NOW - timedelta(hours=2), finish=NOW - timedelta(hours=1)
        )
        shifted.adjust_minutes = 120
        coordinator.api.roster = [_schedule(shifted)]

        asyncio.run(coordinator._async_schedule_tick(NOW))

        assert coordinator.api.calls[0] == "students"
        assert coordinator._unsub_gps is not None
        assert "gps" in coordinator.api.calls

    def test_it_is_throttled_to_the_roster_interval(self) -> None:
        later = _trip(
            start=NOW + timedelta(hours=2), finish=NOW + timedelta(hours=3)
        )
        coordinator = _coordinator(trip=later)  # roster read at NOW

        asyncio.run(coordinator._async_schedule_tick(NOW + timedelta(minutes=14)))
        assert "students" not in coordinator.api.calls

        asyncio.run(coordinator._async_schedule_tick(NOW + timedelta(minutes=15)))
        assert "students" in coordinator.api.calls
