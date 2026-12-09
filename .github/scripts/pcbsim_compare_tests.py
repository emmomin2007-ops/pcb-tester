"""Compare PCBSim's test results on the Linux reference with native Windows.

The useful output is the list of tests that pass on Linux and do not pass on Windows,
grouped by cause: that list is the work the port has to do.
"""
import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--linux", required=True)
parser.add_argument("--windows", required=True)
parser.add_argument("--out-dir", required=True)
parser.add_argument("--left-name", default="Linux", help="name of the reference platform in the report")
parser.add_argument("--right-name", default="Windows", help="name of the platform being compared")
parser.add_argument("--out-name", default="tests-comparison")
ARGS = parser.parse_args()
LEFT, RIGHT = ARGS.left_name, ARGS.right_name

# First match wins. Each cause is something concrete the port has to deal with.
CAUSES = [
    ("UNIX sockets (Python on Windows has none)", r"AF_UNIX"),
    ("QEMU not reachable over its sockets", r"porta s.rie a tempo|n.o consegui falar com o QEMU|QMP n.o respondeu|QMP fechou"),
    ("hard-coded /tmp or POSIX path", r"[\\/]tmp[\\/'\"]|No such file or directory: '/|\[WinError 3\]"),
    ("runs a shell script or a file Windows cannot execute", r"WinError 193|not a valid Win32|WinError 2\].*(pio|sh)|Exec format|/bin/sh|bash"),
    ("text encoding (Windows default is not UTF-8)", r"UnicodeDecodeError|UnicodeEncodeError|charmap|cp1252|codec can't"),
    ("file locked or still open (Windows refuses to delete or move it)", r"WinError 32|WinError 5\]|being used by another process|PermissionError|Access is denied"),
    ("file permissions (chmod, executable bit)", r"chmod|0o755|S_IX|executable"),
    ("path separators or drive letters", r"\\\\\\\\|PureWindowsPath|WindowsPath\(|as_posix|[A-Za-z]:[\\/]{1,2}[^ ]*.*!=|file:///"),
    ("ngspice library or its code models", r"ngspice|libngspice|codemodel|\.cm\b|ErroSpice"),
    ("C bridge for ngspice", r"ponte"),
    ("kicad-cli", r"kicad-cli|KicadError"),
    ("line endings (CRLF)", r"\\r\\n|CRLF"),
    ("signals or process control", r"SIGKILL|SIGTERM|signal\.|os\.kill|killpg|start_new_session"),
    ("test hung and was stopped", r"no progress for"),
    ("interpreter crashed", r"Python process ended"),
]


def load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"could not read {path}: {error!r}")
        return None


def cause_of(test):
    if test["outcome"] == "timeout":
        return "test hung and was stopped"
    if test["outcome"] == "crashed":
        return "interpreter crashed"
    message = test.get("message") or ""
    for name, pattern in CAUSES:
        if re.search(pattern, message):
            return name
    if test["outcome"] == "not-importable":
        return "test file cannot be imported on Windows"
    return "other (read the message)"


def first_line(test, limit=230):
    message = (test.get("message") or "").strip()
    lines = [line.strip() for line in message.splitlines() if line.strip()]
    return (lines[0] if lines else "")[:limit].replace("|", "/")


linux, windows = load(ARGS.linux), load(ARGS.windows)
linux_tests = {test["nodeid"]: test for test in (linux or {}).get("tests", [])}
windows_tests = {test["nodeid"]: test for test in (windows or {}).get("tests", [])}

# A test file that cannot even be imported on Windows has no test results there:
# count its tests as not passing, with the import error as the message.
windows_import_errors = {
    entry["file"]: note.get("message", "")
    for entry in (windows or {}).get("files", [])
    for note in entry.get("notes", [])
    if note.get("kind") == "collect-error"
}
for nodeid, test in linux_tests.items():
    file_name = nodeid.split("::")[0]
    if nodeid not in windows_tests and file_name in windows_import_errors:
        windows_tests[nodeid] = {
            "nodeid": nodeid,
            "outcome": "not-importable",
            "message": "the test file cannot be imported on Windows: " + windows_import_errors[file_name][-1500:],
        }
all_ids = sorted(set(linux_tests) | set(windows_tests))
GOOD = {"passed", "xfailed"}

pairs = Counter()
to_port, broken_both, windows_only_pass, skipped_both, only_one_side = [], [], [], [], []
for nodeid in all_ids:
    on_linux, on_windows = linux_tests.get(nodeid), windows_tests.get(nodeid)
    linux_outcome = on_linux["outcome"] if on_linux else "not run"
    windows_outcome = on_windows["outcome"] if on_windows else "not run"
    pairs[(linux_outcome, windows_outcome)] += 1
    if on_linux is None or on_windows is None:
        only_one_side.append((nodeid, linux_outcome, windows_outcome))
    elif linux_outcome in GOOD and windows_outcome not in GOOD:
        to_port.append(on_windows)
    elif linux_outcome not in GOOD and windows_outcome in GOOD:
        windows_only_pass.append((on_linux, on_windows))
    elif linux_outcome == "skipped" and windows_outcome == "skipped":
        skipped_both.append((on_linux, on_windows))
    elif linux_outcome not in GOOD and windows_outcome not in GOOD:
        broken_both.append((on_linux, on_windows))

by_cause = defaultdict(list)
for test in to_port:
    by_cause["skipped on Windows only: " + first_line(test, 120) if test["outcome"] == "skipped" else cause_of(test)].append(test)

