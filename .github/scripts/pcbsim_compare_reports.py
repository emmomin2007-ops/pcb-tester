"""Compare the QEMU check reports of the Linux reference and native Windows.

Answers three questions about classic ESP32:
  1. Is the silence with an empty flash specific to Windows?
  2. Does real firmware run on the Windows build?
  3. Does deterministic mode give the same result on Linux and Windows?
"""
import argparse
import json
import sys
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--linux", required=True)
parser.add_argument("--windows", required=True)
parser.add_argument("--out-dir", required=True)
ARGS = parser.parse_args()


def load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"could not read {path}: {error!r}")
        return None


def gate(report, family, icount, occurrence=0):
    matches = [s for s in (report or {}).get("gate_sessions", []) if s.get("family") == family and s.get("icount") == icount]
    return matches[occurrence] if len(matches) > occurrence else {}


def look(report, name):
    return next((entry for entry in (report or {}).get("looks", []) if entry.get("name") == name), {})


def firmware(report, icount, occurrence=0):
    matches = [s for s in (report or {}).get("firmware_runs", []) if s.get("icount") == icount]
    return matches[occurrence] if len(matches) > occurrence else {}


def check_passed(report, text):
    found = [check for check in (report or {}).get("checks", []) if text in check.get("check", "")]
    if not found:
        return None
    return all(check["passed"] for check in found)


linux, windows = load(ARGS.linux), load(ARGS.windows)
rows = []


def row(item, linux_value, windows_value, compare=True):
    same = "" if not compare else ("same" if linux_value == windows_value else "DIFFERENT")
    rows.append((item, linux_value, windows_value, same))
    return linux_value == windows_value


def short(digest):
    return digest[:12] if isinstance(digest, str) and digest else digest


# ---- classic ESP32, empty flash ------------------------------------------------------------
default_l, default_w = gate(linux, "esp32", False), gate(windows, "esp32", False)
det_l, det_w = gate(linux, "esp32", True), gate(windows, "esp32", True)
row("esp32 empty flash, 200 ms default: serial bytes", default_l.get("serial_bytes"), default_w.get("serial_bytes"))
row("esp32 empty flash, 200 ms default: register writes", default_l.get("trace_lines"), default_w.get("trace_lines"), compare=False)
row("esp32 empty flash, 200 ms deterministic: serial bytes", det_l.get("serial_bytes"), det_w.get("serial_bytes"))
row("esp32 empty flash, 200 ms deterministic: register writes", det_l.get("trace_lines"), det_w.get("trace_lines"))
esp32_empty_same = row("esp32 empty flash, deterministic: register-write digest", short(det_l.get("trace_digest")), short(det_w.get("trace_digest")))

long_l, long_w = look(linux, "esp32 empty flash, long look"), look(windows, "esp32 empty flash, long look")
row("esp32 empty flash, long look: first serial output at step (1 ms each)", long_l.get("first_serial_step"), long_w.get("first_serial_step"), compare=False)
row("esp32 empty flash, long look: serial bytes", long_l.get("serial_bytes"), long_w.get("serial_bytes"), compare=False)
row("esp32 empty flash, long look: steps run", long_l.get("completed_steps"), long_w.get("completed_steps"), compare=False)
row(
    "esp32 empty flash, long look: program counter samples",
    [sample.get("pc") for sample in long_l.get("samples", [])][:4],
    [sample.get("pc") for sample in long_w.get("samples", [])][:4],
    compare=False,
)
for qemu_kind in ("patched", "official"):
    for family in ("esp32", "esp32s3"):
        name = f"{qemu_kind} QEMU, {family} empty flash, free run"
        row(f"{name}: serial bytes in 5 s", look(linux, name).get("serial_bytes"), look(windows, name).get("serial_bytes"), compare=False)

# ---- ESP32-S3, empty flash (context) -----------------------------------------------------
s3_l, s3_w = gate(linux, "esp32s3", True), gate(windows, "esp32s3", True)
row("esp32s3 empty flash, deterministic: register writes", s3_l.get("trace_lines"), s3_w.get("trace_lines"))
row("esp32s3 empty flash, deterministic: serial bytes", s3_l.get("serial_bytes"), s3_w.get("serial_bytes"))
s3_same = row("esp32s3 empty flash, deterministic: register-write digest", short(s3_l.get("trace_digest")), short(s3_w.get("trace_digest")))
row("esp32s3 empty flash, deterministic: serial digest", short(s3_l.get("serial_digest")), short(s3_w.get("serial_digest")))

