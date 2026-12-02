"""On-demand tracking of a bus by number, for field trips.

A field trip runs on a bus that is not on the student's roster, so the regular
trip windows never open for it. All the app needs to locate a bus is the /gps
group name, `{clientId}_{dataSourceId}_{busNumber}`, and the first two parts are
the district's, so they can be borrowed from any student on the account.

Nothing here polls by itself. The user types a bus number and presses Start;
polling runs until Stop is pressed, the auto-stop timer fires, or Home Assistant
restarts. The bus number is remembered across restarts, the running state is
not, so a restart never resumes polling a bus nobody asked about today.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from homeassistant.core import callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.event import async_call_later, async_track_time_interval

from .api import GpsFix
from .const import (
    CONF_FIELD_TRIP_AUTO_STOP_HOURS,
    CONF_FIELD_TRIP_BUS_NUMBER,
    CONF_GROUP_PREFIX,
    FIELD_TRIP_AUTO_STOP_HOURS,
    FIELD_TRIP_BUS_NUMBER_MAX_LENGTH,
    GPS_NOT_AVAILABLE,
    GPS_SEARCHING,
    GPS_VALID,
)

if TYPE_CHECKING:
    from .coordinator import StopfinderCoordinator

_LOGGER = logging.getLogger(__name__)

# Bus numbers are short alphanumerics ("233", "B-12"). Anything else is refused,
# since it ends up inside a query parameter.
_BUS_NUMBER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]*$")

STATUS_STOPPED = "stopped"


class FieldTripTracker:
    """State and polling for the one on-demand bus."""

    def __init__(self, coordinator: StopfinderCoordinator) -> None:
        self._coordinator = coordinator
        self.bus_number: str = str(
            coordinator.entry.data.get(CONF_FIELD_TRIP_BUS_NUMBER) or ""
        )
        self.active = False
        self.started_at: datetime | None = None
        self.stops_at: datetime | None = None
        self.stop_reason: str | None = None
        self.fix: GpsFix | None = None
        self.last_polled_at: datetime | None = None
        self._tracking_bus: str = ""
        self._unsub_poll: Callable[[], None] | None = None
        self._poll_interval: timedelta | None = None
        self._unsub_auto_stop: Callable[[], None] | None = None
        self._listeners: list[Callable[[], None]] = []

    # -- listeners --------------------------------------------------------------

    def async_add_listener(self, update: Callable[[], None]) -> Callable[[], None]:
        self._listeners.append(update)

        def _remove() -> None:
            if update in self._listeners:
                self._listeners.remove(update)

        return _remove

    def _notify(self) -> None:
        for update in list(self._listeners):
            update()

    # -- derived state ----------------------------------------------------------

    @property
    def tracking_bus(self) -> str:
        """The bus being polled right now ("" when stopped)."""
        return self._tracking_bus if self.active else ""

    @property
    def auto_stop(self) -> timedelta:
        hours = self._coordinator.entry.options.get(
            CONF_FIELD_TRIP_AUTO_STOP_HOURS, FIELD_TRIP_AUTO_STOP_HOURS
        )
        return timedelta(hours=float(hours))

    def status(self, now: datetime | None = None) -> str:
        """Same vocabulary as the per-student GPS status, plus `stopped`."""
        if not self.active:
            return STATUS_STOPPED
        if self.fix is None:
            return GPS_SEARCHING
        if self.fix.is_fresh(now):
            return GPS_VALID
        return GPS_NOT_AVAILABLE

    def fix_age_seconds(self, now: datetime | None = None) -> int | None:
        if self.fix is None:
            return None
        now = now or datetime.now(timezone.utc)
        return int((now - self.fix.fix_time).total_seconds())

    # -- input ------------------------------------------------------------------

    @staticmethod
    def normalize(value: str) -> str:
        value = (value or "").strip()
        if not value:
            return ""
        if len(value) > FIELD_TRIP_BUS_NUMBER_MAX_LENGTH or not _BUS_NUMBER_RE.match(
            value
        ):
            raise HomeAssistantError(
                f"'{value}' does not look like a bus number (letters, digits, "
                f"'-' and '.', up to {FIELD_TRIP_BUS_NUMBER_MAX_LENGTH} characters)"
            )
        return value

    def set_bus_number(self, value: str) -> None:
        """Remember the number. Takes effect on the next Start.

        Changing it while tracking does not silently retarget the poll: the
        tracker keeps following the bus it was started on until Start is pressed
        again, so a half-typed number never gets requested.
        """
        value = self.normalize(value)
        self.bus_number = value
        entry = self._coordinator.entry
        if entry.data.get(CONF_FIELD_TRIP_BUS_NUMBER) != value:
            self._coordinator.hass.config_entries.async_update_entry(
                entry, data={**entry.data, CONF_FIELD_TRIP_BUS_NUMBER: value}
            )
        self._notify()

    # -- start / stop -----------------------------------------------------------

    def group_name(self, bus_number: str) -> str:
        prefix = self._coordinator.group_prefix
        if not prefix:
            raise HomeAssistantError(
                "Stopfinder has not returned a student schedule yet, so the "
                "district identifiers needed to look up a bus are unknown"
            )
        return f"{prefix}_{bus_number}"

    async def async_start(self, now: datetime | None = None) -> None:
        """Start (or restart, on a new number) polling the entered bus."""
        bus = self.normalize(self.bus_number)
        if not bus:
            raise HomeAssistantError("Enter a field trip bus number first")
        self.group_name(bus)  # fail now, not on the first tick

        now = now or datetime.now(timezone.utc)
        if self.active and bus == self._tracking_bus:
            # Pressing Start again extends the auto-stop rather than resetting
            # the position we already have.
            self._arm_auto_stop(now)
            self._notify()
            return

        self._cancel_timers()
        self.active = True
        self._tracking_bus = bus
        self.fix = None  # a different bus's position is the wrong vehicle
        self.started_at = now
        self.stop_reason = None
        self._start_poll_timer()
        self._arm_auto_stop(now)
        _LOGGER.info("Field trip tracking started for bus %s", bus)
        self._notify()
        await self._async_poll(now)

    def stop(self, reason: str = "stopped") -> None:
        if not self.active:
            return
        self._cancel_timers()
        _LOGGER.info("Field trip tracking stopped for bus %s (%s)", self._tracking_bus, reason)
        self.active = False
        self.stops_at = None
        self.stop_reason = reason
        self._notify()

    def async_shutdown(self) -> None:
        self._cancel_timers()
        self.active = False

    def async_apply_options(self) -> None:
        """Pick up a changed poll interval while tracking."""
        if not self.active or self._poll_interval == self._coordinator.gps_poll_interval:
            return
        if self._unsub_poll is not None:
            self._unsub_poll()
            self._unsub_poll = None
        self._start_poll_timer()

    def _start_poll_timer(self) -> None:
        self._poll_interval = self._coordinator.gps_poll_interval
        self._unsub_poll = async_track_time_interval(
            self._coordinator.hass, self._async_poll, self._poll_interval
        )

    def _arm_auto_stop(self, now: datetime) -> None:
        if self._unsub_auto_stop is not None:
            self._unsub_auto_stop()
        delay = self.auto_stop
        self.stops_at = now + delay

        @callback
        def _auto_stop(_now) -> None:
            self._unsub_auto_stop = None
            self.stop("auto_stop")

        self._unsub_auto_stop = async_call_later(
            self._coordinator.hass, delay.total_seconds(), _auto_stop
        )

    def _cancel_timers(self) -> None:
        if self._unsub_poll is not None:
            self._unsub_poll()
            self._unsub_poll = None
        self._poll_interval = None
        if self._unsub_auto_stop is not None:
            self._unsub_auto_stop()
            self._unsub_auto_stop = None

    # -- polling ----------------------------------------------------------------

    async def _async_poll(self, now: datetime | None = None) -> None:
        if not self.active:
            return
        coordinator = self._coordinator
        if coordinator.auth_failed:
            return
        bus = self._tracking_bus
        try:
            group = self.group_name(bus)
            await coordinator._ensure_token()
            fix = await coordinator._fetch_gps(group)
        except ConfigEntryAuthFailed:
            coordinator._handle_auth_failure()
            self.stop("auth_failed")
            return
        except HomeAssistantError as err:
            _LOGGER.debug("Field trip poll skipped: %s", err)
            return
        if not self.active or bus != self._tracking_bus:
            return  # stopped or restarted while the request was in flight
        self.last_polled_at = datetime.now(timezone.utc)
        if fix is not None:
            self.fix = fix
        self._notify()
