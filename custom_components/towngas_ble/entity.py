"""Base entity for Towngas BLE Meter."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import TowngasBLECoordinator


class TowngasEntity(CoordinatorEntity[TowngasBLECoordinator]):
    """Shared base entity grouping all meter entities under one HA device."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: TowngasBLECoordinator, key: str) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.msid}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, coordinator.msid)},
            name=f"Towngas Meter {coordinator.msid}",
            manufacturer="Lierda / Towngas",
            model="Smart Gas Meter Reader (BLE)",
            serial_number=coordinator.msid,
        )
