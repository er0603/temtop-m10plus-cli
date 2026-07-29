# Temtop M10+ BLE Protocol

English | [繁體中文](protocol.zh-TW.md) · [← README](../README.md)

The same protocol is used by the Temtop C1+ and S1+. Field differences are noted
below.

## Transport

| | |
|---|---|
| Service | `00010203-0405-0607-0809-0a0b0c0d1910` |
| Notify | `00010203-0405-0607-0809-0a0b0c0d2b10` |
| Write | `00010203-0405-0607-0809-0a0b0c0d2b11` |

The advertised name is `M10+_<20 decimal digits>`; those digits are the device
GUID, which is echoed in every frame. The advertisement carries no sensor data,
only the name and the ASCII string `M10+` in its manufacturer data, so a GATT
connection is required to read any value.

Once connected, the device pushes a `0xE1` frame every ~10 s without being asked.
The `[0x01, 0x01]` write used by the ESPHome config is optional, not required.

## Frame format

```
request:   5A A5 <len>    <cmd> <guid[10]> <body...> <checksum>
response:  D5 C8 <status> <cmd> <guid[10]> <payload...> <checksum>

len      = len(body) + 11
checksum = sum(frame[2:-1]) & 0xFF
```

The GUID is decimal-encoded, not hex: `"9015..."` becomes bytes `90, 15, ...`
(that is, `0x5A, 0x0F, ...`).

Observed frame lengths: M10+ 47 bytes, C1+ 47, S1+ 46.

Notifications must not be concatenated before decoding. Each notification is one
complete frame, and joining them shifts every offset.

## Commands

| cmd | Purpose |
|---|---|
| `0x80` | Read the current reading |
| `0x84` | Read the device params |
| `0x87` | History metadata |
| `0x88` | History chunk |
| `0xE1` | Realtime push from the device |

Every request in this tool sends a one-byte body of `0x01`.

`0x80` and `0xE1` share the same payload layout, so either can be decoded for
sensor values.

## Current-reading layout

Offsets are absolute into the response frame, big-endian.

| Offset | Field | Encoding |
|---|---|---|
| 15–16 | year | u16 |
| 17 | month | u8 |
| 18 | day | u8 |
| 19 | hour | u8 |
| 20 | minute | u8 |
| 21 | second | u8 |
| 22–23 | PM2.5 | u16 ÷ 10 → µg/m³ |
| 24–25 | temperature | **signed** i16 ÷ 10 → °C |
| 26–27 | humidity | u16, whole % on the M10+ |
| 28–29 | AQI | **u16** |
| 30–31 | CO₂ | u16 → ppm |
| 32–33 | TVOC | u16 → ppb |
| 34 | battery | u8, bars 0 to 4 |
| 35 | display unit | u8, `2` = °F, anything else °C |
| 39 | alarm mode | u8, unverified |

Temperature at 24–25 is always Celsius regardless of the display setting; byte 35
is only the device's display preference.

Battery is 0 to 4 bars and the device reports nothing finer, so any percentage is
derived. This project uses bars × 25.

`device_time` comes from the device's internal RTC, which deviated from actual time
during testing. It is advisory only.

## Device parameters (0x84)

Absolute offsets into the reply.

| Offset | Field | Encoding |
|---|---|---|
| 14 | battery | u8, bars 0 to 4 |
| 15 | display unit | u8, `2` = °F, anything else °C |
| 16–17 | log interval | u16 seconds; `0` means history logging is off |
| 18 | AQI standard | u8 |
| 19 | alarm mode | u8 |
| 20 | alarm light, yellow | u8 |
| 21 | alarm light, red | u8 |
| 23 | time mode | u8 |
| 24–25 | firmware version | u16 |

The upstream reference also reads a `work_mode` byte at offset 26. On the tested
M10+ the reply is only 27 bytes long, which places the checksum at that offset, so
this tool omits the field rather than reporting the checksum as data.

Offset 22 is unexplained by any source.

## History (0x87 and 0x88)

Request `0x87` for the record count, then repeat `0x88` until that many records have
been received. Each `0x88` request is identical; the device advances its own
cursor.

`0x87` reply:

| Offset | Field | Encoding |
|---|---|---|
| 14 | ready | `0x01` records available, `0x00` none |
| 15–16 | record count | u16 |
| 17–18 | record length | u16 bytes |

The device reports its own record length, so it does not need to be inferred per
model. Both models observed so far report 18.

`0x88` reply: records run from offset 17 to just before the checksum, and the
payload is always a whole number of `record length` records.

