"""PCBSim QEMU checks for one platform: native Windows, or the Linux reference.

Runs PCBSim's own probes and drives QEMU over TCP loopback with the same call
sequence PCBSim uses (PCBSim itself uses UNIX sockets on macOS and Linux).
PCBSim is not modified. The same script runs on both platforms, so the two
reports can be compared item by item.

Parts:
  1. gate        the phase 1 checks: devices, inputs, step clock, repeatability (empty flash)
  2. long look   classic ESP32 with an empty flash: when does the boot ROM print anything?
  3. free run    patched and official QEMU, no step clock: does the boot ROM print?
  4. firmware    a real firmware image (examples/blink): serial text, LED pin toggling, repeatability
"""
import argparse
import hashlib
import json
import os
import re
import select
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path

sys.dont_write_bytecode = True
for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8", errors="replace")

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--qemu", required=True, help="QEMU built with the PCBSim patch")
parser.add_argument("--report-dir", required=True)
parser.add_argument("--label", required=True, help="name of this platform in the report, e.g. windows or linux")
parser.add_argument("--pcbsim-src", required=True, help="the src folder of the PCBSim checkout")
parser.add_argument("--official", default="", help="Espressif's official QEMU for this platform (optional)")
parser.add_argument("--firmware-esp32", default="", help="merged flash image of examples/blink (optional)")
parser.add_argument("--work-dir", default="")
ARGS = parser.parse_args()

QEMU_EXE = Path(ARGS.qemu)
OFFICIAL_EXE = Path(ARGS.official) if ARGS.official else None
FIRMWARE_IMAGE = Path(ARGS.firmware_esp32) if ARGS.firmware_esp32 else None
REPORT_DIR = Path(ARGS.report_dir)
WORK_DIR = Path(ARGS.work_dir or os.environ.get("RUNNER_TEMP", ".")) / "pcbsim-qemu-check"

GATE_STEP_NS = 1_000_000
GATE_STEPS = 200
LONG_LOOK_STEPS = 3000
FREE_RUN_SECONDS = 5
FIRMWARE_STEP_NS = 5_000_000
FIRMWARE_STEPS = 800
FIRMWARE_BOOT_CAP_STEPS = 12000
FIRMWARE_AFTER_BOOT_STEPS = 400
FIRMWARE_MARKER = b"blink: arranque"
PATCH_TYPES = [
    "pcbsim-relogio",
    "pcbsim-ssd1306",
    "pcbsim-sht3x",
    "pcbsim-esp32s3-i2c",
    "pcbsim-spi2-amc",
    "pcbsim-can-no",
    "pcbsim-usbjtag",
]
GPIO_IN_ADDRESS = {"esp32": "0x3ff4403c", "esp32s3": "0x6000403c"}
TRACE_PATTERN = re.compile(
    r"memory_region_ops_write .*?addr (0x[0-9a-f]+) value (0x[0-9a-f]+) size \d+ name '([^']+)'"
)

if os.name == "nt":
    # A clean PATH: the binary must start without MSYS2, Git or Perl DLLs nearby.
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    os.environ["PATH"] = system_root + r"\System32;" + system_root

sys.path.insert(0, ARGS.pcbsim_src)
from pcbsim import qemu as pcbsim_qemu  # noqa: E402  PCBSim's own constants, probes and GPIO decoder

checks = []


def record(name, passed, detail="", required=True):
    passed = bool(passed)
    checks.append({"check": name, "passed": passed, "required": required, "detail": str(detail)[:700]})
    status = "PASS" if passed else ("FAIL" if required else "WARN")
    print(f"[{status}] {name}: {str(detail)[:300]}", flush=True)
    return passed


def run_qemu(arguments, timeout=120):
    return subprocess.run(
        [str(QEMU_EXE), *arguments],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=timeout,
    )


