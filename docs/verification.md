# Verification status

English | [繁體中文](verification.zh-TW.md) · [← README](../README.md)

Verified on **a single M10+ unit, firmware 26, Linux with BlueZ**.

## Confirmed on real hardware

- Live readings: PM2.5, temperature, humidity, AQI, CO₂, TVOC, battery bars
- Device settings (`--params`): battery, display unit, display page, log interval,
  firmware
- One history record, at the 18-byte layout the device reported
- The advertisement carries no sensor data, so a connection is required
- `0xE1` pushes arrive with nothing written, so the `[0x01, 0x01]` nudge is not
  required. The interval is not fixed: 30 s with pushes skipped, 10 to 20 s elsewhere
- Bytes 34–45 of a reading frame are the `0x84` params block at +20, which identifies
  36–37, 40–41, 43 and 44–45
- Byte 42, and params byte 22 with it, is the display page: `1` PM2.5, `2` AQI,
  `3` CO₂, `4` TVOC, `5` cycling through those four unattended
- The second vendor service `…1912` reads one `00` byte and holds no history
- Plugging in USB at a full battery changed no byte

## Implemented but not observed on hardware

Implemented from the byte layout, but not produced by the test unit; covered only
by synthetic tests that splice bytes into a captured frame:

- Sub-zero temperatures, and AQI above 255
- Fahrenheit display mode (the test unit was set to Celsius)
- Battery gauges other than 4/4
- A display-page code outside 1 to 5, which decodes as `unknown`
- A non-zero log interval, meaning `--history` with an actual backlog
- **Multi-chunk history paging.** The test unit held only one record, so the loop
  that walks several chunks has not run against real hardware.

## Not investigated

- Byte 39 (`alarm_mode`): two sources disagree on its width and meaning, so the
  raw byte is reported without interpretation
- Byte 38, the one byte where a reading frame and the params reply disagree
- Whether anything reports charging below a full battery. At 4/4, plugging in
  changed nothing
- Whether downloading history advances a cursor on the device
- The C1+ and S1+, which encode humidity differently
- Other firmware versions, and Windows or macOS

[protocol.md](protocol.md) documents the unresolved fields in more detail.
