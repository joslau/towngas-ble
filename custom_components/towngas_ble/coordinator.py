"""Coordinator for polling the Towngas BLE Meter."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import logging
from typing import Optional

from bleak import BleakClient
from bleak.backends.device import BLEDevice
from bleak_retry_connector import establish_connection
from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import (
    CONF_MSID,
    CONF_POLL_INTERVAL_HOURS,
    DEFAULT_POLL_INTERVAL_HOURS,
    DOMAIN,
    NOTIFY_CHAR_UUID,
    WRITE_CHAR_UUID,
)
from .protocol import (
    TowngasReading,
    build_read_command,
    is_complete_frame,
    parse_meter_response,
)

_LOGGER = logging.getLogger(__name__)


class TowngasBLECoordinator(DataUpdateCoordinator[TowngasReading]):
    """Coordinate scheduled and on-demand BLE reads from the Towngas meter."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self.entry = entry
        self.msid: str = entry.data[CONF_MSID]
        self._address: Optional[str] = entry.data.get("address")
        self.last_poll_utc: Optional[datetime] = None

        poll_hours = int(
            entry.options.get(
                CONF_POLL_INTERVAL_HOURS,
                entry.data.get(CONF_POLL_INTERVAL_HOURS, DEFAULT_POLL_INTERVAL_HOURS),
            )
        )
        update_interval = timedelta(hours=poll_hours) if poll_hours > 0 else None

        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{self.msid}",
            update_interval=update_interval,
        )

    def _resolve_ble_device(self) -> Optional[BLEDevice]:
        """Resolve connectable BLEDevice from cached address or HA BT discovery."""
        if self._address:
            dev = bluetooth.async_ble_device_from_address(
                self.hass, self._address, connectable=True
            )
            if dev is not None:
                return dev

        target_name = f"MSID={self.msid}"
        for info in bluetooth.async_discovered_service_info(
            self.hass, connectable=True
        ):
            name = info.name or ""
            if "clone" in name.lower():
                continue
            if name == target_name or self.msid in name:
                self._address = info.address
                return bluetooth.async_ble_device_from_address(
                    self.hass, info.address, connectable=True
                )

        return None

    async def _async_update_data(self) -> TowngasReading:
        """Connect over BLE, send read command, and parse response."""
        ble_device = self._resolve_ble_device()
        if ble_device is None:
            raise UpdateFailed(
                f"Towngas meter MSID={self.msid} is not currently visible via Bluetooth"
            )

        command = build_read_command(self.msid)
        rx_buf = bytearray()
        frame_done = asyncio.Event()

        def on_notify(_sender: object, data: bytearray) -> None:
            rx_buf.extend(data)
            if is_complete_frame(rx_buf):
                frame_done.set()

        client: Optional[BleakClient] = None
        try:
            client = await establish_connection(
                BleakClient,
                ble_device,
                f"MSID={self.msid}",
                max_attempts=3,
            )
            await client.start_notify(NOTIFY_CHAR_UUID, on_notify)
            await asyncio.sleep(0.3)

            try:
                await client.write_gatt_char(WRITE_CHAR_UUID, command, response=True)
            except Exception:
                await client.write_gatt_char(WRITE_CHAR_UUID, command, response=False)

            await asyncio.wait_for(frame_done.wait(), timeout=12.0)
            reading = parse_meter_response(self.msid, bytes(rx_buf))
            self.last_poll_utc = dt_util.utcnow()
            return reading
        except asyncio.TimeoutError as err:
            raise UpdateFailed(
                f"Timed out waiting for BLE response from MSID={self.msid} "
                f"(received {len(rx_buf)} bytes)"
            ) from err
        except Exception as err:
            raise UpdateFailed(
                f"Failed to read Towngas meter MSID={self.msid}: {err}"
            ) from err
        finally:
            if client is not None and client.is_connected:
                try:
                    await client.stop_notify(NOTIFY_CHAR_UUID)
                except Exception:
                    pass
                try:
                    await client.disconnect()
                except Exception:
                    pass