def static_probes():
    if not record("binary exists", QEMU_EXE.is_file(), QEMU_EXE):
        return False
    version = run_qemu(["--version"])
    first_line = (version.stdout.splitlines() or ["?"])[0]
    detail = f"exit {version.returncode}: {first_line} {version.stderr.strip()[:200]}"
    if not record("starts (--version)", version.returncode == 0, detail):
        return False
    machine_names = {line.split()[0] for line in run_qemu(["-machine", "help"]).stdout.splitlines() if line.strip()}
    record(
        "machines esp32 and esp32s3 present",
        {"esp32", "esp32s3"} <= machine_names,
        sorted(name for name in machine_names if name.startswith("esp")),
    )
    record("PCBSim probe: step clock compiled in (tem_relogio)", pcbsim_qemu.tem_relogio(str(QEMU_EXE)))
    record("PCBSim probe: USB-Serial-JTAG device (tem_usbjtag)", pcbsim_qemu.tem_usbjtag(str(QEMU_EXE)))
    stamp = pcbsim_qemu.marca_patch(str(QEMU_EXE))
    stamp_value = stamp.read_text(encoding="utf-8").strip() if stamp.is_file() else None
    expected = pcbsim_qemu.hash_patch()
    record("patch stamp matches this PCBSim version", stamp_value == expected, f"stamp {stamp_value}, expected {expected}")
    return True


class Qmp:
    """Minimal QMP client over TCP, with the same call sequence PCBSim uses."""

    def __init__(self, port, process, timeout=30.0):
        self.sock = connect_with_retry(port, process, timeout)
        self.sock.settimeout(None)
        self.buffer = b""
        self.events = []
        self._message(30.0)  # greeting
        self.command("qmp_capabilities")

    def _line(self, timeout):
        deadline = time.monotonic() + timeout
        while b"\n" not in self.buffer:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.sock], [], [], remaining)[0]:
                return None
            chunk = self.sock.recv(65536)
            if not chunk:
                raise RuntimeError("QMP closed the connection")
            self.buffer += chunk
        line, self.buffer = self.buffer.split(b"\n", 1)
        return line

    def _message(self, timeout):
        while True:
            line = self._line(timeout)
            if line is None:
                raise RuntimeError("QMP did not answer in time")
            message = json.loads(line)
            if "event" in message:
                self.events.append(message["event"])
                continue
            return message

    def command(self, execute, **arguments):
        request = {"execute": execute}
        if arguments:
            request["arguments"] = arguments
        self.sock.sendall(json.dumps(request).encode() + b"\n")
        reply = self._message(60.0)
        if "error" in reply:
            raise RuntimeError(f"{execute}: {reply['error'].get('desc', reply['error'])}")
        return reply.get("return")

    def forget_event(self, name):
        self.events = [event for event in self.events if event != name]

    def wait_event(self, name, timeout):
        deadline = time.monotonic() + timeout
        while name not in self.events:
            remaining = deadline - time.monotonic()
            line = self._line(remaining) if remaining > 0 else None
            if line is None:
                return False
            message = json.loads(line)
            if "event" in message:
                self.events.append(message["event"])
        self.events.remove(name)
        return True

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def free_ports(count):
    probes = []
    try:
        for _ in range(count):
            probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            probe.bind(("127.0.0.1", 0))
            probes.append(probe)
        return [probe.getsockname()[1] for probe in probes]
    finally:
        for probe in probes:
            probe.close()


def connect_with_retry(port, process, timeout=30.0):
    deadline = time.monotonic() + timeout
    while True:
        if process.poll() is not None:
            raise RuntimeError(f"QEMU exited early with code {process.returncode}")
        try:
            return socket.create_connection(("127.0.0.1", port), timeout=2)
        except OSError:
            if time.monotonic() > deadline:
                raise RuntimeError(f"no connection on port {port}")
            time.sleep(0.05)


