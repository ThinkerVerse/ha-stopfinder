"""Start / Stop buttons for field trip tracking."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import StopfinderCoordinator
from .field_trip_entity import FieldTripEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: StopfinderCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities(
        [FieldTripStartButton(coordinator), FieldTripStopButton(coordinator)]
    )


class FieldTripStartButton(FieldTripEntity, ButtonEntity):
    """Begin polling the entered bus number (pressing again extends auto-stop)."""

    _attr_name = "Start tracking"
    _attr_icon = "mdi:play"

    def __init__(self, coordinator: StopfinderCoordinator) -> None:
        super().__init__(coordinator, "start")

    async def async_press(self) -> None:
        await self.tracker.async_start()


class FieldTripStopButton(FieldTripEntity, ButtonEntity):
    """Stop polling; no further requests are made for the field trip bus."""

    _attr_name = "Stop tracking"
    _attr_icon = "mdi:stop"

    def __init__(self, coordinator: StopfinderCoordinator) -> None:
        super().__init__(coordinator, "stop")

    async def async_press(self) -> None:
        self.tracker.stop("stopped")
