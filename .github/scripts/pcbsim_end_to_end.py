"""PCBSim end to end, through its own command line, the way a user runs it.

  1. "pcbsim verificar": which tools PCBSim finds on this machine, with no settings.
  2. examples/blink with a known firmware image, deterministic mode: the list of events
     (LED changes and serial lines, with their virtual times) must be the same on every machine.
  3. The same on Windows with the old way of reading QEMU's register trace (stderr), to
     measure what the named pipe changes.
  4. Default mode (PCBSim's clock by steps) and plain real time: the LED must blink.
  5. With --build: firmware compiled on this machine by PCBSim (PlatformIO) and simulated.

Output in --out-dir: end-to-end-<label>.json and one text file per run.
"""
import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--label", required=True)
parser.add_argument("--out-dir", required=True)
parser.add_argument("--flash", default="", help="firmware image built once on Linux (the same bytes on every machine)")
parser.add_argument("--project", default="examples/blink")
parser.add_argument("--build", action="store_true", help="also compile the firmware here and simulate it")
parser.add_argument("--seconds", type=float, default=3.0, help="simulated seconds of the deterministic runs")
ARGS = parser.parse_args()

OUT_DIR = Path(ARGS.out_dir).resolve()
EVENT = re.compile(r"^\[\s*\d+[.,]\d+s\] ")


def pcbsim(arguments, timeout, extra_env=None):
    """Run "python -m pcbsim ..." and return (exit code, seconds, text). The text is UTF-8 on every system."""
    environment = dict(os.environ)
    environment.update(extra_env or {})
    started = time.time()
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "pcbsim", *arguments],
            capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL, env=environment,
        )
        code = completed.returncode
        raw = completed.stdout + b"\n--- stderr ---\n" + completed.stderr
    except subprocess.TimeoutExpired as error:
        code = "timeout"
        raw = (error.stdout or b"") + b"\n--- stderr ---\n" + (error.stderr or b"")
    seconds = round(time.time() - started, 1)
    try:
        text = raw.decode("utf-8")
        valid_utf8 = True
    except UnicodeDecodeError:
        text = raw.decode("utf-8", "replace")
        valid_utf8 = False
    return code, seconds, text.replace("\r\n", "\n"), valid_utf8


def leftover_qemu():
    try:
        if os.name == "nt":
            listing = subprocess.run(["tasklist", "/FI", "IMAGENAME eq qemu-system-xtensa.exe", "/FO", "CSV", "/NH"],
                                     capture_output=True, text=True, errors="replace")
            count = sum(1 for line in listing.stdout.splitlines() if "qemu-system-xtensa" in line)
            if count:
                subprocess.run(["taskkill", "/F", "/IM", "qemu-system-xtensa.exe"], capture_output=True)
            return count
        # By the start of the process name: Linux keeps 15 characters of it and macOS 16.
        listing = subprocess.run(["pgrep", "qemu-system-xte"], capture_output=True, text=True)
        count = sum(1 for line in listing.stdout.split() if line.isdigit())
        if count:
            subprocess.run(["pkill", "-9", "qemu-system-xte"], capture_output=True)
        return count
    except (OSError, ValueError):
        return 0