class QemuSession:
    """One QEMU process started the way PCBSim starts it, with TCP instead of UNIX sockets."""

    def __init__(self, exe, family, *, icount=False, flash=None, name="session", trace=True, marker=None):
        self.family = family
        self.icount = icount
        self.marker = marker
        self.marker_step = None
        machine, self.gpio_type, timer_type = pcbsim_qemu.MAQUINAS[family]
        folder = WORK_DIR / f"{name}-{time.monotonic_ns()}"
        folder.mkdir(parents=True)
        flash_path = folder / "flash.bin"
        if flash is None:
            flash_path.write_bytes(b"\xff" * ((8 if family == "esp32s3" else 4) * 1024 * 1024))
        else:
            shutil.copyfile(flash, flash_path)  # QEMU opens the image for writing; the original stays untouched
        efuse_arguments = []
        if family == "esp32s3":
            efuse = pcbsim_qemu.efuse_s3(folder / "efuse.bin")
            efuse_arguments = [
                "-drive", f"file={efuse.as_posix()},if=none,format=raw,id=efuse",
                "-global", "driver=nvram.esp32s3.efuse,property=drive,value=efuse",
            ]
        serial_port, qmp_port = free_ports(2)
        command = [
            str(exe),
            "-machine", machine,
            "-display", "none",
            "-monitor", "none",
            "-serial", f"tcp:127.0.0.1:{serial_port},server=on,wait=on",
            "-nic", "none",
            "-drive", f"file={flash_path.as_posix()},if=mtd,format=raw",
            *efuse_arguments,
            "-global", f"driver={timer_type},property=wdt_disable,value=true",
            *(["-trace", "memory_region_ops_write"] if trace else []),
            *(["-icount", "shift=2,sleep=off"] if icount else []),
            "-S",
            "-qmp", f"tcp:127.0.0.1:{qmp_port},server=on,wait=off",
        ]
        self.trace_lines = 0
        self.trace_hash = hashlib.sha256()
        self.first_trace = []
        self.steps = []
        self.snapshots = {}
        self.other = []
        self.serial_bytes = 0
        self.serial_hash = hashlib.sha256()
        self.serial_data = bytearray()
        self.first_serial_step = None
        self.gpio_events = []
        self.tracker = pcbsim_qemu.GpioTracker(
            state=pcbsim_qemu.GpioState(familia=family),
            on_change=lambda state, gpio, level: self.gpio_events.append((len(self.steps) + 1, gpio, int(level))),
        )
        self.condition = threading.Condition()
        self.stepping = False
        self.serial_socket = None
        self.qmp = None
        self.process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            bufsize=1,
            text=True,
            errors="replace",
        )
        threading.Thread(target=self._read_stderr, daemon=True).start()
        try:
            self.serial_socket = connect_with_retry(serial_port, self.process)
            self.serial_socket.settimeout(None)
            threading.Thread(target=self._read_serial, daemon=True).start()
            self.qmp = Qmp(qmp_port, self.process)
        except Exception:
            self.close()
            raise

    def _read_stderr(self):
        for line in self.process.stderr:
            if line.startswith("memory_region_ops_write"):
                self.trace_lines += 1
                match = TRACE_PATTERN.search(line)
                if match:
                    self.trace_hash.update("|".join(match.groups()).encode() + b"\n")
                    if len(self.first_trace) < 30:
                        self.first_trace.append([match.group(3), match.group(1), match.group(2)])
                if line.endswith("'esp32.gpio'\n"):
                    try:
                        self.tracker.feed_line(line)  # PCBSim's own decoder of the GPIO registers
                    except Exception:
                        pass
            elif line.startswith("pcbsim-passo "):
                parts = line.split()
                try:
                    number, nanoseconds = int(parts[1]), int(parts[2])
                except (IndexError, ValueError):
                    continue
                with self.condition:
                    self.steps.append((number, nanoseconds))
                    self.snapshots[number] = (self.trace_hash.hexdigest(), self.trace_lines)
                    self.condition.notify_all()
            else:
                self.other = (self.other + [line.rstrip()])[-30:]
        with self.condition:
            self.condition.notify_all()

    def _read_serial(self):
        while True:
            try:
                chunk = self.serial_socket.recv(4096)
            except OSError:
                break
            if not chunk:
                break
            if self.first_serial_step is None:
                self.first_serial_step = len(self.steps) + 1
            self.serial_hash.update(chunk)
            self.serial_bytes += len(chunk)
            if len(self.serial_data) < 20000:
                self.serial_data.extend(chunk[: 20000 - len(self.serial_data)])
            if self.marker and self.marker_step is None and self.marker in self.serial_data:
                self.marker_step = len(self.steps) + 1

    def properties(self, path):
        try:
            return {entry["name"] for entry in self.qmp.command("qom-list", path=path) or []}
        except RuntimeError:
            return set()

    def find_child(self, type_name, root="/machine", depth=4):
        try:
            entries = self.qmp.command("qom-list", path=root) or []
        except RuntimeError:
            return None
        for entry in entries:
            if entry.get("type") == f"child<{type_name}>":
                return f"{root}/{entry['name']}"
        if depth:
            for entry in entries:
                if entry.get("type", "").startswith("child<"):
                    found = self.find_child(type_name, f"{root}/{entry['name']}", depth - 1)
                    if found:
                        return found
        return None

    def start_stepping(self, step_ns):
        self.qmp.command("qom-set", path=pcbsim_qemu.RELOGIO, property="passo-ns", value=step_ns)
        self.stepping = True

    def step(self, count, stop_when=None, per_step_timeout=240):
        """PCBSim's avancar() sequence: continue, wait for STOP, wait for the log line."""
        for _ in range(count):
            target = len(self.steps) + 1
            self.qmp.forget_event("STOP")
            self.qmp.command("cont")
            if not self.qmp.wait_event("STOP", per_step_timeout):
                break
            with self.condition:
                self.condition.wait_for(lambda: len(self.steps) >= target or self.process.poll() is not None, 60)
            if len(self.steps) < target:
                break
            if stop_when is not None and stop_when():
                break
        return len(self.steps)

    def free_run(self, seconds):
        self.qmp.command("cont")
        time.sleep(seconds)
        try:
            self.qmp.command("stop")
        except RuntimeError:
            pass
        time.sleep(0.3)

    def program_counter(self):
        try:
            text = self.qmp.command("human-monitor-command", **{"command-line": "info registers"})
        except RuntimeError as error:
            return repr(error)
        match = re.search(r"PC=([0-9a-fA-F]+)", text or "")
        return match.group(1).lower() if match else None

    def settle_serial(self):
        quiet_since, seen, waited_from = time.monotonic(), self.serial_bytes, time.monotonic()
        while time.monotonic() - quiet_since < 0.5 and time.monotonic() - waited_from < 5:
            time.sleep(0.05)
            if self.serial_bytes != seen:
                seen, quiet_since = self.serial_bytes, time.monotonic()

    def serial_text(self):
        return bytes(self.serial_data).decode("utf-8", "replace")

    def summary(self, wall_seconds=None, step_ns=None):
        steps = list(self.steps)
        times = [nanoseconds for _, nanoseconds in steps]
        if steps:
            trace_digest, trace_lines = self.snapshots.get(steps[-1][0], (self.trace_hash.hexdigest(), self.trace_lines))
        else:
            trace_digest, trace_lines = self.trace_hash.hexdigest(), self.trace_lines
        events = list(self.gpio_events)
        result = {
            "family": self.family,
            "icount": self.icount,
            "completed_steps": len(steps),
            "last_virtual_ns": times[-1] if times else None,
            "times_digest": hashlib.sha256(json.dumps(times).encode()).hexdigest(),
            "trace_lines": trace_lines,
            "trace_digest": trace_digest,
            "first_trace": self.first_trace[:30],
            "serial_bytes": self.serial_bytes,
            "serial_digest": self.serial_hash.hexdigest(),
            "serial_preview": self.serial_text()[:600],
            "first_serial_step": self.first_serial_step,
            "marker_step": self.marker_step,
            "gpio_events": len(events),
            "gpio_digest": hashlib.sha256(json.dumps(events).encode()).hexdigest(),
            "gpio_first_events": events[:40],
            "qemu_messages": self.other[-10:],
        }
        if step_ns:
            result["exact_step_multiples"] = all(value == (index + 1) * step_ns for index, value in enumerate(times))
        if wall_seconds is not None:
            result["wall_seconds"] = round(wall_seconds, 3)
            if step_ns and wall_seconds > 0:
                result["virtual_ms_per_wall_second"] = round(len(steps) * step_ns / 1e6 / wall_seconds, 1)
        return result

    def close(self):
        if self.qmp is not None:
            self.qmp.close()
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
        if self.serial_socket is not None:
            try:
                self.serial_socket.close()
            except OSError:
                pass


