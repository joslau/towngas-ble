"""Sensor entities for Towngas BLE Meter."""

from __future__ import annotations

from datetime import datetime
from typing import Optional

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import CONF_UNIT, DEFAULT_UNIT, DOMAIN
from .coordinator import TowngasBLECoordinator
from .entity import TowngasEntity


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Towngas BLE Meter sensors."""
    coordinator: TowngasBLECoordinator = hass.data[DOMAIN][entry.entry_id]
    unit = entry.options.get(CONF_UNIT, entry.data.get(CONF_UNIT, DEFAULT_UNIT))

    async_add_entities(
        [
            TowngasReadingSensor(coordinator, unit),
            TowngasMeterTimeSensor(coordinator),
            TowngasLastPollSensor(coordinator),
        ]
    )


class TowngasReadingSensor(TowngasEntity, SensorEntity):
    """Cumulative gas reading sensor compatible with Energy Dashboard."""

    _attr_translation_key = "gas_reading"
    _attr_device_class = SensorDeviceClass.GAS
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_suggested_display_precision = 2

    def __init__(self, coordinator: TowngasBLECoordinator, unit: str) -> None:
        super().__init__(coordinator, "gas_reading")
        self._attr_native_unit_of_measurement = unit

    @property
    def native_value(self) -> Optional[float]:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.reading


class TowngasMeterTimeSensor(TowngasEntity, SensorEntity):
    """Internal clock reported by the gas meter."""

    _attr_translation_key = "meter_time"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: TowngasBLECoordinator) -> None:
        super().__init__(coordinator, "meter_time")

    @property
    def native_value(self) -> Optional[datetime]:
        if (
            self.coordinator.data is None
            or self.coordinator.data.meter_time_naive is None
        ):
            return None
        tz = dt_util.get_default_time_zone()
        return self.coordinator.data.meter_time_naive.replace(tzinfo=tz)


class TowngasLastPollSensor(TowngasEntity, SensorEntity):
    """Timestamp of the last successful BLE poll."""

    _attr_translation_key = "last_poll"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: TowngasBLECoordinator) -> None:
        super().__init__(coordinator, "last_poll")

    @property
    def native_value(self) -> Optional[datetime]:
        return self.coordinator.last_poll_utc
