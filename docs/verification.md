# Verification status

English | [繁體中文](verification.zh-TW.md) · [← README](../README.md)

Verified on **a single M10+ unit, firmware 26, Linux with BlueZ**.

## Confirmed on real hardware

- Live readings: PM2.5, temperature, humidity, AQI, CO₂, TVOC, battery bars
- Device settings (`--params`): battery, display unit, log interval, firmware
- One history record, at the 18-byte layout the device reported
- The advertisement carries no sensor data, so a connection is required

## Implemented but not observed on hardware

Implemented from the byte layout, but not produced by the test unit; covered only
by synthetic tests that splice bytes into a captured frame:

- Sub-zero temperatures, and AQI above 255
- Fahrenheit display mode (the test unit was set to Celsius)
- Battery gauges other than 4/4
- A non-zero log interval, meaning `--history` with an actual backlog
- **Multi-chunk history paging.** The test unit held only one record, so the loop
  that walks several chunks has not run against real hardware.

## Not investigated

- Byte 39 (`alarm_mode`): two sources disagree on its width and meaning, so the
  raw byte is reported without interpretation
- Bytes 36–37, 40–41, 42–43 and 44–46
- Whether downloading history advances a cursor on the device
- The C1+ and S1+, which encode humidity differently
- Other firmware versions, and Windows or macOS

[protocol.md](protocol.md) documents the unresolved fields in more detail.
