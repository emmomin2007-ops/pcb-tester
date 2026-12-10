"""Put the end-to-end runs of all machines and the window check side by side.

Reads artifacts/*/end-to-end-<label>.json and artifacts/*/window-check.json and writes
end-to-end-comparison.md and end-to-end-comparison.json in --out-dir. Never fails: a missing
report is written down as missing.
"""
import argparse
import json
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--artifacts", required=True)
parser.add_argument("--out-dir", required=True)
parser.add_argument("--labels", default="linux,linux-tcp,windows,windows-kicad10", help="the machines to put side by side")
parser.add_argument("--out-name", default="end-to-end-comparison")
parser.add_argument("--no-window", action="store_true", help="leave out the section about the real window on Windows")
ARGS = parser.parse_args()

LABELS = tuple(label for label in ARGS.labels.split(",") if label)
RUNS = ("deterministic", "deterministic-again", "deterministic-stderr-trace", "default", "default-stderr-trace", "real-time",
        "path-with-accents", "path-with-greek", "user-with-accents", "user-with-accents-junctions", "built-here")
SHORT_RUNS = ("path-with-accents", "path-with-greek", "user-with-accents", "user-with-accents-junctions")


def load(name):
    for path in sorted(Path(ARGS.artifacts).glob(f"*/{name}")):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return None


def same_simulation(one, other):
    """The same events of the board at the same instants and the same serial lines in the same order, when the
    two lists are not the same line for line (a serial line gets the instant at which it was read)."""
    keys = ("board_events_sha256", "serial_text_sha256")
    return bool(one) and bool(other) and all(one.get(key) and one.get(key) == other.get(key) for key in keys)


