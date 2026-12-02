"""Shared base for the field trip entities: one device, one tracker object."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .const import DOMAIN
from .coordinator import StopfinderCoordinator
from .field_trip import FieldTripTracker


class FieldTripEntity(Entity):
    """Lives on the "Field trip bus" device and redraws when the tracker changes."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, coordinator: StopfinderCoordinator, key: str) -> None:
        self.coordinator = coordinator
        self._entry_id = coordinator.entry.entry_id
        self._attr_unique_id = f"{DOMAIN}_{self._entry_id}_field_trip_{key}"

    @property
    def tracker(self) -> FieldTripTracker:
        return self.coordinator.field_trip

    @property
    def device_info(self) -> DeviceInfo:
        return DeviceInfo(
            identifiers={(DOMAIN, f"field_trip_{self._entry_id}")},
            name="Field trip bus",
            manufacturer="Transfinder",
            model="Stopfinder (on demand)",
        )

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            self.tracker.async_add_listener(self.async_write_ha_state)
        )
