"""Run PCBSim's own tests, unchanged, and record the outcome of every single test.

One pytest process per test file. A test that hangs or crashes the interpreter is recorded,
left out, and the rest of the file is run again, so one bad test never hides the others.
Nothing in PCBSim or in its tests is modified.

Outputs in --report-dir:
  tests-<label>.json   every test with outcome, duration and message
  tests-<label>.md     summary per file and the list of tests that did not pass
  tests-<label>-logs.txt   the end of each pytest log
"""
import argparse
import json
import os
import platform
import signal
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--label", required=True)
parser.add_argument("--report-dir", required=True)
parser.add_argument("--tests-dir", default="tests")
parser.add_argument("--per-test-timeout", type=float, default=180.0)
parser.add_argument("--per-file-timeout", type=float, default=1500.0)
parser.add_argument("--max-reruns", type=int, default=12)
parser.add_argument("--official-qemu", default="", help="Espressif's unpatched QEMU, for the tests that only run with it")
parser.add_argument("--pytest-command", default="", help="JSON list replacing [python, -m, pytest]; for dry runs only")
ARGS = parser.parse_args()

SCRIPTS_DIR = Path(__file__).resolve().parent
REPORT_DIR = Path(ARGS.report_dir).resolve()
WORK_DIR = REPORT_DIR / "work"
PYTEST = json.loads(ARGS.pytest_command) if ARGS.pytest_command else [sys.executable, "-m", "pytest"]
QEMU_NAMES = ("qemu-system-xtensa.exe", "qemu-system-xtensa")
POPEN_OPTIONS = {"start_new_session": True} if os.name != "nt" else {}


def kill_tree(process):
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
    try:
        process.wait(timeout=30)
    except subprocess.TimeoutExpired:
        process.kill()


def named_processes(pattern, kill=True, ignore_case=False):
    """How many processes have this text in their name (POSIX), ending them when asked.

    By process name, not by command line: this runner's own command line contains the path of the
    official QEMU. Linux keeps 15 characters of a name and macOS 16, so the text is the start of the
    name and is not compared as a whole word.
    """
    options = ["-i"] if ignore_case else []
    listing = subprocess.run(["pgrep", *options, pattern], capture_output=True, text=True)
    count = sum(1 for line in listing.stdout.split() if line.isdigit())
    if count and kill:
        subprocess.run(["pkill", "-9", *options, pattern], capture_output=True)
    return count


