"""Exercise coordinator scheduling without requiring an HA installation.

Loads the production class with lightweight dependency stand-ins. These tests
cover scheduling and lifecycle behavior, not real HA or BLE compatibility.
"""
import ast
import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone, timedelta
from pathlib import Path
from time import monotonic
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, AsyncMock

ROOT = Path(__file__).resolve().parents[1]

class BaseCoordinator:
    @classmethod
    def __class_getitem__(cls, _):
        return cls

    def __init__(self, hass, logger, **kwargs):
        self.hass = hass
        self.data = None
        self.last_update_success = True
        self.update_interval = kwargs['update_interval']

    def async_update_listeners(self):
        self.notified = True

    def async_set_updated_data(self, reading):
        self.data = reading
        self.last_update_success = True

    def async_set_update_error(self, error):
        self.last_update_success = False
        self.last_exception = error

@dataclass
class Reading:
    msid: str = '0000000000'
    reading: float = 1.23
    meter_time_naive: datetime | None = None
    raw_hex: str = ''

class ScheduleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.bt = NS(
            async_register_callback=Mock(return_value=Mock()),
            async_register_advertisement_callback=Mock(return_value=Mock()),
            async_discovered_service_info=Mock(return_value=[]),
            async_last_service_info=Mock(return_value=None),
            async_address_present=Mock(return_value=True),
            async_ble_device_from_address=Mock(return_value=object()),
            BluetoothScanningMode=NS(ACTIVE='active'),
        )
        self.store = NS(async_load=AsyncMock(return_value=None), async_save=AsyncMock())
        self.clock = NS(utcnow=lambda:self.now, parse_datetime=datetime.fromisoformat,
                        as_utc=lambda t:t.astimezone(timezone.utc))
        import logging
        self.ns = dict(asyncio=asyncio, datetime=datetime, monotonic=monotonic,
            asdict=__import__('dataclasses').asdict, _LOGGER=logging.getLogger('test'),
            DataUpdateCoordinator=BaseCoordinator, TowngasReading=Reading,
            callback=lambda f:f, bluetooth=self.bt, dt_util=self.clock,
            Store=lambda *a:self.store, UpdateFailed=RuntimeError,
            CONF_MSID='msid', CONF_POLL_INTERVAL_HOURS='poll_interval_hours',
            DEFAULT_POLL_INTERVAL_HOURS=24, DOMAIN='towngas_ble',
            ADVERTISEMENT_MAX_AGE=30, FAILURE_COOLDOWN=60,
            BleakClient=object, NOTIFY_CHAR_UUID='notify', WRITE_CHAR_UUID='write',
            build_read_command=lambda _:b'command', is_complete_frame=lambda _:True,
            parse_meter_response=lambda *_:Reading())
        source=ast.parse((ROOT/'custom_components/towngas_ble/coordinator.py').read_text())
        cls=next(n for n in source.body if isinstance(n,ast.ClassDef))
        module=ast.Module(body=[ast.ImportFrom(module='__future__', names=[ast.alias(name='annotations')],level=0),cls],type_ignores=[])
        exec(compile(ast.fix_missing_locations(module),'production coordinator','exec'),self.ns)
        self.hass=NS(async_create_background_task=lambda coro,name:asyncio.create_task(coro))
        self.entry=NS(data={'msid':'0000000000','address':'test'},options={},entry_id='test')
        self.c=self.ns['TowngasBLECoordinator'](self.hass,self.entry)
        self.info=NS(address='test',name='MSID=0000000000',time=monotonic(),connectable=True,rssi=-50)

    async def asyncTearDown(self):
        await self.c.async_stop()

    async def test_setup_without_meter_keeps_subscriptions_and_no_read(self):
        await self.c.async_restore();self.c.async_start()
        self.assertIsNone(self.c.data);self.assertIsNone(self.c._task)
        self.assertTrue(self.c.notified)
        self.bt.async_register_callback.assert_called_once()
        self.bt.async_register_advertisement_callback.assert_called_once()

    async def test_stale_nonconnectable_and_unreachable_packets_do_not_read(self):
        self.c.async_start()
        for updates in ({'time':monotonic()-307},{'connectable':False},{'address':'other'}):
            self.c._on_advertisement(NS(**{**vars(self.info),**updates}))
        self.bt.async_address_present.return_value=False
        self.c._on_advertisement(self.info)
        self.assertIsNone(self.c._task)

    async def test_fresh_packet_single_flight(self):
        self.c.async_start();self.c._async_read=AsyncMock()
        # Keep the task pending until both duplicate events have arrived.
        self.c._on_advertisement(self.info);task=self.c._task
        self.c._on_advertisement(self.info);self.assertIs(self.c._task,task)
        await task;self.c._async_read.assert_awaited_once()

    async def test_success_interval_and_zero_manual_mode(self):
        self.c.async_start();self.c.last_poll_utc=self.now
        self.c._on_advertisement(self.info);self.assertIsNone(self.c._task)
        self.now+=timedelta(hours=24);self.assertTrue(self.c._automatic_due())
        self.c._interval_seconds=0;self.c.last_poll_utc=None
        self.assertFalse(self.c._automatic_due())
        self.c._async_read=AsyncMock();self.bt.async_last_service_info.return_value=self.info
        await self.c.async_request_manual_read();await self.c._task
        self.c._async_read.assert_awaited_once()

    async def test_failed_read_waits_for_later_packet_and_cooldown(self):
        self.ns['establish_connection']=AsyncMock(side_effect=RuntimeError('failure'))
        self.c.async_start();self.c._on_advertisement(self.info);await self.c._task
        self.assertFalse(self.c.last_update_success)
        self.assertIsNone(self.c.last_poll_utc)
        task=self.c._task;self.c._on_advertisement(self.info);self.assertIs(task,self.c._task)
        self.c._next_attempt=0;self.c._on_advertisement(self.info)
        self.assertIsNot(task,self.c._task);await self.c._task

    async def test_success_persists_and_restores_interval_without_raw_packet(self):
        client=NS(is_connected=True,start_notify=AsyncMock(),write_gatt_char=AsyncMock(),disconnect=AsyncMock())
        async def notify(_,cb):cb(None,bytearray(b'reply'))
        client.start_notify.side_effect=notify
        self.ns['establish_connection']=AsyncMock(return_value=client)
        self.c.async_start();self.c._on_advertisement(self.info);await self.c._task
        self.assertTrue(self.c.last_update_success);self.assertFalse(self.c._automatic_due())
        saved=self.store.async_save.call_args.args[0]
        self.assertNotIn('raw_hex',saved['reading']);self.assertNotIn('msid',saved['reading'])
        self.store.async_load.return_value=saved
        restored=self.ns['TowngasBLECoordinator'](self.hass,self.entry)
        await restored.async_restore()
        self.assertEqual(restored.data.reading,1.23);self.assertFalse(restored._automatic_due())
        client.disconnect.assert_awaited_once()

    async def test_unload_cancels_inflight_and_unsubscribes(self):
        self.c.async_start()
        self.c._task=asyncio.create_task(asyncio.sleep(100))
        unsub1=self.c._unsubscribe_discovery;unsub2=self.c._unsubscribe_address
        await self.c.async_stop()
        self.assertTrue(self.c._task.cancelled());unsub1.assert_called_once();unsub2.assert_called_once()
        self.c._on_advertisement(self.info);self.assertTrue(self.c._task.cancelled())

if __name__=='__main__':unittest.main()
