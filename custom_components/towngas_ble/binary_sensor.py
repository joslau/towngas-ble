"""Binary sensor entities for Towngas BLE Meter alerts."""

from __future__ import annotations

from typing import Callable, Optional

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN
from .coordinator import TowngasBLECoordinator
from .entity import TowngasEntity
from .protocol import TowngasReading


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Towngas BLE binary sensors."""
    coordinator: TowngasBLECoordinator = hass.data[DOMAIN][entry.entry_id]
    entities: list[BinarySensorEntity] = [
        TowngasAlertBinarySensor(
            coordinator,
            key="battery_low",
            device_class=BinarySensorDeviceClass.BATTERY,
            value_fn=lambda data: data.battery_low or data.critical_battery,
        ),
        TowngasAlertBinarySensor(
            coordinator,
            key="tamper",
            device_class=BinarySensorDeviceClass.TAMPER,
            value_fn=lambda data: data.tamper,
        ),
    ]
    if coordinator.msid.startswith("3362"):
        entities.extend(
            [
                TowngasAlertBinarySensor(
                    coordinator,
                    key="leak_alert",
                    device_class=BinarySensorDeviceClass.PROBLEM,
                    value_fn=lambda data: data.leak_alert,
                ),
                TowngasAlertBinarySensor(
                    coordinator,
                    key="valve_fault",
                    device_class=BinarySensorDeviceClass.PROBLEM,
                    value_fn=lambda data: data.valve_fault,
                ),
            ]
        )
    async_add_entities(entities)


class TowngasAlertBinarySensor(TowngasEntity, BinarySensorEntity):
    """Binary sensor representing a meter status/alert flag."""

    def __init__(
        self,
        coordinator: TowngasBLECoordinator,
        key: str,
        device_class: BinarySensorDeviceClass,
        value_fn: Callable[[TowngasReading], bool],
    ) -> None:
        super().__init__(coordinator, key)
        self._attr_translation_key = key
        self._attr_device_class = device_class
        self._value_fn = value_fn

    @property
    def is_on(self) -> Optional[bool]:
        if self.coordinator.data is None:
            return None
        return self._value_fn(self.coordinator.data)