def gate_session(family, icount):
    """The phase 1 gate on an empty flash: devices, inputs, step clock."""
    label = f"{family} {'deterministic' if icount else 'default'} mode"
    result = {"family": family, "icount": icount, "completed_steps": 0}
    session = None
    try:
        session = QemuSession(QEMU_EXE, family, icount=icount, name=f"gate-{family}-{'icount' if icount else 'default'}")
        registered = {entry["name"] for entry in session.qmp.command("qom-list-types")}
        missing = [name for name in PATCH_TYPES if name not in registered]
        record(f"{label}: all 7 PCBSim device types registered", not missing, f"missing {missing}" if missing else "all present")

        gpio_path = session.find_child(session.gpio_type)
        gpio_properties = session.properties(gpio_path) if gpio_path else set()
        record(
            f"{label}: GPIO block has the input and ADC properties",
            {"pcbsim-in", "pcbsim-mask", "pcbsim-adc"} <= gpio_properties,
            gpio_path,
        )
        parent = gpio_path.rsplit("/", 1)[0] if gpio_path else ""
        i2c_present = bool(parent) and all(
            "pcbsim-ativo" in session.properties(f"{parent}/{name}") for name in ("pcbsim-ecra", "pcbsim-sensor")
        )
        record(f"{label}: I2C display and sensor models present", i2c_present, parent)
        if family == "esp32s3":
            record(f"{label}: ADC region present", "esp32.gpio.sens-s3[0]" in gpio_properties)
            s3_present = all(
                "pcbsim-ativo" in session.properties(path) for path in ("/machine/soc/pcbsim-amc", "/machine/soc/pcbsim-can")
            )
            record(f"{label}: SPI ADC and CAN node models present", s3_present)
        record(f"{label}: step clock object present", "passo-ns" in session.properties(pcbsim_qemu.RELOGIO), pcbsim_qemu.RELOGIO)

        if gpio_path:
            # Same probe as PCBSim's _s3_le_entradas: force GPIO4 high and read GPIO_IN.
            try:
                for name, value in (("pcbsim-in", 1 << 4), ("pcbsim-mask", 1 << 4)):
                    session.qmp.command("qom-set", path=gpio_path, property=name, value=value)
                text = session.qmp.command("human-monitor-command", **{"command-line": f"xp /1wx {GPIO_IN_ADDRESS[family]}"})
                level_seen = int(text.split()[-1], 16) & (1 << 4) != 0
            except (RuntimeError, ValueError, IndexError) as error:
                text, level_seen = repr(error), False
            for name in ("pcbsim-in", "pcbsim-mask"):
                session.qmp.command("qom-set", path=gpio_path, property=name, value=0)
            record(
                f"{label}: a forced input level reaches GPIO_IN",
                level_seen,
                str(text).strip(),
                required=(family == "esp32s3"),
            )

        session.start_stepping(GATE_STEP_NS)
        started = time.perf_counter()
        session.step(GATE_STEPS)
        elapsed = time.perf_counter() - started
        session.settle_serial()
        result = session.summary(elapsed, GATE_STEP_NS)
        result["stops_reported_by_qemu"] = session.qmp.command("qom-get", path=pcbsim_qemu.RELOGIO, property="paragens")
        times = [nanoseconds for _, nanoseconds in session.steps]
        increasing = all(later > earlier for earlier, later in zip(times, times[1:]))
        record(
            f"{label}: step clock stopped and resumed {GATE_STEPS} times",
            result["completed_steps"] >= GATE_STEPS and increasing,
            f"{result['completed_steps']} stops in {elapsed:.1f} s, exact multiples: {result['exact_step_multiples']}",
        )
        record(f"{label}: register-write trace arrives on stderr", result["trace_lines"] > 0, f"{result['trace_lines']} lines")
        record(
            f"{label}: UART0 output arrives over TCP",
            result["serial_bytes"] > 0,
            f"{result['serial_bytes']} bytes: {result['serial_preview'][:120]!r}",
            required=False,
        )
    except Exception as error:
        tail = session.other[-6:] if session else []
        record(f"{label}: session completed", False, f"{error!r}; QEMU said: {tail}")
        traceback.print_exc()
    finally:
        if session is not None:
            session.close()
    return result


