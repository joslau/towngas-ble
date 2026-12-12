"""Button entity to trigger an immediate BLE gas meter read."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import TowngasBLECoordinator
from .entity import TowngasEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Towngas BLE button."""
    coordinator: TowngasBLECoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([TowngasReadNowButton(coordinator)])


class TowngasReadNowButton(TowngasEntity, ButtonEntity):
    """Button to immediately poll the gas meter via BLE."""

    _attr_translation_key = "read_now"

    def __init__(self, coordinator: TowngasBLECoordinator) -> None:
        super().__init__(coordinator, "read_now")

    async def async_press(self) -> None:
        """Trigger a refresh."""
        await self.coordinator.async_request_manual_read()

    @property
    def available(self) -> bool:
        """Allow queuing the first read before a meter has ever replied."""
        return not self.coordinator._stopped
