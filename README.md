# Temtop M10+ BLE Reader

English | [繁體中文](README.zh-TW.md)

![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)

Read a Temtop M10+ air quality monitor from a computer over Bluetooth LE. No
vendor app required.

Independent project, not affiliated with Temtop or Elitech. See
[Disclaimer](#disclaimer).

```console
$ python -m temtop --mac AA:BB:CC:DD:EE:FF --text
PM2.5 2.8 ug/m3 | AQI 16 | CO2 824 ppm | TVOC 41 ppb | 25.2 C | 60 % | battery 4/4 | screen AQI
```

Without `--text` the output is JSON, abridged here — the full object also carries
`display_unit`, `display_unit_code`, `display_factor_code`, `alarm_mode`,
`device_guid`, `device_name`, `device_address`, `frame_command` and `raw_hex`:

```json
{
  "pm2_5_ug_m3": 2.8,
  "temperature_c": 25.2,
  "temperature_f": 77.4,
  "humidity_percent": 60,
  "aqi": 16,
  "co2_ppm": 824,
  "tvoc_ppb": 41,
  "battery_bars": 4,
  "battery_percent": 100,
  "display_factor": "AQI",
  "device_time": "2026-07-29T13:29:07"
}
```

The M10+ serves its readings from a standard BLE GATT service with no pairing,
encryption or authentication: once any client connects, the device pushes reading
frames on its own, around every 30 s. This tool connects the same way and decodes
those frames, so the values can be logged or graphed locally. The frame format and byte
offsets are documented in [docs/protocol.md](docs/protocol.md), along with their
sources.

## Install

Requires Python 3.10+ and bleak 3.x. No sudo needed on Linux.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

All commands below run inside the activated virtual environment. Each new shell
needs `source .venv/bin/activate` again; once active, the prompt is prefixed with
`(.venv)`.

## Usage

Scan for the device, then read it by address. Close the Temtop phone app before
scanning and leave the M10+ screen on.

```bash
python -m temtop --scan
python -m temtop --mac AA:BB:CC:DD:EE:FF --text
```

The device also reports its own settings and the samples it logged by itself:

```bash
python -m temtop --mac AA:BB:CC:DD:EE:FF --params --text
# battery 4/4 | display C | screen AQI | logging off | firmware 26

python -m temtop --mac AA:BB:CC:DD:EE:FF --history --text
# 1/1 records, 18 bytes each
# 2026-07-29T14:00:00  PM2.5   2.9 | AQI  16 | CO2   785 ppm | ...
```

`--history` downloads the samples the device logged on its own. If `--params`
shows `logging off` there is nothing to download; the interval is set on the
device itself.

Readings go to stdout and progress messages to stderr, so piping works directly:

```bash
python -m temtop --mac AA:BB:CC:DD:EE:FF 2>/dev/null | jq .co2_ppm
```

`battery_bars` is the gauge shown on the device (0 to 4). `battery_percent` is
that value times 25; the device provides no finer resolution. `device_time` comes
from the device's internal clock and may deviate from actual time.

`display_factor` is the reading the device currently shows on screen: `PM2.5`,
`AQI`, `CO2`, `TVOC`, or `auto` while it cycles through them. `display_factor_code`
is the raw 1 to 5 index. Every frame carries all six sensor values whatever the
screen shows, so this only reports how the device is set, and the button on the
unit changes it.

The output identifies the device: `device_address` is its MAC, and `device_guid`,
`device_name` and `raw_hex` each carry its 20-digit GUID. See
[Contributing](#contributing) before posting a reading publicly.

### macOS support

On macOS, CoreBluetooth exposes device UUIDs instead of Bluetooth MAC addresses.

Pass the discovered UUID to the `--mac` argument:

```bash
python -m temtop --mac 14186881-8A84-3C3B-5B7B-A9F9FF655FAD
```

## Options

| Option                  | Default | Purpose                                                      |
| ----------------------- | ------- | ------------------------------------------------------------ |
| `--mac ADDR`            |         | Connect to this BLE address                                  |
| `--name STR`            |         | Match a substring of the advertised name                     |
| `--scan`                |         | List nearby devices and exit                                 |
| `--history`             |         | Download logged history instead of a live reading            |
| `--params`              |         | Read the device settings block instead of a live reading     |
| `--probe-all`           | off     | Connect to every device found if none match by name (slower) |
| `--timeout SEC`         | 20      | Time to wait for a reply                                     |
| `--connect-timeout SEC` | 30      | Time to wait for the connection itself                       |
| `--scan-timeout SEC`    | 8       | Scan duration                                                |
| `--settle SEC`          | 2       | Delay between connecting and writing                         |
| `--retries N`           | 2       | Attempts per device                                          |
| `--text`                | off     | Human-readable summary instead of JSON                       |
| `--lenient`             | off     | Decode despite a header or checksum mismatch                 |
| `--debug`               | off     | Log every raw notification                                   |

With neither `--mac` nor `--name`, the tool matches Temtop-style advertised names
(`M10+_…`, `C1+_…`, `S1+_…`) or the vendor service UUID. `--scan`, `--history` and
`--params` are mutually exclusive; each replaces the live reading.

## Troubleshooting

**Connect timeouts.** Close the phone app first. BLE allows one client at a time,
so while the app holds the link the result is a connect timeout.

**Failures at range.** At −70 dBm, connecting has taken up to three attempts;
`--retries` can be raised accordingly.

**Scans return nothing.** Check that Bluetooth is enabled: `bluetoothctl power on`.

**Device battery.** Reading consumes device battery, so the tool disconnects as
soon as it has a frame. Polling every few seconds is unnecessary; every 5 to 60
minutes is sufficient.

## Verification status

Verified on a single M10+ unit, firmware 26, Linux with BlueZ.
[docs/verification.md](docs/verification.md) lists what was confirmed against real
hardware, what is implemented from the byte layout but never observed, and what was
not investigated.

## Tests

```bash
python -m tests            # standalone, no pytest needed
python -m pytest
```

No hardware required. Fixtures are frames captured from real hardware
plus the published vectors from the references listed in
[docs/protocol.md](docs/protocol.md).

## Contributing

Issues and pull requests are welcome, particularly for the unverified items listed
in [docs/verification.md](docs/verification.md).

If a value decodes incorrectly, run with `--debug` and include the `raw_hex` line
together with the value shown on the device screen at the time; both are needed to
identify which field is misdecoded. Model and firmware version are also useful.

Note that the output identifies your device: `device_address` is its MAC, and
`device_guid`, `device_name` and `raw_hex` all carry its 20-digit GUID, which sits at
bytes 4–14 of every frame. Overwrite those ten bytes if you would rather not publish
it — no decoder reads them.

Run `python -m tests` before submitting.

## Disclaimer

Independent project, not affiliated with or endorsed by Temtop or Elitech.
"Temtop", "M10+", "C1+" and "S1+" name the hardware this tool reads.

It contains no vendor code. Byte offsets, scales, service UUIDs and command bytes
come from the public sources listed in [docs/protocol.md](docs/protocol.md),
re-checked against a device the author owns.

The device's BLE service uses no pairing, encryption or authentication, so any BLE
client can read it.

## License

[MIT](LICENSE)
