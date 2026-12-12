"""Towngas Lierda BLE protocol encoder and decoder."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass(frozen=True)
class TowngasReading:
    """Decoded reading and status flags from a Towngas BLE meter."""

    msid: str
    reading: float
    reading_str: str
    meter_time_naive: Optional[datetime]
    battery_low: bool
    critical_battery: bool
    tamper: bool
    leak_alert: bool
    valve_fault: bool
    valve_state: Optional[int]
    raw_hex: str


def reverse_byte_pairs(hex_str: str) -> str:
    """Reverse 2-character hex pairs (little-endian BCD ordering)."""
    if len(hex_str) % 2 != 0:
        hex_str = "0" + hex_str
    pairs = [hex_str[i : i + 2] for i in range(0, len(hex_str), 2)]
    pairs.reverse()
    return "".join(pairs)


def build_read_command(msid: str) -> bytes:
    """Build the 12-byte read request frame for a given MSID."""
    clean_msid = msid.strip()
    if not clean_msid.isdigit() or len(clean_msid) != 10:
        raise ValueError(f"Expected 10-digit numeric MSID, got: {msid!r}")

    control_byte = 0x27 if clean_msid.startswith("3362") else 0x02
    reversed_msid = reverse_byte_pairs(clean_msid)
    frame_prefix = bytes.fromhex(f"6830{reversed_msid}{control_byte:02X}0100")
    checksum = sum(frame_prefix) & 0xFF
    return frame_prefix + bytes([checksum, 0x16])


def is_complete_frame(buf: bytes | bytearray) -> bool:
    """Return True when buffer contains a complete 0x68 ... 0x16 frame."""
    if len(buf) < 11 or buf[0] != 0x68:
        return False
    expected_len = 11 + buf[8]
    return len(buf) >= expected_len and buf[expected_len - 1] == 0x16


def _parse_meter_time(bcd_yymmddhhmm: str) -> Optional[datetime]:
    """Parse YYMMDDHHmm BCD timestamp into a naive datetime."""
    try:
        return datetime.strptime(bcd_yymmddhhmm, "%y%m%d%H%M")
    except ValueError:
        return None


def _parse_bcd_reading(reading_bytes: bytes) -> tuple[float, str]:
    """Decode 4-byte little-endian BCD reading into float and xxxx.xx string."""
    reading_hex = reverse_byte_pairs(reading_bytes.hex())
    reading_str = f"{reading_hex[2:6]}.{reading_hex[-2:]}"
    return float(reading_str), reading_str


def parse_meter_response(msid: str, raw: bytes) -> TowngasReading:
    """Validate and decode a complete response frame from the gas meter."""
    if len(raw) < 11 or raw[0] != 0x68:
        raise ValueError(f"Invalid frame header: {raw.hex(' ')}")

    expected_len = 11 + raw[8]
    if len(raw) < expected_len:
        raise ValueError(f"Incomplete frame ({len(raw)} < {expected_len}): {raw.hex(' ')}")

    frame = raw[:expected_len]
    if frame[-1] != 0x16:
        raise ValueError(f"Invalid frame tail: {frame.hex(' ')}")

    expected_cs = sum(frame[:-2]) & 0xFF
    if frame[-2] != expected_cs:
        raise ValueError(
            f"Checksum mismatch (got 0x{frame[-2]:02X}, expected 0x{expected_cs:02X})"
        )

    clean_msid = msid.strip()
    if clean_msid.startswith("3362"):
        payload = frame[10:]
        if len(payload) < 11:
            raise ValueError(f"Valve response payload too short: {frame.hex(' ')}")
        reading, reading_str = _parse_bcd_reading(payload[0:4])
        meter_time = _parse_meter_time(reverse_byte_pairs(payload[4:9].hex()))
        status_hex = reverse_byte_pairs(payload[9:11].hex())
        bits = f"{int(status_hex, 16):016b}"
        return TowngasReading(
            msid=clean_msid,
            reading=reading,
            reading_str=reading_str,
            meter_time_naive=meter_time,
            battery_low=bits[13] == "1",
            critical_battery=bits[11] == "1",
            tamper=bits[10] == "1",
            leak_alert=any(bits[idx] == "1" for idx in (8, 9, 12, 14)),
            valve_fault=any(bits[idx] == "1" for idx in (6, 7)),
            valve_state=int(bits[15]),
            raw_hex=frame.hex(" ").upper(),
        )

    if len(frame) < 22:
        raise ValueError(f"Standard response too short: {frame.hex(' ')}")

    reading, reading_str = _parse_bcd_reading(frame[10:14])
    meter_time = _parse_meter_time(reverse_byte_pairs(frame[14:19].hex()))
    status_byte = frame[-3]
    return TowngasReading(
        msid=clean_msid,
        reading=reading,
        reading_str=reading_str,
        meter_time_naive=meter_time,
        battery_low=bool(status_byte & 0x04),
        critical_battery=False,
        tamper=bool(status_byte & 0x20),
        leak_alert=False,
        valve_fault=False,
        valve_state=None,
        raw_hex=frame.hex(" ").upper(),
    )