def leftover_qemu(kill=True):
    """QEMU processes still alive after a test file finished (PCBSim should leave none)."""
    count = 0
    try:
        if os.name == "nt":
            listing = subprocess.run(["tasklist", "/FI", "IMAGENAME eq qemu-system-xtensa.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace")
            count = sum(1 for line in listing.stdout.splitlines() if "qemu-system-xtensa" in line)
            if count and kill:
                subprocess.run(["taskkill", "/F", "/IM", "qemu-system-xtensa.exe"], capture_output=True)
        else:
            count = named_processes("qemu-system-xte", kill)
    except (OSError, ValueError):
        pass
    return count


def leftover_renode(kill=True):
    """Renode processes still alive after a test file finished."""
    count = 0
    try:
        if os.name == "nt":
            listing = subprocess.run(["tasklist", "/FI", "IMAGENAME eq renode.exe", "/FO", "CSV", "/NH"], capture_output=True, text=True, errors="replace")
            count = sum(1 for line in listing.stdout.splitlines() if "renode" in line.lower())
            if count and kill:
                subprocess.run(["taskkill", "/F", "/T", "/IM", "renode.exe"], capture_output=True)
        else:
            count = named_processes("renode", kill, ignore_case=True)
    except (OSError, ValueError):
        pass
    return count


def read_progress(path):
    events = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
    except OSError:
        pass
    return events


def outcomes_from(events):
    """Final outcome per test from the plugin's events, plus the test that was running last."""
    phases, order, running = {}, [], None
    for event in events:
        nodeid = event.get("nodeid")
        if event["event"] == "start":
            running = nodeid
            if nodeid not in phases:
                phases[nodeid] = {}
                order.append(nodeid)
        elif event["event"] == "report":
            if nodeid not in phases:
                phases[nodeid] = {}
                order.append(nodeid)
            phases[nodeid][event["when"]] = event
        elif event["event"] == "finish" and running == nodeid:
            running = None
    results = {}
    for nodeid in order:
        reports = phases[nodeid]
        if nodeid == running and "call" not in reports and reports.get("setup", {}).get("outcome") != "skipped":
            continue  # did not finish: the caller decides whether it hung or crashed
        setup, call, teardown = reports.get("setup"), reports.get("call"), reports.get("teardown")
        duration = sum(report.get("duration", 0.0) for report in reports.values())
        if setup and setup["outcome"] == "failed":
            outcome, message = "error", setup["message"]
        elif setup and setup["outcome"] == "skipped":
            outcome, message = "skipped", setup["message"]
        elif call:
            outcome, message = call["outcome"], call["message"]
            if outcome == "passed" and teardown and teardown["outcome"] == "failed":
                outcome, message = "error", teardown["message"]
        else:
            continue
        results[nodeid] = {"nodeid": nodeid, "outcome": outcome, "duration": round(duration, 3), "message": message}
    return results, running


def run_file(test_file):
    """Run one test file, again and again without the tests that hung or crashed, until it finishes."""
    relative = test_file.as_posix()
    results, notes, log_tail = {}, [], ""
    deselected = []
    file_started = time.time()
    attempts = 0
    while attempts <= ARGS.max_reruns:
        attempts += 1
        progress = WORK_DIR / f"{test_file.stem}-{attempts}.jsonl"
        log_path = WORK_DIR / f"{test_file.stem}-{attempts}.log"
        command = [
            *PYTEST, relative, "-p", "pcbsim_ci_plugin", "-p", "no:cacheprovider", "-q", "-rs", "--tb=short",
            f"--junitxml={WORK_DIR / (test_file.stem + '-' + str(attempts) + '.xml')}",
        ]
        for nodeid in deselected:
            command += ["--deselect", nodeid]
        environment = dict(os.environ)
        environment["PYTHONPATH"] = os.pathsep.join(filter(None, [str(SCRIPTS_DIR), environment.get("PYTHONPATH", "")]))
        environment["PCBSIM_CI_PROGRESS"] = str(progress)
        environment["PYTHONUNBUFFERED"] = "1"
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        with open(log_path, "wb") as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=environment, **POPEN_OPTIONS)
            last_size, last_change, stopped = -1, time.time(), None
            while process.poll() is None:
                time.sleep(1.0)
                size = progress.stat().st_size if progress.exists() else 0
                if size != last_size:
                    last_size, last_change = size, time.time()
                if time.time() - last_change > ARGS.per_test_timeout:
                    stopped = "timeout"
                elif time.time() - file_started > ARGS.per_file_timeout:
                    stopped = "file-timeout"
                if stopped:
                    kill_tree(process)
                    break
        exit_code = process.returncode
        events = read_progress(progress)
        finished, running = outcomes_from(events)
        known_before = len(results)
        for nodeid, result in finished.items():
            results.setdefault(nodeid, result)
        for event in events:
            already_noted = any(note.get("kind") == "collect-error" and note.get("nodeid") == event.get("nodeid") for note in notes)
            if event["event"] == "collect-error" and not already_noted:
                notes.append({"kind": "collect-error", "nodeid": event.get("nodeid"), "message": event.get("message", "")[-3000:]})
        try:
            log_tail = log_path.read_bytes()[-6000:].decode("utf-8", "replace")
        except OSError:
            log_tail = ""
        session_finished = any(event["event"] == "session-finish" for event in events)

        if stopped == "file-timeout":
            notes.append({"kind": "file-timeout", "message": f"stopped after {ARGS.per_file_timeout:.0f} s for the whole file"})
            break
        if stopped == "timeout" or not session_finished:
            kind = "timeout" if stopped == "timeout" else "crashed"
            if running and running not in results:
                detail = (
                    f"no progress for {ARGS.per_test_timeout:.0f} s; the test was stopped"
                    if kind == "timeout"
                    else f"the Python process ended during this test (exit code {exit_code})"
                )
                results[running] = {"nodeid": running, "outcome": kind, "duration": None, "message": detail + "\n" + log_tail[-1500:]}
            if len(results) > known_before:
                # Something new was learned: run the file again without the tests already known.
                deselected = sorted(set(deselected) | set(results))
                continue
            notes.append({"kind": kind, "message": f"pytest ended without finishing and without progress (exit code {exit_code})\n{log_tail[-2500:]}"})
            break
        break  # the session finished normally
    return {
        "file": relative,
        "attempts": attempts,
        "seconds": round(time.time() - file_started, 1),
        "results": list(results.values()),
        "notes": notes,
        "leftover_qemu_processes": leftover_qemu(),
        "leftover_renode_processes": leftover_renode(),
        "log_tail": log_tail,
    }