def empty_flash_long_look(family):
    """Classic ESP32 printed nothing in 200 ms with an empty flash. Look further and see where it is."""
    name = f"{family} empty flash, long look"
    result = {"name": name, "family": family, "kind": "long-look"}
    session = None
    try:
        session = QemuSession(QEMU_EXE, family, name=f"long-{family}")
        session.start_stepping(GATE_STEP_NS)
        samples = []
        started = time.perf_counter()
        while len(session.steps) < LONG_LOOK_STEPS and session.serial_bytes == 0:
            before = len(session.steps)
            session.step(250, stop_when=lambda: session.serial_bytes > 0)
            samples.append({"step": len(session.steps), "pc": session.program_counter(), "trace_lines": session.trace_lines})
            if len(session.steps) == before:
                break
        elapsed = time.perf_counter() - started
        session.settle_serial()
        result.update(session.summary(elapsed, GATE_STEP_NS))
        result["samples"] = samples
        record(
            f"{name}: boot text appears within {LONG_LOOK_STEPS} ms of virtual time",
            session.serial_bytes > 0,
            f"first serial bytes at step {session.first_serial_step}; {session.serial_bytes} bytes, {session.trace_lines} register writes "
            f"after {len(session.steps)} steps; program counter samples {[sample['pc'] for sample in samples[:6]]}",
            required=False,
        )
    except Exception as error:
        record(f"{name}: session completed", False, repr(error), required=False)
        traceback.print_exc()
    finally:
        if session is not None:
            session.close()
    return result


