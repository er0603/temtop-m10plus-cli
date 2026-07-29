# CLAUDE.md

A CLI and library that reads a Temtop M10+ air quality monitor over Bluetooth LE

## Commands

Everything runs inside the project virtual environment:

```bash
source .venv/bin/activate                # nothing below works without this
python -m tests                          # canonical test run, no hardware needed
python -m temtop --scan                  # needs a real Bluetooth adapter
python -m temtop --mac <ADDR> --debug     # raw frame dump, for decoding work
```

`tools/capture.py` records frames to JSONL over hours and reads captures back with
no adapter present (`--replay`, `--diff`, `--watch`). Use it for protocol work
instead of writing another capture script:

```bash
python tools/capture.py --mac <ADDR> --seconds 3600 --out run.jsonl
python tools/capture.py --replay run.jsonl --watch 42   # no device needed
python tools/capture.py --diff before.jsonl after.jsonl
```

It runs standalone as a path, which is why it puts the repo root on `sys.path`
before importing `temtop`. Keep that working; `python -m tools.capture` also works,
and `tools/` is a package only so the tests can import it.

`tools/` is not part of the package and nothing in `temtop` may import it. Its
offline half is pure and is covered by `tests/test_capture.py`; the BLE half needs
a device and is not. Keep that split when adding to it, so the suite stays runnable
on any machine.

`python -m pytest` runs the same tests, but pytest is not installed and not in
`requirements.txt`. There is no `pyproject.toml` and no lint or type-check target;
ruff and mypy are not installed. Do not invent `make`, `tox`, or `uv` commands.

## Architecture boundary

`frames.py` decodes bytes and `device.py` owns bleak. This split is load-bearing:
it is what makes every decoder testable from captured frames on a machine with no
adapter. Keep bleak out of `frames.py`, and keep byte-offset knowledge out of
`device.py`.

`__init__.py` imports the transport lazily through `__getattr__` so `import temtop`
works with bleak absent. A new transport export must go in both `__all__` and
`_TRANSPORT_EXPORTS`.

## Conventions for new code

- Decoded data is a `@dataclass(frozen=True, slots=True)` carrying `to_dict()` and
  `summary()`. Derived values are `@property`, never stored fields.
- Every byte offset and magic value gets a named module constant. No bare integers
  in decoder bodies.
- Docstrings include a `Raises:` section wherever the function raises.
- Readings print to stdout; all logging goes to stderr via
  `logging.getLogger("temtop")`. Logging to stdout would corrupt piped JSON.
- Exit codes: 0 success, 1 read failure, 2 argparse error, 130 Ctrl-C.
- Comments that record protocol provenance are load-bearing documentation — why
  temperature is signed, why humidity is whole percent on the M10+ but tenths on the
  C1+/S1+, why `work_mode` at offset 26 is skipped. Preserve them when editing; they
  are the record of what was verified against hardware.

## Tests

Plain module-level `test_*` functions with bare `assert` — no fixtures, classes, or
marks, because the same files must run under both the standalone runner and pytest.

- To cover a value the real device never produced, splice bytes into a fixture frame
  and recompute the checksum rather than inventing a frame from scratch.
- Never require hardware. The suite must pass on any machine.

## Protocol pitfalls

- One BLE notification is one whole frame. Never concatenate notifications; it
  shifts every offset the decoders depend on.
- Before changing an offset or scale, read the relevant section of
  `docs/protocol.md`. Several fields are contested between upstream sources, and that
  file records which source won and why.
- `ReadOptions` uses `slots=True`, so class-level defaults are unreadable
  (`ReadOptions.retries` is a `member_descriptor`). Read defaults off the `DEFAULTS`
  instance, as `cli.py` does.

## Update the docs before you finish

Documentation is part of the change, not a follow-up. Before reporting a task
complete, walk this table and update every row the change touched:

| If you changed                            | Update                                                      |
| ----------------------------------------- | ----------------------------------------------------------- |
| A CLI flag, its default, or its help text | `Options` table in `README.md` **and** `README.zh-TW.md`    |
| Observable behaviour or output            | `Usage` section in both READMEs                             |
| A byte offset, scale, or field meaning    | `docs/protocol.md` **and** `docs/protocol.zh-TW.md`         |
| What is confirmed on real hardware        | `docs/verification.md` **and** `docs/verification.zh-TW.md` |
| This repo's workflow or conventions       | This file                                                   |

Rules for those updates:

- **Both languages, same change.** `README.md`/`README.zh-TW.md` and each
  `docs/*.md`/`docs/*.zh-TW.md` pair are translations of each other. Never update one
  side alone.
- Follow **Writing style for docs** below.
- Anything verified against real hardware moves into the confirmed list in
  `docs/verification.md`. Anything implemented but unverifiable is recorded there as
  unverified rather than left implied.
- After moving or renaming a doc, check that relative links still resolve — including
  from module docstrings, which reference `docs/protocol.md`.
- State which docs you updated when reporting the work, so they can be reviewed
  alongside the code.

## Writing style for docs

The docs already in this repo are the standard. They were reviewed by hand and read as
human-written, so match the nearest existing section instead of writing to a checklist.

Neutral register, stated as facts: no self-deprecation, no first-person anecdotes, no
imperative scolding.

Two ways that drifts:

- The usual advice for stripping "AI flavour" (add emotion, add colloquialisms, leave
  rough edges in) does not apply to reference documentation, and contradicts the
  neutral register above. What matters here is cutting padding and formula: filler
  transitions, "not just X but Y", three adjectives where one carries the meaning, a
  closing paragraph that restates the section. 中文同理，砍掉套語與排比：賦能、打造、
  綜上所述、「不僅⋯⋯而且⋯⋯」。
- Em dashes and bold creep upward. No doc here uses more than three em dashes; keep it
  that low. Prefer a number to an adjective, and cut any sentence carrying no fact the
  reader can act on or check.
