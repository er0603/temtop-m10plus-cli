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

Once connected, the device pushes `0xE1` frames unprompted, so the `[0x01, 0x01]`
write used by the ESPHome config is optional. The interval is neither the ~10 s that
config implies nor fixed: 30 s apart on the tested unit, with pushes sometimes
skipped, and 10 to 20 s in another session. A read cannot assume a frame is due
inside any particular window.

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
| 42 | display page | u8, 1 to 5 |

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
| 22 | display page | u8, 1 to 5 |
| 23 | time mode | u8 |
| 24–25 | firmware version | u16 |

The upstream reference also reads a `work_mode` byte at offset 26. On the tested
M10+ the reply is only 27 bytes long, which places the checksum at that offset, so
this tool omits the field rather than reporting the checksum as data.

No upstream source names offset 22. It is the display page, the same field as byte 42
of a reading frame, and it changes as the device is used rather than being a stored
setting.

## The reading frame carries the params block

Bytes 34 to 45 of a reading frame are the `0x84` params block at an offset of +20.

| Reading | Params | Field |
|---|---|---|
| 34 | 14 | battery |
| 35 | 15 | display unit |
| 36–37 | 16–17 | log interval |
| 38 | 18 | AQI standard, the one mismatch |
| 39 | 19 | alarm mode |
| 40 | 20 | alarm light, yellow |
| 41 | 21 | alarm light, red |
| 42 | 22 | display page, 1 to 5 |
| 43 | 23 | time mode |
| 44–45 | 24–25 | firmware version |

Byte 46 is the checksum. This correspondence is what identifies 36–37, 40–41, 43 and
44–45 in a reading frame.

Byte 38 is the one exception. It reads `0` where params byte 18 reads `1`, so either
the reading frame does not carry the AQI standard, or 38–39 is a u16 as Wesseldr
reads it.

This tool decodes battery, display unit and the raw alarm-mode byte from that
range. The rest is recorded here and not reported.

## Byte 42 is the display page

Byte 42, and params byte 22 with it, holds which reading is on screen.

| Value | Page |
|---|---|
| 1 | PM2.5 |
| 2 | AQI |
| 3 | CO₂ |
| 4 | TVOC |
| 5 | cycling through the four unattended |

The button on the unit steps `1 → 2 → 3 → 4 → 1`. Value 5 is a mode rather than a
page: it is set from the vendor app or by pressing the button twice quickly, and
leaving it keeps whichever page the rotation had reached.

The page does not affect the payload. Every frame carries all six sensor values
whichever page is on screen.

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

[Wesseldr's C1+ notes][wesseldr] read a u16 at 42–43 and call it clock format. That
yields 2 on a C1+ only because its byte 42 is zero; on this M10+ byte 42 is the
display page, so the same u16 reads `0x0402` and byte 43 alone is the time mode.

No field carries a charging state. The same notes mark 36–37 and 40–41 "unknown, but
not charging" on a C1+; on an M10+, plugging in USB at a full battery changes no byte
outside the timestamp, sensor and checksum fields. Whether anything marks charging
below 4/4 is untested.

The second vendor service `…1912`, characteristic `…2B12`, is
read/write-without-response/notify. It reads a single `00` byte and holds no history.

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
the three history-record fields the upstream reference lists as unknown are PM2.5,
AQI and TVOC, and bytes 34–45 of a reading frame are the params block at +20, which
is what identifies 44–45 as the firmware version. The captured frames used as test
fixtures are in `tests/fixtures.py`.

[gist]: https://gist.github.com/vatirim/3f969abfff9809c5752710e44f3879d8
[wesseldr]: https://gist.github.com/Wesseldr/0bf00e01ac0519a3ec95aba711baea31
[rust]: https://github.com/georgerapeanu/Temtop-data-extractor
[hacs]: https://github.com/JohnJocoo/hacs-temtop
[s1]: https://github.com/dmosler/temtop-s1plus-homeassistant
[c1]: https://github.com/perrdog/temtop-c1plus-homeassistant
