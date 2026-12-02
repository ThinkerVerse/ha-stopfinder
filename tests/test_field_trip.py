"""On-demand field trip tracking: nothing is requested until Start, nor after Stop."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import HomeAssistantError

from sf.const import CONF_FIELD_TRIP_BUS_NUMBER, CONF_GROUP_PREFIX, CONF_SUBSCRIBER_ID
from sf.coordinator import RiderState, StopfinderCoordinator

from test_polling_gates import CLOSED_TRIP, NOW, RIDER_ID, _CountingApi, _FakeHass, _schedule


class _RecordingApi(_CountingApi):
    def __init__(self) -> None:
        super().__init__()
        self.groups: list[str] = []

    async def fetch_gps(self, group):
        self.groups.append(group)
        return await super().fetch_gps(group)


def _coordinator(*, data: dict | None = None, roster: bool = True):
    entry = ConfigEntry(data={CONF_SUBSCRIBER_ID: 1, **(data or {})})
    coordinator = StopfinderCoordinator(hass=_FakeHass(), entry=entry)
    coordinator.api = _RecordingApi()
    coordinator.data = (
        {RIDER_ID: RiderState(schedule=_schedule(CLOSED_TRIP))} if roster else {}
    )

    async def _no_auth_needed() -> None:
        return None

    coordinator._ensure_token = _no_auth_needed
    return coordinator


def test_nothing_is_requested_before_start() -> None:
    coordinator = _coordinator()
    coordinator.field_trip.set_bus_number("512")

    asyncio.run(coordinator.field_trip._async_poll(NOW))

    assert coordinator.api.calls == []
    assert coordinator.field_trip.status() == "stopped"


def test_start_polls_the_entered_bus_in_the_district_group() -> None:
    coordinator = _coordinator()
    tracker = coordinator.field_trip
    tracker.set_bus_number(" 512 ")

    asyncio.run(tracker.async_start(NOW))

    # client_id 577, data_source_id 45 come from the student's roster entry
    assert coordinator.api.groups == ["577_45_512"]
    assert tracker.active
    assert tracker.fix is not None
    assert tracker.stops_at == NOW + timedelta(hours=10)


def test_stop_ends_polling() -> None:
    coordinator = _coordinator()
    tracker = coordinator.field_trip
    tracker.set_bus_number("512")
    asyncio.run(tracker.async_start(NOW))

    tracker.stop()
    asyncio.run(tracker._async_poll(NOW))

    assert coordinator.api.groups == ["577_45_512"]
    assert tracker.status() == "stopped"
    assert tracker.tracking_bus == ""


def test_editing_the_number_does_not_retarget_until_start() -> None:
    coordinator = _coordinator()
    tracker = coordinator.field_trip
    tracker.set_bus_number("512")
    asyncio.run(tracker.async_start(NOW))

    tracker.set_bus_number("51")  # half-typed
    asyncio.run(tracker._async_poll(NOW))
    assert coordinator.api.groups == ["577_45_512", "577_45_512"]

    asyncio.run(tracker.async_start(NOW))
    assert coordinator.api.groups[-1] == "577_45_51"


def test_start_without_a_number_is_refused() -> None:
    coordinator = _coordinator()
    with pytest.raises(HomeAssistantError):
        asyncio.run(coordinator.field_trip.async_start(NOW))
    assert coordinator.api.calls == []


def test_odd_input_is_refused() -> None:
    coordinator = _coordinator()
    with pytest.raises(HomeAssistantError):
        coordinator.field_trip.set_bus_number("512&groupName=x")


def test_bus_number_is_remembered_on_the_entry() -> None:
    coordinator = _coordinator()
    coordinator.field_trip.set_bus_number("512")
    assert coordinator.entry.data[CONF_FIELD_TRIP_BUS_NUMBER] == "512"

    again = _coordinator(data=dict(coordinator.entry.data))
    assert again.field_trip.bus_number == "512"
    assert not again.field_trip.active


def test_persisted_prefix_is_used_when_todays_roster_is_empty() -> None:
    coordinator = _coordinator(data={CONF_GROUP_PREFIX: "577_45"}, roster=False)
    tracker = coordinator.field_trip
    tracker.set_bus_number("512")

    asyncio.run(tracker.async_start(NOW))

    assert coordinator.api.groups == ["577_45_512"]


def test_no_prefix_at_all_is_refused() -> None:
    coordinator = _coordinator(roster=False)
    coordinator.field_trip.set_bus_number("512")
    with pytest.raises(HomeAssistantError):
        asyncio.run(coordinator.field_trip.async_start(NOW))
    assert coordinator.api.calls == []


def test_roster_refresh_persists_the_prefix() -> None:
    coordinator = _coordinator()
    coordinator.api.roster = [_schedule(CLOSED_TRIP)]

    asyncio.run(coordinator._refresh_schedule(NOW))

    assert coordinator.entry.data[CONF_GROUP_PREFIX] == "577_45"