Inside one 18-byte record:

| Offset | Field | Encoding |
|---|---|---|
| 0–1 | year | u16 |
| 2 | month | u8 |
| 3 | day | u8 |
| 4 | hour | u8 |
| 5 | minute | u8 |
| 6–7 | PM2.5 | u16 ÷ 10 → µg/m³ |
| 8–9 | temperature | **signed** i16 ÷ 10 → °C |
| 10–11 | humidity | u16, whole % on the M10+ |
| 12–13 | AQI | u16 |
| 14–15 | CO₂ | u16 → ppm |
| 16–17 | TVOC | u16 → ppb |

Records carry no seconds field.

The upstream reference lists 6–7, 12–13 and 16–17 as unknown, because the C1+ it
was written against has no PM2.5, AQI or TVOC sensor and leaves them at zero. They
were identified here by downloading a record from a live M10+ and comparing it
against a current reading taken half an hour earlier: identical temperature to the
decimal, identical AQI, and PM2.5, humidity and TVOC each one step apart.

If `0x84` reports a log interval of `0`, logging is disabled and there is nothing
to download.

## Three decoding errors in the ESPHome config

Three fields are decoded incorrectly in the widely-copied
[ESPHome config][gist]. All three are corrected here.

| Field | ESPHome | Correct | Impact |
|---|---|---|---|
| AQI | `x[29]` | u16 at 28–29 | AQI reaches 500, so a single byte wraps 312 → 56 |
| Temperature | unsigned | signed i16 | Sub-zero decodes as ~6553 °C |
| Unit flag | `0` = °C | `2` = °F, else °C | Gating temperature on `== 0` nulls it out |

## Humidity encoding differs by model

This field genuinely differs between models, so values cannot be carried across
them.

- **M10+: whole percent.** Verified on a live device, bytes 26–27 = `0x0041` =
  65 → 65 %RH. Dividing by 10 would give 6.5 %RH, which is inconsistent with the
  environment it was measured in.
- **C1+ / S1+: tenths of a percent.** `0x01FC` = 508 → 50.8 %RH, per the upstream
  reference and both community integrations.

The C1+ also has no PM2.5, and CO₂ takes the AQI slot.

## Unconfirmed fields

Sources disagree on byte 39. The upstream reference reads a single byte and names
it `alarm_mode`, while [Wesseldr's C1+ notes][wesseldr] read a u16 at 38–39 and
name it "sound alarm enabled". Both yield `1` on the tested unit, so the available
data does not distinguish them. This project exposes the raw byte without
interpreting it.

Other unknown fields: 36–37 and 40–41 (confirmed not to be charging state), 42–43
(clock format on the C1+), and 44–46 (trailing constants, possibly a second
checksum).

There is also a second vendor service `…1912` with characteristic `…2B12`. It
appears in a scan but has not been explored. The on-device history log may reside
there.

## Sources

| Source | Contribution |
|---|---|
| [georgerapeanu/Temtop-data-extractor][rust] | The frame format and offsets this document follows. The offsets used here were re-checked against a live M10+; [verification.md](verification.md) records which are confirmed and which are not. Treated as the tie-breaker when sources disagree. |
| [vatirim's ESPHome M10+ config][gist] | The original M10+ offsets and the `[0x01, 0x01]` request |
| [Wesseldr's C1+ adaptation][wesseldr] | Battery bars, display unit, clock fields |
| [JohnJocoo/hacs-temtop][hacs] | Framing and checksum rules from an iOS HCI capture |
| [dmosler/temtop-s1plus-homeassistant][s1] | S1+ humidity encoding and frame length |
| [perrdog/temtop-c1plus-homeassistant][c1] | Independent confirmation of signed temperature |

Verified independently for this project: M10+ humidity is whole percent, the
advertisement carries no sensor data, byte 35 reads `1` (= °C) on the tested unit,
and the three history-record fields the upstream reference lists as unknown are
PM2.5, AQI and TVOC. The captured frames used as test fixtures are in
`tests/fixtures.py`.

[gist]: https://gist.github.com/vatirim/3f969abfff9809c5752710e44f3879d8
[wesseldr]: https://gist.github.com/Wesseldr/0bf00e01ac0519a3ec95aba711baea31
[rust]: https://github.com/georgerapeanu/Temtop-data-extractor
[hacs]: https://github.com/JohnJocoo/hacs-temtop
[s1]: https://github.com/dmosler/temtop-s1plus-homeassistant
[c1]: https://github.com/perrdog/temtop-c1plus-homeassistant