def free_run_look(exe, exe_label, family):
    """No step clock: start, let it run for a few real seconds, see whether the boot ROM printed."""
    name = f"{exe_label} QEMU, {family} empty flash, free run"
    result = {"name": name, "family": family, "kind": "free-run", "qemu": exe_label}
    session = None
    try:
        session = QemuSession(exe, family, name=f"free-{exe_label}-{family}")
        started = time.perf_counter()
        session.free_run(FREE_RUN_SECONDS)
        elapsed = time.perf_counter() - started
        session.settle_serial()
        result.update(session.summary(elapsed))
        result["program_counter"] = session.program_counter()
        record(
            f"{name}: boot text appears in {FREE_RUN_SECONDS} s",
            session.serial_bytes > 0,
            f"{session.serial_bytes} bytes, {session.trace_lines} register writes: {session.serial_text()[:100]!r}",
            required=False,
        )
    except Exception as error:
        record(f"{name}: session completed", False, repr(error), required=False)
        traceback.print_exc()
    finally:
        if session is not None:
            session.close()
    return result


def firmware_session(icount):
    """A real firmware image (examples/blink) on classic ESP32, in the 5 ms steps PCBSim uses for it.

    Deterministic mode runs a fixed number of steps, so that runs can be compared exactly.
    Default mode runs until the firmware prints its start message, then two more seconds:
    how much firmware fits into each virtual millisecond depends there on the speed of the host.
    """
    name = f"esp32 blink firmware, {'deterministic' if icount else 'default'} mode"
    result = {"name": name, "family": "esp32", "icount": icount, "kind": "firmware", "completed_steps": 0}
    session = None
    try:
        session = QemuSession(
            QEMU_EXE, "esp32", icount=icount, flash=FIRMWARE_IMAGE, marker=FIRMWARE_MARKER,
            name=f"fw-{'icount' if icount else 'default'}",
        )
        session.start_stepping(FIRMWARE_STEP_NS)
        started = time.perf_counter()
        if icount:
            requested = FIRMWARE_STEPS
            session.step(FIRMWARE_STEPS)
        else:
            session.step(FIRMWARE_BOOT_CAP_STEPS, stop_when=lambda: session.marker_step is not None)
            requested = len(session.steps)
            if session.marker_step is not None:
                requested += FIRMWARE_AFTER_BOOT_STEPS
                session.step(FIRMWARE_AFTER_BOOT_STEPS)
        elapsed = time.perf_counter() - started
        session.settle_serial()
        result.update(session.summary(elapsed, FIRMWARE_STEP_NS))
        text = session.serial_text()
        led_levels = [level for _, gpio, level in session.gpio_events if gpio == 2]
        led_changes = sum(1 for earlier, later in zip(led_levels, led_levels[1:]) if earlier != later)
        boot_ms = session.marker_step * FIRMWARE_STEP_NS / 1e6 if session.marker_step else None
        virtual_seconds = len(session.steps) * FIRMWARE_STEP_NS / 1e9
        result["boot_virtual_ms"] = boot_ms
        result["led_gpio2_changes"] = led_changes
        result["led_gpio2_events"] = [event for event in session.gpio_events if event[1] == 2][:12]
        result["serial_lines"] = [line for line in text.replace("\r", "").split("\n") if "LED" in line or "blink" in line][:8]
        record(
            f"{name}: step clock ran every requested step",
            result["completed_steps"] >= requested,
            f"{result['completed_steps']} of {requested} steps of 5 ms in {elapsed:.1f} s of real time",
        )
        record(
            f"{name}: firmware boots and prints its start message",
            session.marker_step is not None,
            f"start message after {boot_ms:.0f} ms of virtual time; {result['serial_lines'][:2]}"
            if boot_ms is not None
            else f"not seen in {virtual_seconds:.0f} s of virtual time",
        )
        record(
            f"{name}: LED pin GPIO2 toggles",
            led_changes >= 2,
            f"{led_changes} level changes in {virtual_seconds:.1f} s of virtual time; "
            f"first events (step, pin, level): {result['led_gpio2_events'][:6]}",
        )
    except Exception as error:
        tail = session.other[-6:] if session else []
        record(f"{name}: session completed", False, f"{error!r}; QEMU said: {tail}")
        traceback.print_exc()
    finally:
        if session is not None:
            session.close()
    return result