def simulate(name, options, timeout=900, extra_env=None, project=None):
    """One "pcbsim simular --sem-interface" run and what it printed."""
    arguments = ["simular", str(project or ARGS.project), "--sem-interface", "--serie", "--perfil", *options]
    code, seconds, text, valid_utf8 = pcbsim(arguments, timeout, extra_env)
    (OUT_DIR / f"end-to-end-{ARGS.label}-{name}.txt").write_text(text, encoding="utf-8")
    lines = text.split("\n--- stderr ---\n")[0].splitlines()
    events = [line.rstrip() for line in lines if EVENT.match(line)]
    led_events = [line for line in events if "s\u00e9rie:" not in line]
    serial_events = [line for line in events if "s\u00e9rie:" in line]
    result = {
        "name": name,
        "options": options,
        "exit_code": code,
        "wall_seconds": seconds,
        "valid_utf8": valid_utf8,
        "events": len(events),
        "peripheral_events": len(led_events),
        "serial_lines": len(serial_events),
        "events_sha256": hashlib.sha256("\n".join(events).encode("utf-8")).hexdigest(),
        # The same list in two parts: the events of the board with their instants, and the serial lines in their
        # order, without the instant at which each one was read (see pcbsim_events.py).
        "board_events_sha256": hashlib.sha256("\n".join(led_events).encode("utf-8")).hexdigest(),
        "serial_text_sha256": hashlib.sha256("\n".join(line.split("s\u00e9rie:", 1)[1].strip() for line in serial_events).encode("utf-8")).hexdigest(),
        "first_events": events[:12],
        "last_events": events[-4:],
        "clock": next((line for line in lines if line.startswith("Rel\u00f3gio:")), ""),
        "pace": next((line for line in lines if line.startswith("Ritmo:")), ""),
        "profile": [line.rstrip() for line in lines if line.startswith(("Perfil", "  QEMU", "  modelos", "  ngspice", "  fora"))],
        "summary": next((line for line in lines if line.startswith("Resumo")), ""),
        "stderr_tail": text.split("\n--- stderr ---\n")[-1].strip()[-1500:],
        "leftover_qemu_processes": leftover_qemu(),
    }
    print(f"{name:28} exit {code}, {seconds} s, {len(led_events)} peripheral events, {len(serial_events)} serial lines"
          f" | {result['pace']}", flush=True)
    return result


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    leftover_qemu()
    report = {"label": ARGS.label, "platform": sys.platform, "machine": platform.platform(), "python": sys.version.split()[0], "runs": {}}

    code, seconds, text, valid_utf8 = pcbsim(["verificar"], 300)
    report["verificar"] = {"exit_code": code, "valid_utf8": valid_utf8, "text": text.split("\n--- stderr ---\n")[0].strip()}
    print(report["verificar"]["text"], flush=True)

    duration = f"{ARGS.seconds:g}"
    if ARGS.flash and Path(ARGS.flash).is_file():
        flash = str(Path(ARGS.flash).resolve())
        report["flash_sha256"] = hashlib.sha256(Path(flash).read_bytes()).hexdigest()
        runs = report["runs"]
        runs["deterministic"] = simulate("deterministic", ["--flash", flash, "--deterministico", "--duracao", duration])
        runs["deterministic-again"] = simulate("deterministic-again", ["--flash", flash, "--deterministico", "--duracao", duration])
        if os.name == "nt":
            runs["deterministic-stderr-trace"] = simulate(
                "deterministic-stderr-trace", ["--flash", flash, "--deterministico", "--duracao", duration],
                extra_env={"PCBSIM_REGISTO": "stderr"},
            )
        runs["default"] = simulate("default", ["--flash", flash, "--duracao", "6"])
        if os.name == "nt":
            runs["default-stderr-trace"] = simulate("default-stderr-trace", ["--flash", flash, "--duracao", "6"], extra_env={"PCBSIM_REGISTO": "stderr"})
        runs["real-time"] = simulate("real-time", ["--flash", flash, "--tempo-real", "--duracao", "6"])
        # Folders as users have them: with a space and accents (a user called "Jos\u00e9 Silva"), and with
        # letters that the Windows code page of this machine does not have (Greek).
        for name, folder in (("path-with-accents", "Jos\u00e9 Silva"), ("path-with-greek", "\u03a9\u03bc\u03ad\u03b3\u03b1")):
            copy = OUT_DIR / "work" / folder / "blink"
            shutil.rmtree(copy, ignore_errors=True)
            shutil.copytree(ARGS.project, copy, ignore=shutil.ignore_patterns(".pcbsim", ".pio"))
            image = copy / "flash image.bin"
            shutil.copyfile(flash, image)
            runs[name] = simulate(name, ["--flash", str(image), "--deterministico", "--duracao", "1"], project=copy)
        if os.name == "nt":
            # A whole user like that: the profile (so the QEMU in ~/.pcbsim and the temporary files) and the project
            # are in "Jos\u00e9 \u03a9 Silva". First with Windows' short names when the disk has them, then only with junctions.
            profile = OUT_DIR / "work" / "Jos\u00e9 \u03a9 Silva"
            shutil.rmtree(profile, ignore_errors=True)
            shutil.copytree(Path.home() / ".pcbsim" / "qemu-pcbsim", profile / ".pcbsim" / "qemu-pcbsim")
            (profile / "Temp").mkdir(parents=True)
            project = profile / "Documents" / "pcbsim-placas" / "blink"
            shutil.copytree(ARGS.project, project, ignore=shutil.ignore_patterns(".pcbsim", ".pio"))
            image = project / "flash image.bin"
            shutil.copyfile(flash, image)
            environment = {"USERPROFILE": str(profile), "TEMP": str(profile / "Temp"), "TMP": str(profile / "Temp"),
                           "PCBSIM_ATALHOS": str(OUT_DIR / "work" / "atalhos")}
            options = ["--flash", str(image), "--deterministico", "--duracao", "1"]
            runs["user-with-accents"] = simulate("user-with-accents", options, project=project, extra_env=environment)
            runs["user-with-accents-junctions"] = simulate(
                "user-with-accents-junctions", options, project=project, extra_env=dict(environment, PCBSIM_CAMINHOS="juncao"))
    else:
        report["flash_sha256"] = None
        print("no reference firmware image: only the build is checked", flush=True)

    if ARGS.build:
        # A copy of the example, so that the build does not write into the checked-out project.
        copy = OUT_DIR / "work" / Path(ARGS.project).name
        shutil.rmtree(copy, ignore_errors=True)
        shutil.copytree(ARGS.project, copy, ignore=shutil.ignore_patterns(".pcbsim", ".pio"))
        report["runs"]["built-here"] = simulate("built-here", ["--deterministico", "--duracao", duration], timeout=2400, project=copy)
        images = sorted((copy / ".pcbsim").rglob("*.bin")) if (copy / ".pcbsim").is_dir() else []
        report["built_images"] = [
            {"file": image.relative_to(copy).as_posix(), "bytes": image.stat().st_size, "sha256": hashlib.sha256(image.read_bytes()).hexdigest()}
            for image in images
        ][:12]

    (OUT_DIR / f"end-to-end-{ARGS.label}.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    shutil.rmtree(OUT_DIR / "work", ignore_errors=True)
    failed = [name for name, run in report["runs"].items() if run["exit_code"] != 0 or not run["peripheral_events"]]
    print("runs that failed or showed no LED change:", failed or "none", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