per_file = defaultdict(lambda: {"linux": Counter(), "windows": Counter()})
for nodeid in all_ids:
    file_name = nodeid.split("::")[0]
    if nodeid in linux_tests:
        per_file[file_name]["linux"][linux_tests[nodeid]["outcome"]] += 1
    if nodeid in windows_tests:
        per_file[file_name]["windows"][windows_tests[nodeid]["outcome"]] += 1


def totals_text(report):
    totals = (report or {}).get("totals", {})
    return ", ".join(f"{count} {name}" for name, count in sorted(totals.items(), key=lambda item: -item[1])) or "no results"


def short(counter):
    order = ["passed", "failed", "error", "skipped", "timeout", "crashed", "xfailed", "xpassed"]
    return " ".join(f"{counter[name]} {name}" for name in order if counter.get(name)) or "-"


lines = [
    f"# PCBSim tests: {LEFT} (reference) versus {RIGHT}",
    "",
    f"- {LEFT}: {(linux or {}).get('test_count')} tests: {totals_text(linux)}",
    f"- {RIGHT}: {(windows or {}).get('test_count')} tests: {totals_text(windows)}",
    f"- Pass on {LEFT} but not on {RIGHT}: **{len(to_port)}**",
    f"- Do not pass on either: {len(broken_both)}. Skipped on both: {len(skipped_both)}. Pass only on {RIGHT}: {len(windows_only_pass)}.",
    "",
    f"## Why the {RIGHT}-only failures happen",
    "",
    "| Cause | Tests |",
    "|---|---|",
]
for cause, tests in sorted(by_cause.items(), key=lambda item: -len(item[1])):
    lines.append(f"| {cause} | {len(tests)} |")

lines += ["", "## Per test file", "", f"| File | {LEFT} | {RIGHT} |", "|---|---|---|"]
for file_name in sorted(per_file):
    lines.append(f"| {file_name} | {short(per_file[file_name]['linux'])} | {short(per_file[file_name]['windows'])} |")

lines += ["", f"## Tests that pass on {LEFT} and not on {RIGHT}", ""]
for cause, tests in sorted(by_cause.items(), key=lambda item: -len(item[1])):
    lines += [f"### {cause} ({len(tests)})", ""]
    for test in tests:
        lines.append(f"- `{test['nodeid']}` {test['outcome']}: {first_line(test)}")
    lines.append("")

lines += ["## Tests that do not pass on either platform", ""]
for on_linux, on_windows in broken_both:
    lines.append(f"- `{on_linux['nodeid']}` {LEFT} {on_linux['outcome']}: {first_line(on_linux, 140)} / {RIGHT} {on_windows['outcome']}: {first_line(on_windows, 140)}")
if windows_only_pass:
    lines += ["", f"## Tests that pass only on {RIGHT}", ""]
    for on_linux, on_windows in windows_only_pass:
        lines.append(f"- `{on_linux['nodeid']}` {LEFT} {on_linux['outcome']}: {first_line(on_linux, 200)}")
lines += ["", "## Skipped on both platforms (not covered by this run)", ""]
reasons = Counter(first_line(on_linux, 160) for on_linux, _ in skipped_both)
for reason, count in reasons.most_common():
    lines.append(f"- {count} tests: {reason}")
if only_one_side:
    lines += ["", "## Collected on one platform only", ""]
    for nodeid, linux_outcome, windows_outcome in only_one_side:
        lines.append(f"- `{nodeid}` {LEFT} {linux_outcome}, {RIGHT} {windows_outcome}")
lines += ["", "## File-level notes", ""]
for label, report in ((LEFT, linux), (RIGHT, windows)):
    for entry in (report or {}).get("files", []):
        for note in entry.get("notes", []):
            lines.append(f"- {label} {entry['file']}: {note['kind']}: {(note.get('message') or '').strip().splitlines()[0][:200] if note.get('message') else ''}")
        if entry.get("leftover_qemu_processes"):
            lines.append(f"- {label} {entry['file']}: {entry['leftover_qemu_processes']} QEMU process(es) were still running after the file finished")
lines += ["", "## Tools used", ""]
for label, report in ((LEFT, linux), (RIGHT, windows)):
    tools = (report or {}).get("tools", {})
    lines.append(f"- {label}: Python {(report or {}).get('python')}, QEMU {tools.get('qemu_version')}, kicad-cli {tools.get('kicad_cli_version')!r}, ngspice {tools.get('ngspice')!r}")
    lines.append(f"  - variables: {tools.get('environment')}")
markdown = "\n".join(lines) + "\n"

out_dir = Path(ARGS.out_dir)
out_dir.mkdir(parents=True, exist_ok=True)
(out_dir / f"{ARGS.out_name}.md").write_text(markdown, encoding="utf-8")
(out_dir / f"{ARGS.out_name}.json").write_text(
    json.dumps(
        {
            "linux_totals": (linux or {}).get("totals"),
            "windows_totals": (windows or {}).get("totals"),
            "pairs": [{"linux": key[0], "windows": key[1], "tests": count} for key, count in sorted(pairs.items(), key=lambda item: -item[1])],
            "to_port": [{"nodeid": test["nodeid"], "outcome": test["outcome"], "cause": cause_of(test), "message": (test.get("message") or "")[:1500]} for test in to_port],
            "causes": {cause: len(tests) for cause, tests in by_cause.items()},
            "broken_on_both": [on_linux["nodeid"] for on_linux, _ in broken_both],
            "pass_only_on_windows": [on_linux["nodeid"] for on_linux, _ in windows_only_pass],
        },
        indent=1,
    ),
    encoding="utf-8",
)
print("\n".join(lines[:70]))
sys.exit(0)