def main():
    out_dir = Path(ARGS.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    reports = {label: load(f"end-to-end-{label}.json") for label in LABELS}
    window = None if ARGS.no_window else load("window-check.json")
    present = [label for label in LABELS if reports[label]]
    lines = ["# PCBSim end to end: the same steps on every machine", ""]
    verdicts = {}

    # 1. The same firmware image, deterministic mode: the same events everywhere.
    digests = {label: reports[label]["runs"].get("deterministic", {}).get("events_sha256") for label in present}
    counts = {label: reports[label]["runs"].get("deterministic", {}).get("events") for label in present}
    usable = {label: digest for label, digest in digests.items() if digest and counts.get(label)}
    same_everywhere = len(usable) == len(LABELS) and len(set(usable.values())) == 1
    verdicts["deterministic_events_identical_on_all_machines"] = same_everywhere
    first = reports[present[0]]["runs"].get("deterministic", {}) if present else {}
    same_simulation_everywhere = len(usable) == len(LABELS) and all(
        same_simulation(first, reports[label]["runs"].get("deterministic", {})) for label in present[1:])
    verdicts["deterministic_same_simulation_on_all_machines"] = same_everywhere or same_simulation_everywhere
    lines.append(f"- Machines with a report: {', '.join(present) or 'none'}.")
    if same_everywhere:
        outcome = f"**identical on all {len(LABELS)} machines**"
    elif same_simulation_everywhere:
        outcome = (f"**the same LED changes at the same instants and the same serial lines on all {len(LABELS)} machines** "
                   "(a serial line was read at another moment: see the table)")
    else:
        outcome = "NOT the same on all machines (see the table)"
    lines.append("- Same firmware image, deterministic mode, event list (LED changes and serial lines with their times): " + outcome + ".")
    repeat = {label: reports[label]["runs"].get("deterministic-again", {}).get("events_sha256") == digests.get(label) for label in present}
    verdicts["second_run_identical"] = repeat
    lines.append("- A second run on the same machine gives the same events: " + ", ".join(f"{label} {'yes' if ok else 'NO'}" for label, ok in repeat.items()) + ".")

    # 2. Windows: the named pipe against the old stderr trace.
    for label in ("windows", "windows-kicad10"):
        if not reports.get(label):
            continue
        runs = reports[label]["runs"]
        new, old = runs.get("deterministic"), runs.get("deterministic-stderr-trace")
        if new and old:
            same = new["events_sha256"] == old["events_sha256"]
            verdicts[f"{label}_trace_paths_same_events"] = same
            lines.append(f"- {label}: register trace through the named pipe {new['wall_seconds']} s, through stderr (the old way) "
                         f"{old['wall_seconds']} s for the same simulated time; events {'identical' if same else 'DIFFERENT'}.")
    # Folders with spaces, accents and Greek letters (and on Windows a whole user profile like that): the
    # one-second deterministic runs must all work and give the same events.
    short = {f"{label} {name}": reports[label]["runs"][name] for label in present for name in SHORT_RUNS if name in reports[label]["runs"]}
    short_ok = bool(short) and all(run["exit_code"] == 0 and run["peripheral_events"] for run in short.values())
    short_same = len({run["events_sha256"] for run in short.values()}) == 1
    verdicts["folders_with_accents_work_everywhere"] = short_ok and short_same
    lines.append(f"- Folders with spaces, accents and Greek letters ({len(short)} runs on {len(present)} machines): "
                 + ("**all work and give the same events**" if short_ok and short_same else "NOT all working (see the table)") + ".")
    built = {label: reports[label]["runs"].get("built-here") for label in present if reports[label]["runs"].get("built-here")}
    for label, run in built.items():
        reference = reports[label]["runs"].get("deterministic", {})
        same = run.get("events_sha256") == reference.get("events_sha256")
        verdicts[f"{label}_built_here_same_events_as_reference_image"] = same
        verdicts[f"{label}_built_here_same_simulation_as_reference_image"] = same or same_simulation(run, reference)
        if same:
            outcome = "events identical to the reference image's"
        elif same_simulation(run, reference):
            outcome = "the same LED changes at the same instants and the same serial lines as the reference image (a serial line was read at another moment)"
        else:
            outcome = "events different from the reference image's"
        lines.append(f"- {label}: firmware compiled on that machine by PCBSim, exit code {run['exit_code']}, {run['peripheral_events']} LED changes, "
                     f"{outcome}.")

    lines += ["", "## Runs", "", "| Run | " + " | ".join(LABELS) + " |", "|---|" + "---|" * len(LABELS)]
    for run_name in RUNS:
        cells = []
        for label in LABELS:
            run = (reports.get(label) or {}).get("runs", {}).get(run_name)
            if not run:
                cells.append("")
                continue
            cells.append(f"exit {run['exit_code']}, {run['peripheral_events']} LED, {run['serial_lines']} serial, "
                         f"`{run['events_sha256'][:10]}`, {run['wall_seconds']} s")
        lines.append(f"| {run_name} | " + " | ".join(cells) + " |")
    lines += ["", "Each cell: exit code, LED changes, serial lines, digest of the event list, wall-clock seconds.", ""]

    lines += ["## Pace and where the time goes (PCBSim's own numbers)", ""]
    for label in present:
        for run_name in ("deterministic", "deterministic-stderr-trace", "default", "real-time"):
            run = reports[label]["runs"].get(run_name)
            if run and run.get("pace"):
                lines.append(f"- {label}, {run_name}: {run['pace']}")
                for profile_line in run.get("profile", [])[1:4]:
                    lines.append(f"  - {profile_line.strip()}")
    lines.append("")

    lines += ["## Tools PCBSim found by itself (pcbsim verificar)", ""]
    for label in present:
        lines += [f"**{label}** (exit code {reports[label]['verificar']['exit_code']})", "", "```", reports[label]["verificar"]["text"], "```", ""]

    if not ARGS.no_window:
        lines += ["## The real window on Windows", ""]
        if window is None:
            lines.append("No report from the window check.")
            verdicts["window_check"] = None
        else:
            verdicts["window_check_problems"] = window["problems"]
            lines.append("Problems: " + ("none." if not window["problems"] else ""))
            lines += [f"- {problem}" for problem in window["problems"]]
            lines.append("")
            for key, value in window["facts"].items():
                text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
                if len(text) > 400:
                    text = text[:400] + " ..."
                lines.append(f"- {key}: {text}")
        lines.append("")

    (out_dir / f"{ARGS.out_name}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out_dir / f"{ARGS.out_name}.json").write_text(json.dumps(verdicts, indent=1, ensure_ascii=False), encoding="utf-8")
    print("\n".join(lines[:14]))


if __name__ == "__main__":
    main()
