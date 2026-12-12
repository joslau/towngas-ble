"""Read the meter on fresh advertisements, subject to a success interval."""
from __future__ import annotations

import asyncio
from dataclasses import asdict
from datetime import datetime
import logging
from time import monotonic

from bleak import BleakClient
from homeassistant.components import bluetooth
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util
from bleak_retry_connector import establish_connection

from .const import (CONF_MSID, CONF_POLL_INTERVAL_HOURS,
                    DEFAULT_POLL_INTERVAL_HOURS, DOMAIN,
                    NOTIFY_CHAR_UUID, WRITE_CHAR_UUID)
from .protocol import TowngasReading, build_read_command, is_complete_frame, parse_meter_response

_LOGGER = logging.getLogger(__name__)
ADVERTISEMENT_MAX_AGE = 30
FAILURE_COOLDOWN = 60


class TowngasBLECoordinator(DataUpdateCoordinator[TowngasReading]):
    """Stay subscribed even before the first successful BLE read."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(hass, _LOGGER, name=DOMAIN, config_entry=entry,
                         update_interval=None)
        self.entry = entry
        self.msid = entry.data[CONF_MSID]
        self._address = entry.data.get("address")
        self._interval_seconds = int(entry.options.get(
            CONF_POLL_INTERVAL_HOURS,
            entry.data.get(CONF_POLL_INTERVAL_HOURS, DEFAULT_POLL_INTERVAL_HOURS),
        )) * 3600
        self.last_poll_utc: datetime | None = None
        self.last_update_success = False
        self._manual_pending = False
        self._next_attempt = 0.0
        self._task: asyncio.Task | None = None
        self._stopped = True
        self._unsubscribe_discovery = None
        self._unsubscribe_address = None
        self._watched_address = None
        self._store = Store(hass, 1, f"{DOMAIN}.{entry.entry_id}.last_reading")

    async def async_restore(self) -> None:
        """Keep the successful reading and throttle across reloads/restarts."""
        saved = await self._store.async_load()
        if not saved:
            return
        try:
            stamp = dt_util.parse_datetime(saved["last_poll_utc"])
            if stamp is None or stamp.tzinfo is None:
                raise ValueError("Invalid stored timestamp")
            values = dict(saved["reading"])
            values["msid"] = self.msid
            values["raw_hex"] = ""
            if values.get("meter_time_naive"):
                values["meter_time_naive"] = datetime.fromisoformat(values["meter_time_naive"])
            reading = TowngasReading(**values)
        except (KeyError, TypeError, ValueError):
            _LOGGER.warning("Ignoring invalid saved meter reading")
            return
        self.last_poll_utc = dt_util.as_utc(stamp)
        self.async_set_updated_data(reading)

    @callback
    def async_start(self) -> None:
        self._stopped = False
        self._unsubscribe_discovery = bluetooth.async_register_callback(
            self.hass, self._on_discovery,
            {"local_name": f"MSID={self.msid}", "connectable": True},
            bluetooth.BluetoothScanningMode.ACTIVE,
        )
        # Capture unchanged broadcasts too; the name callback suppresses duplicates.
        if not self._address:
            for info in bluetooth.async_discovered_service_info(self.hass, connectable=True):
                if (info.name or "").strip() == f"MSID={self.msid}":
                    self._address = info.address
                    break
        if self._address:
            self._watch_address()
            self._consider_cached_advertisement()
        self.async_update_listeners()
        _LOGGER.debug("Continuous advertisement listener started; automatic interval=%ds", self._interval_seconds)

    @callback
    def _watch_address(self) -> None:
        if self._watched_address == self._address:
            return
        if self._unsubscribe_address:
            self._unsubscribe_address()
        self._watched_address = self._address
        self._unsubscribe_address = bluetooth.async_register_advertisement_callback(
            self.hass, self._on_advertisement, self._address,
        )

    @callback
    def _on_discovery(self, info, change) -> None:
        if self._stopped:
            return
        self._address = info.address
        self._watch_address()
        self._on_advertisement(info)

    def _automatic_due(self) -> bool:
        if self._interval_seconds <= 0:
            return False
        return (self.last_poll_utc is None or
                (dt_util.utcnow() - self.last_poll_utc).total_seconds() >= self._interval_seconds)

    @callback
    def _consider_cached_advertisement(self) -> None:
        if self._address:
            info = bluetooth.async_last_service_info(self.hass, self._address, connectable=True)
            if info is not None:
                self._on_advertisement(info)

    @callback
    def _on_advertisement(self, info) -> None:
        if (self._stopped or info.address != self._address or not info.connectable
                or not 0 <= monotonic() - info.time <= ADVERTISEMENT_MAX_AGE):
            return
        if self._task is not None and not self._task.done():
            return
        if monotonic() < self._next_attempt:
            return
        if not self._manual_pending and not self._automatic_due():
            return
        if not bluetooth.async_address_present(self.hass, info.address, connectable=True):
            return
        device = bluetooth.async_ble_device_from_address(self.hass, info.address, connectable=True)
        if device is None:
            return
        _LOGGER.debug("Fresh connectable advertisement: age=%.1fs RSSI=%s; scheduling read",
                      monotonic() - info.time, info.rssi)
        self._task = self.hass.async_create_background_task(
            self._async_read(device), f"{DOMAIN} advertisement read",
        )

    async def async_request_manual_read(self) -> None:
        """Queue one read, bypassing the success interval but not failure cooldown."""
        if self._stopped:
            return
        self._manual_pending = True
        self._consider_cached_advertisement()
        _LOGGER.debug("Manual read requested; waiting for a fresh connectable advertisement if needed")

    async def _async_read(self, device) -> None:
        client = None
        rx_buf = bytearray()
        frame_done = asyncio.Event()
        stage = "connecting"
        started = monotonic()

        def on_notify(_sender, data):
            if len(rx_buf) + len(data) <= 4096:
                rx_buf.extend(data)
                if is_complete_frame(rx_buf):
                    frame_done.set()

        try:
            # Bound connector-internal retries as well as GATT/notify operations.
            async with asyncio.timeout(60):
                _LOGGER.debug("BLE stage: %s", stage)
                client = await establish_connection(
                    BleakClient, device, "Towngas meter", max_attempts=2,
                )
                stage = "subscribing"
                _LOGGER.debug("BLE stage: %s after %.1fs", stage, monotonic() - started)
                await client.start_notify(NOTIFY_CHAR_UUID, on_notify)
                await asyncio.sleep(0.3)
                stage = "writing read command"
                try:
                    await client.write_gatt_char(WRITE_CHAR_UUID, build_read_command(self.msid), response=True)
                except Exception:
                    await client.write_gatt_char(WRITE_CHAR_UUID, build_read_command(self.msid), response=False)
                stage = "waiting for response"
                _LOGGER.debug("BLE stage: %s after %.1fs", stage, monotonic() - started)
                await asyncio.wait_for(frame_done.wait(), timeout=12)
                stage = "parsing response"
                reading = parse_meter_response(self.msid, bytes(rx_buf))
            self.last_poll_utc = dt_util.utcnow()
            self._manual_pending = False
            self.async_set_updated_data(reading)
            _LOGGER.info("Meter read succeeded in %.1fs; automatic reads throttled for %ds",
                         monotonic() - started, self._interval_seconds)
            values = asdict(reading)
            values.pop("raw_hex")
            values.pop("msid")
            if reading.meter_time_naive is not None:
                values["meter_time_naive"] = reading.meter_time_naive.isoformat()
            try:
                await self._store.async_save({"last_poll_utc": self.last_poll_utc.isoformat(), "reading": values})
            except Exception:
                _LOGGER.warning("Reading succeeded but could not persist the restart throttle")
        except asyncio.CancelledError:
            raise
        except Exception as err:
            self._next_attempt = monotonic() + FAILURE_COOLDOWN
            self.async_set_update_error(UpdateFailed(f"Read failed during {stage}: {type(err).__name__}"))
            _LOGGER.warning("BLE read failed during %s (%s); waiting for another advertisement after %ds",
                            stage, type(err).__name__, FAILURE_COOLDOWN)
        finally:
            if client is not None and client.is_connected:
                try:
                    async with asyncio.timeout(10):
                        await client.disconnect()
                except Exception:
                    _LOGGER.debug("Disconnect cleanup did not complete")

    async def async_stop(self) -> None:
        """Remove subscriptions and cancel an outstanding read on unload."""
        self._stopped = True
        if self._unsubscribe_discovery:
            self._unsubscribe_discovery()
            self._unsubscribe_discovery = None
        if self._unsubscribe_address:
            self._unsubscribe_address()
            self._unsubscribe_address = None
        if self._task is not None and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