def rerun_with_official_qemu(files):
    """One upstream test checks that PCBSim still works with Espressif's unpatched QEMU, and skips
    itself when the QEMU it finds has the patch. Run it again with PCBSIM_QEMU pointing to the official one."""
    official = ARGS.official_qemu
    if not official or not Path(official).is_file():
        return
    for entry in files:
        for result in entry["results"]:
            if result["outcome"] != "skipped" or "tem o patch" not in (result.get("message") or ""):
                continue
            stem = f"official-qemu-{len(list(WORK_DIR.glob('official-qemu-*.jsonl')))}"
            progress = WORK_DIR / f"{stem}.jsonl"
            environment = dict(os.environ, PCBSIM_QEMU=official, PCBSIM_CI_PROGRESS=str(progress), PYTHONUNBUFFERED="1", PYTHONDONTWRITEBYTECODE="1")
            environment["PYTHONPATH"] = os.pathsep.join(filter(None, [str(SCRIPTS_DIR), os.environ.get("PYTHONPATH", "")]))
            command = [*PYTEST, result["nodeid"], "-p", "pcbsim_ci_plugin", "-p", "no:cacheprovider", "-q", "--tb=short"]
            with open(WORK_DIR / f"{stem}.log", "wb") as log:
                process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=environment, **POPEN_OPTIONS)
                try:
                    process.wait(timeout=ARGS.per_test_timeout)
                except subprocess.TimeoutExpired:
                    kill_tree(process)
            finished, _ = outcomes_from(read_progress(progress))
            again = finished.get(result["nodeid"])
            if again:
                note = "(run again with Espressif's official QEMU) "
                result.update(outcome=again["outcome"], duration=again["duration"], message=(note + (again["message"] or "")).strip())
            entry["leftover_qemu_processes"] += leftover_qemu()


def capture(command, timeout=120):
    try:
        completed = subprocess.run(command, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return completed.returncode, (completed.stdout + completed.stderr).decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired) as error:
        return None, repr(error)


def describe_tools():
    names = ("PCBSIM_QEMU", "PCBSIM_QEMU_ENTRADAS", "PCBSIM_KICAD_CLI", "PCBSIM_NGSPICE", "PCBSIM_NGSPICE_CM", "PCBSIM_PIO",
             "PCBSIM_RENODE", "PCBSIM_RENODE_ELF", "PCBSIM_LIGACAO", "CC")
    tools = {"environment": {name: os.environ.get(name) for name in names}}
    if os.environ.get("PCBSIM_QEMU_ENTRADAS"):
        tools["qemu_version"] = capture([os.environ["PCBSIM_QEMU_ENTRADAS"], "--version"])[1].splitlines()[:1]
    # The kicad-cli that PCBSim itself finds (on Windows it is not on the PATH).
    found = capture([sys.executable, "-c", "from pcbsim import kicad; print(kicad.find_kicad_cli() or '')"])[1].strip().splitlines()[-1:]
    kicad_cli = found[0] if found and found[0] else "kicad-cli"
    tools["kicad_cli"] = kicad_cli
    tools["kicad_cli_version"] = capture([kicad_cli, "version"])[1][:200]
    tools["ngspice"] = capture(
        [sys.executable, "-c", "from pcbsim import spice; s = spice.Ngspice.carregar(); print(s.versao, '| bridge:', 'yes' if s.ponte is not None else 'no')"]
    )[1].strip().splitlines()[-1:]
    tools["pcbsim_verificar"] = capture([sys.executable, "-m", "pcbsim", "verificar"])[1][-2500:]
    return tools


