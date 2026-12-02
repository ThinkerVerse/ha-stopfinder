"""Text input for the field trip bus number."""

from __future__ import annotations

from homeassistant.components.text import TextEntity, TextMode
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, FIELD_TRIP_BUS_NUMBER_MAX_LENGTH
from .coordinator import StopfinderCoordinator
from .field_trip_entity import FieldTripEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: StopfinderCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([FieldTripBusNumber(coordinator)])


class FieldTripBusNumber(FieldTripEntity, TextEntity):
    """The bus number to follow. Nothing is requested until Start is pressed."""

    _attr_name = "Bus number"
    _attr_icon = "mdi:numeric"
    _attr_mode = TextMode.TEXT
    _attr_native_min = 0
    _attr_native_max = FIELD_TRIP_BUS_NUMBER_MAX_LENGTH

    def __init__(self, coordinator: StopfinderCoordinator) -> None:
        super().__init__(coordinator, "bus_number")

    @property
    def native_value(self) -> str:
        return self.tracker.bus_number

    async def async_set_value(self, value: str) -> None:
        self.tracker.set_bus_number(value)