def firmware_no_trace_look():
    """Diagnostic only: the same firmware in default mode with the register-write trace switched off.

    PCBSim always uses the trace (it is how the outputs of classic ESP32 are read). This run
    shows how much of the boot time, counted in virtual time, the trace costs on this platform.
    """
    name = "esp32 blink firmware, default mode, register trace off"
    result = {"name": name, "family": "esp32", "icount": False, "kind": "firmware-no-trace"}
    session = None
    try:
        session = QemuSession(
            QEMU_EXE, "esp32", flash=FIRMWARE_IMAGE, marker=FIRMWARE_MARKER, trace=False, name="fw-notrace"
        )
        session.start_stepping(FIRMWARE_STEP_NS)
        started = time.perf_counter()
        session.step(FIRMWARE_BOOT_CAP_STEPS, stop_when=lambda: session.marker_step is not None)
        elapsed = time.perf_counter() - started
        session.settle_serial()
        result.update(session.summary(elapsed, FIRMWARE_STEP_NS))
        boot_ms = session.marker_step * FIRMWARE_STEP_NS / 1e6 if session.marker_step else None
        result["boot_virtual_ms"] = boot_ms
        record(
            f"{name}: firmware prints its start message",
            session.marker_step is not None,
            f"after {boot_ms} ms of virtual time, {elapsed:.1f} s of real time",
            required=False,
        )
    except Exception as error:
        record(f"{name}: session completed", False, repr(error), required=False)
        traceback.print_exc()
    finally:
        if session is not None:
            session.close()
    return result


def identical(first, second, minimum_steps, keys):
    differing = [key for key in keys if first.get(key) != second.get(key)]
    same = first.get("completed_steps", 0) >= minimum_steps and not differing
    return same, differing