def main():
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    test_files = sorted(Path(ARGS.tests_dir).glob("test_*.py"))
    leftover_qemu()
    files = []
    for index, test_file in enumerate(test_files, 1):
        outcome = run_file(test_file)
        counts = Counter(result["outcome"] for result in outcome["results"])
        print(f"[{index:>2}/{len(test_files)}] {outcome['file']:<44} {dict(counts)} {outcome['seconds']} s"
              f"{' notes: ' + str([note['kind'] for note in outcome['notes']]) if outcome['notes'] else ''}", flush=True)
        files.append(outcome)
    rerun_with_official_qemu(files)

    tests = [dict(result, file=entry["file"]) for entry in files for result in entry["results"]]
    totals = Counter(test["outcome"] for test in tests)
    report = {
        "label": ARGS.label,
        "platform": sys.platform,
        "python": sys.version.split()[0],
        "machine": platform.platform(),
        "tools": describe_tools(),
        "totals": dict(totals),
        "test_count": len(tests),
        "files": [
            {
                "file": entry["file"],
                "attempts": entry["attempts"],
                "seconds": entry["seconds"],
                "counts": dict(Counter(result["outcome"] for result in entry["results"])),
                "notes": entry["notes"],
                "leftover_qemu_processes": entry["leftover_qemu_processes"],
                "leftover_renode_processes": entry["leftover_renode_processes"],
            }
            for entry in files
        ],
        "tests": tests,
    }
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / f"tests-{ARGS.label}.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    (REPORT_DIR / f"tests-{ARGS.label}-logs.txt").write_text(
        "\n".join(f"{'=' * 20} {entry['file']} {'=' * 20}\n{entry['log_tail']}" for entry in files), encoding="utf-8"
    )

    outcomes = ["passed", "failed", "error", "skipped", "timeout", "crashed", "xfailed", "xpassed"]
    lines = [
        f"# PCBSim tests on {ARGS.label}: {len(tests)} tests",
        "",
        ", ".join(f"{totals.get(name, 0)} {name}" for name in outcomes if totals.get(name)),
        "",
        f"Python {report['python']} on {report['machine']}.",
        "",
        "| File | " + " | ".join(outcomes[:6]) + " | notes |",
        "|---|" + "---|" * 7,
    ]
    for entry in report["files"]:
        cells = " | ".join(str(entry["counts"].get(name, "")) for name in outcomes[:6])
        notes = ", ".join(note["kind"] for note in entry["notes"])
        if entry["leftover_qemu_processes"]:
            notes = (notes + ", " if notes else "") + f"{entry['leftover_qemu_processes']} QEMU left running"
        if entry["leftover_renode_processes"]:
            notes = (notes + ", " if notes else "") + f"{entry['leftover_renode_processes']} Renode left running"
        lines.append(f"| {entry['file']} | {cells} | {notes} |")
    lines += ["", "## Tests that did not pass (skips excluded)", ""]
    for test in tests:
        if test["outcome"] not in ("passed", "skipped", "xfailed"):
            first_line = (test["message"] or "").strip().splitlines()[0][:220] if test["message"] else ""
            lines.append(f"- `{test['nodeid']}` {test['outcome']}: {first_line}")
    markdown = "\n".join(lines) + "\n"
    (REPORT_DIR / f"tests-{ARGS.label}.md").write_text(markdown, encoding="utf-8")
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines[:60]) + "\n")
    print(f"TOTAL {len(tests)} tests: {dict(totals)}", flush=True)
    return 0 if tests else 1


sys.exit(main())