# ---- real firmware ----------------------------------------------------------------------------
fw_default_l, fw_default_w = firmware(linux, False), firmware(windows, False)
fw_det_l, fw_det_w = firmware(linux, True), firmware(windows, True)
row("firmware image sha256", short((linux or {}).get("firmware_image_sha256")), short((windows or {}).get("firmware_image_sha256")))
row("blink firmware, default: start message printed", check_passed(linux, "default mode: firmware boots"), check_passed(windows, "default mode: firmware boots"))
row("blink firmware, default: start message after (ms of virtual time)", fw_default_l.get("boot_virtual_ms"), fw_default_w.get("boot_virtual_ms"), compare=False)
row("blink firmware, default: LED pin changes in the 2 s after the start message", fw_default_l.get("led_gpio2_changes"), fw_default_w.get("led_gpio2_changes"), compare=False)
no_trace = "esp32 blink firmware, default mode, register trace off"
row(
    "blink firmware, default, register trace off: start message after (ms of virtual time)",
    look(linux, no_trace).get("boot_virtual_ms"),
    look(windows, no_trace).get("boot_virtual_ms"),
    compare=False,
)
row("blink firmware, deterministic: start message after (ms of virtual time)", fw_det_l.get("boot_virtual_ms"), fw_det_w.get("boot_virtual_ms"))
row("blink firmware, deterministic: LED pin changes in 4 s", fw_det_l.get("led_gpio2_changes"), fw_det_w.get("led_gpio2_changes"))
row("blink firmware, deterministic: LED events (step, pin, level)", fw_det_l.get("led_gpio2_events", [])[:5], fw_det_w.get("led_gpio2_events", [])[:5])
row("blink firmware, deterministic: register writes", fw_det_l.get("trace_lines"), fw_det_w.get("trace_lines"))
firmware_same = all(
    [
        row("blink firmware, deterministic: register-write digest", short(fw_det_l.get("trace_digest")), short(fw_det_w.get("trace_digest"))),
        row("blink firmware, deterministic: serial digest", short(fw_det_l.get("serial_digest")), short(fw_det_w.get("serial_digest"))),
        row("blink firmware, deterministic: GPIO event digest", short(fw_det_l.get("gpio_digest")), short(fw_det_w.get("gpio_digest"))),
        row("blink firmware, deterministic: stop times digest", short(fw_det_l.get("times_digest")), short(fw_det_w.get("times_digest"))),
    ]
)

# ---- speed (context, different machines) -------------------------------------------------
speed_rows = []
for title, getter in (
    ("gate esp32 default", lambda r: gate(r, "esp32", False)),
    ("gate esp32 deterministic", lambda r: gate(r, "esp32", True)),
    ("gate esp32s3 default", lambda r: gate(r, "esp32s3", False)),
    ("gate esp32s3 deterministic", lambda r: gate(r, "esp32s3", True)),
    ("blink firmware default", lambda r: firmware(r, False)),
    ("blink firmware deterministic", lambda r: firmware(r, True)),
):
    speed_rows.append((title, getter(linux).get("virtual_ms_per_wall_second"), getter(windows).get("virtual_ms_per_wall_second")))

# ---- conclusions -----------------------------------------------------------------------------
conclusions = []
linux_silent = default_l.get("serial_bytes") == 0 and det_l.get("serial_bytes") == 0
windows_silent = default_w.get("serial_bytes") == 0 and det_w.get("serial_bytes") == 0
if not linux or not windows:
    conclusions.append("INCOMPLETE: one of the two reports is missing, so the comparison cannot be made.")