def write_report(gate_sessions, looks, firmware_runs):
    failed = [check for check in checks if not check["passed"] and check["required"]]
    warned = [check for check in checks if not check["passed"] and not check["required"]]
    verdict = "PASS" if checks and not failed else "FAIL"
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report = {
        "label": ARGS.label,
        "platform": sys.platform,
        "verdict": verdict,
        "qemu": str(QEMU_EXE),
        "official_qemu": str(OFFICIAL_EXE) if OFFICIAL_EXE else None,
        "firmware_image_sha256": hashlib.sha256(FIRMWARE_IMAGE.read_bytes()).hexdigest() if FIRMWARE_IMAGE else None,
        "qemu_tag": pcbsim_qemu.QEMU_TAG,
        "patch_sha256": pcbsim_qemu.hash_patch(),
        "failed": len(failed),
        "warnings": len(warned),
        "checks": checks,
        "gate_sessions": gate_sessions,
        "looks": looks,
        "firmware_runs": firmware_runs,
    }
    (REPORT_DIR / f"qemu-check-{ARGS.label}.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    lines = [
        f"# PCBSim patched QEMU on {ARGS.label}: {verdict}",
        "",
        f"QEMU tag `{pcbsim_qemu.QEMU_TAG}`, {len(checks)} checks, {len(failed)} failed, {len(warned)} warnings.",
        "",
        "| Result | Check | Detail |",
        "|---|---|---|",
    ]
    for check in checks:
        status = "PASS" if check["passed"] else ("FAIL" if check["required"] else "WARN")
        detail = check["detail"].replace("|", "/").replace("\n", " ")[:220]
        lines.append(f"| {status} | {check['check']} | {detail} |")
    lines += ["", "| Session | Steps | Wall s | Virtual ms per wall s | Register writes | Serial bytes |", "|---|---|---|---|---|---|"]
    for session in gate_sessions:
        name = f"gate: {session['family']} {'deterministic' if session['icount'] else 'default'}"
        lines.append(
            f"| {name} | {session.get('completed_steps')} | {session.get('wall_seconds')} | "
            f"{session.get('virtual_ms_per_wall_second')} | {session.get('trace_lines')} | {session.get('serial_bytes')} |"
        )
    for entry in looks + firmware_runs:
        lines.append(
            f"| {entry.get('name')} | {entry.get('completed_steps')} | {entry.get('wall_seconds')} | "
            f"{entry.get('virtual_ms_per_wall_second')} | {entry.get('trace_lines')} | {entry.get('serial_bytes')} |"
        )
    markdown = "\n".join(lines) + "\n"
    (REPORT_DIR / f"qemu-check-{ARGS.label}.md").write_text(markdown, encoding="utf-8")
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write(markdown)
    return verdict


def main():
    gate_sessions, looks, firmware_runs = [], [], []
    try:
        if static_probes():
            for family in ("esp32", "esp32s3"):
                gate_sessions.append(gate_session(family, icount=False))
                first = gate_session(family, icount=True)
                second = gate_session(family, icount=True)
                gate_sessions += [first, second]
                same, differing = identical(first, second, GATE_STEPS, ("completed_steps", "times_digest", "trace_digest", "trace_lines", "serial_digest"))
                record(f"{family}: two deterministic runs are identical", same, "identical" if same else f"differs in {differing}", required=False)

            looks.append(empty_flash_long_look("esp32"))
            for family in ("esp32", "esp32s3"):
                looks.append(free_run_look(QEMU_EXE, "patched", family))
                if OFFICIAL_EXE is not None:
                    looks.append(free_run_look(OFFICIAL_EXE, "official", family))

            if FIRMWARE_IMAGE is not None:
                firmware_runs.append(firmware_session(icount=False))
                first = firmware_session(icount=True)
                second = firmware_session(icount=True)
                firmware_runs += [first, second]
                same, differing = identical(
                    first, second, FIRMWARE_STEPS,
                    ("completed_steps", "times_digest", "trace_digest", "trace_lines", "serial_digest", "gpio_digest"),
                )
                record(
                    "esp32 blink firmware: two deterministic runs are identical",
                    same,
                    "identical" if same else f"differs in {differing}",
                    required=False,
                )
                looks.append(firmware_no_trace_look())
    except Exception as error:
        record("check script completed", False, repr(error))
        traceback.print_exc()
    verdict = write_report(gate_sessions, looks, firmware_runs)
    print(f"VERDICT: {verdict}", flush=True)
    return 0 if verdict == "PASS" else 1


sys.exit(main())
