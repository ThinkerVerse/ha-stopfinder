"""Delayed start: move today's to-school trips when the district runs late."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_SUBSCRIBER_ID, DELAYED_START_OPTIONS, DOMAIN
from .coordinator import StopfinderCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator: StopfinderCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([DelayedStartSelect(coordinator)])


class DelayedStartSelect(CoordinatorEntity[StopfinderCoordinator], SelectEntity):
    """How late today's morning buses run. Resets to none at midnight.

    A snow delay is not always in the schedule the integration reads, so
    without this the tracker watches the normal window and misses the bus.
    Set it by hand or from an automation (select.select_option).
    """

    _attr_has_entity_name = True
    _attr_translation_key = "delayed_start"
    _attr_icon = "mdi:clock-alert-outline"
    _attr_options = list(DELAYED_START_OPTIONS)

    def __init__(self, coordinator: StopfinderCoordinator) -> None:
        super().__init__(coordinator)
        subscriber_id = coordinator.entry.data.get(CONF_SUBSCRIBER_ID, "account")
        self._account_id = str(subscriber_id)
        self._attr_unique_id = f"{DOMAIN}_account_{subscriber_id}_delayed_start"

    @property
    def device_info(self) -> DeviceInfo:
        # The same account device the announcement sensors live on: a delay
        # applies to every student on the account.
        district = self.coordinator.district
        return DeviceInfo(
            identifiers={(DOMAIN, f"account_{self._account_id}")},
            name=f"Stopfinder ({district})" if district else "Stopfinder",
            manufacturer="Transfinder",
            model="Stopfinder",
        )

    @property
    def current_option(self) -> str:
        minutes = str(self.coordinator.delayed_start_minutes)
        # A value written by an older or hand-edited entry still shows.
        return minutes if minutes in DELAYED_START_OPTIONS else "0"

    async def async_select_option(self, option: str) -> None:
        await self.coordinator.async_set_delayed_start(int(option))