else:
    if windows_silent and linux_silent:
        conclusions.append(
            "Q1 empty-flash silence on classic ESP32: NOT Windows-specific. The Linux reference is silent in the same 200 ms too"
            + (", with an identical register-write record in deterministic mode." if esp32_empty_same else ", although the register-write record differs.")
        )
    elif windows_silent and not linux_silent:
        conclusions.append("Q1 empty-flash silence on classic ESP32: WINDOWS DIFFERS. Linux prints boot text in the same 200 ms and Windows does not.")
    elif not windows_silent:
        conclusions.append("Q1 empty-flash silence on classic ESP32: not reproduced on Windows in this run.")
    else:
        conclusions.append("Q1 empty-flash silence on classic ESP32: unclear, see the table.")

    windows_firmware_ok = all(
        check_passed(windows, text) for text in ("default mode: firmware boots", "default mode: LED pin GPIO2 toggles")
    )
    linux_firmware_ok = all(
        check_passed(linux, text) for text in ("default mode: firmware boots", "default mode: LED pin GPIO2 toggles")
    )
    if check_passed(windows, "default mode: firmware boots") is None:
        conclusions.append("Q2 real firmware on Windows: NOT TESTED (no firmware image was given).")
    else:
        conclusions.append(
            f"Q2 real firmware on classic ESP32: Windows {'PASSES' if windows_firmware_ok else 'FAILS'}, "
            f"Linux reference {'passes' if linux_firmware_ok else 'fails'} (start message printed and LED pin toggling)."
        )

    if fw_det_l.get("trace_digest") and fw_det_w.get("trace_digest"):
        conclusions.append(
            "Q3 deterministic mode, same firmware image on Linux and Windows: "
            + ("IDENTICAL register writes, serial output, GPIO events and stop times." if firmware_same else "DIFFERENT, see the digests in the table.")
        )
    else:
        conclusions.append("Q3 deterministic mode across Linux and Windows: NOT TESTED for firmware.")
    conclusions.append(
        "ESP32-S3 with an empty flash in deterministic mode: "
        + ("identical register-write record on Linux and Windows." if s3_same else "register-write record differs between Linux and Windows.")
    )
    boot_linux, boot_windows = fw_default_l.get("boot_virtual_ms"), fw_default_w.get("boot_virtual_ms")
    if boot_linux and boot_windows:
        conclusions.append(
            f"Q4 default mode speed: the firmware's start message comes after {boot_linux:.0f} ms of virtual time on Linux and "
            f"{boot_windows:.0f} ms on Windows ({boot_windows / boot_linux:.1f} times as long). With the register trace off: "
            f"{look(linux, no_trace).get('boot_virtual_ms')} ms on Linux, {look(windows, no_trace).get('boot_virtual_ms')} ms on Windows. "
            f"Deterministic mode: {fw_det_l.get('boot_virtual_ms')} ms on Linux, {fw_det_w.get('boot_virtual_ms')} ms on Windows."
        )
    elif boot_windows:
        conclusions.append(
            f"Q4 default mode speed: on Windows the firmware's start message comes after {boot_windows:.0f} ms of virtual time "
            f"({look(windows, no_trace).get('boot_virtual_ms')} ms with the register trace off, {fw_det_w.get('boot_virtual_ms')} ms in deterministic mode). "
            "No Linux figure to compare with."
        )

lines = [
    "# Classic ESP32 check: Linux reference versus native Windows",
    "",
    f"Linux verdict: {(linux or {}).get('verdict')}, Windows verdict: {(windows or {}).get('verdict')}.",
    "",
    "## Conclusions",
    "",
]
lines += [f"- {text}" for text in conclusions]
lines += ["", "## Item by item", "", "| Item | Linux | Windows | |", "|---|---|---|---|"]
for item, linux_value, windows_value, same in rows:
    lines.append(f"| {item} | {linux_value} | {windows_value} | {same} |")
lines += ["", "## Speed (different machines, context only)", "", "| Session | Linux virtual ms per wall s | Windows virtual ms per wall s |", "|---|---|---|"]
for title, linux_speed, windows_speed in speed_rows:
    lines.append(f"| {title} | {linux_speed} | {windows_speed} |")
markdown = "\n".join(lines) + "\n"

out_dir = Path(ARGS.out_dir)
out_dir.mkdir(parents=True, exist_ok=True)
(out_dir / "esp32-comparison.md").write_text(markdown, encoding="utf-8")
(out_dir / "esp32-comparison.json").write_text(
    json.dumps(
        {
            "conclusions": conclusions,
            "rows": [{"item": item, "linux": linux_value, "windows": windows_value, "same": same} for item, linux_value, windows_value, same in rows],
            "speed": [{"session": title, "linux": linux_speed, "windows": windows_speed} for title, linux_speed, windows_speed in speed_rows],
        },
        indent=2,
    ),
    encoding="utf-8",
)
print(markdown)
sys.exit(0)
