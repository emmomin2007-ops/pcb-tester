"""Compare what PCBSim answered about its example boards on two machines (pcbsim_examples_run.py).

Every kept file of one machine is put next to the same file of the other:
  identical            the same bytes (after the folders of each machine were taken out);
  same numbers         the same text or structure, numbers equal to within a tolerance (the largest
                       difference is written down, with the place where it is);
  different            another text, another structure, or a file that only one machine has.
A list of simulation events is compared as pcbsim_events.py explains: the events of the board must be
the same with the same instants, and the serial lines the same in the same order ("same simulation").
What a run printed after the compared instant is shown but not judged: a run does not stop at an exact instant.

Writes <out-name>.md and <out-name>.json in --out-dir. Never fails: a missing report is written down as missing.
"""
import argparse
import difflib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pcbsim_events  # noqa: E402  (beside this script)

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--left-report", required=True, help="examples-<label>.json of the reference machine")
parser.add_argument("--right-report", required=True)
parser.add_argument("--left-dir", required=True, help="its folder examples-<label>/")
parser.add_argument("--right-dir", required=True)
parser.add_argument("--left-name", default="macOS")
parser.add_argument("--right-name", default="Windows")
parser.add_argument("--out-dir", required=True)
parser.add_argument("--out-name", default="examples-comparison")
ARGS = parser.parse_args()
LEFT, RIGHT = ARGS.left_name, ARGS.right_name

# A number on its own, not the digits of a name such as R_0603, GPIO2 or 3V3.
NUMBER = re.compile(r"(?<![A-Za-z_0-9.,])[-+]?\d+(?:[.,]\d+)?(?:[eE][-+]?\d+)?(?![A-Za-z_0-9]|[.,]\d)")
FLOOR = 1e-9  # numbers smaller than this are compared as they are, not relative to their size
ROUNDING, SOLVER = 1e-9, 1e-6


def load(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        print(f"could not read {path}: {error!r}")
        return None


def gap(left, right):
    """How far apart two numbers are, relative to their size (absolute for very small numbers)."""
    return abs(left - right) / max(abs(left), abs(right), FLOOR)


class Outcome:
    """What the comparison of one file found."""

    def __init__(self):
        self.numbers = 0  # numbers that are not exactly equal
        self.largest = 0.0
        self.where = ""
        self.other = []  # differences that are not numbers

    def number(self, left, right, place):
        if left == right:
            return
        self.numbers += 1
        distance = gap(left, right)
        if distance >= self.largest:
            self.largest, self.where = distance, f"{place}: {left!r} / {right!r}"

    def kind(self):
        if self.other:
            return "different"
        if not self.numbers:
            return "identical"
        if self.largest <= ROUNDING:
            return "same numbers to 9 digits"
        if self.largest <= SOLVER:
            return "same numbers to 6 digits"
        return "numbers differ"


def compare_json(left, right, place, outcome):
    if isinstance(left, bool) or isinstance(right, bool) or left is None or right is None:
        if left is not right and left != right:
            outcome.other.append(f"{place}: {left!r} / {right!r}")
    elif isinstance(left, (int, float)) and isinstance(right, (int, float)):
        outcome.number(float(left), float(right), place)
    elif isinstance(left, dict) and isinstance(right, dict):
        for key in sorted(set(left) | set(right)):
            if key not in left or key not in right:
                outcome.other.append(f"{place}/{key}: only on {LEFT if key in left else RIGHT}")
            else:
                compare_json(left[key], right[key], f"{place}/{key}", outcome)
    elif isinstance(left, list) and isinstance(right, list):
        if len(left) != len(right):
            outcome.other.append(f"{place}: {len(left)} items / {len(right)} items")
        for index, (one, other) in enumerate(zip(left, right)):
            compare_json(one, other, f"{place}[{index}]", outcome)
    elif isinstance(left, str) and isinstance(right, str):
        if left != right:
            compare_line(left, right, place, outcome)
    elif left != right:
        outcome.other.append(f"{place}: {left!r} / {right!r}")


def as_number(text):
    return float(text.replace(",", "."))


def compare_line(left, right, place, outcome):
    """Two lines that are not the same: the same words with other numbers, or another text."""
    left_numbers, right_numbers = NUMBER.findall(left), NUMBER.findall(right)
    if NUMBER.sub("#", left) != NUMBER.sub("#", right) or len(left_numbers) != len(right_numbers):
        outcome.other.append(f"{place}: {left[:160]!r} / {right[:160]!r}")
        return
    for one, other in zip(left_numbers, right_numbers):
        if one != other:
            outcome.number(as_number(one), as_number(other), place)


def compare_text(left, right, outcome):
    left_lines, right_lines = left.splitlines(), right.splitlines()
    if len(left_lines) != len(right_lines):
        outcome.other.append(f"{len(left_lines)} lines / {len(right_lines)} lines")
    for number, (one, other) in enumerate(zip(left_lines, right_lines), 1):
        if one != other:
            compare_line(one, other, f"line {number}", outcome)


def compare_file(name, left_path, right_path):
    outcome = Outcome()
    if not left_path.is_file() or not right_path.is_file():
        outcome.other.append(f"only on {LEFT if left_path.is_file() else RIGHT}")
        return outcome, []
    left, right = left_path.read_text(encoding="utf-8"), right_path.read_text(encoding="utf-8")
    if left == right:
        return outcome, []
    if name.endswith(".json"):
        try:
            compare_json(json.loads(left), json.loads(right), "", outcome)
        except ValueError as error:
            outcome.other.append(f"not JSON: {error}")
    else:
        compare_text(left, right, outcome)
    lines = list(difflib.unified_diff(left.splitlines(), right.splitlines(), LEFT, RIGHT, lineterm="", n=1))
    return outcome, lines


def simulations(report):
    """{(example, run name): what examples-<label>.json says about it}"""
    found = {}
    for example, entry in ((report or {}).get("examples") or {}).items():
        for name, run in (entry.get("simulations") or {}).items():
            if isinstance(run, dict):
                found[(example, name)] = run
    return found


def read_lines(path):
    try:
        return path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None


def main():
    out_dir = Path(ARGS.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    left_report, right_report = load(ARGS.left_report), load(ARGS.right_report)
    left_dir, right_dir = Path(ARGS.left_dir), Path(ARGS.right_dir)
    names = sorted({path.relative_to(folder).as_posix() for folder in (left_dir, right_dir) if folder.is_dir()
                    for path in folder.rglob("*") if path.is_file()})
    # The events of a second run are kept only when they are not those of the first: they are evidence about
    # one machine, not an answer to put beside the other machine's.
    names = [name for name in names if not name.endswith("-events-second-run.txt")]
    left_runs, right_runs = simulations(left_report), simulations(right_report)

    rows, details, counts = [], [], {}
    for name in names:
        example, _, item = name.partition("/")
        if item.endswith("-events.txt"):
            continue  # the simulations have their own table
        outcome, diff = compare_file(name, left_dir / name, right_dir / name)
        kind = outcome.kind()
        if item.endswith("-after.txt") and kind != "identical":
            kind = "after the compared instant (not judged)"
        counts[kind] = counts.get(kind, 0) + 1
        note = ""
        if outcome.numbers:
            note = f"{outcome.numbers} numbers, largest difference {outcome.largest:.1e} ({outcome.where[:150]})"
        if outcome.other:
            note = (note + "; " if note else "") + f"{len(outcome.other)} other: {outcome.other[0][:200]}"
        rows.append((example, item, kind, note))
        if kind != "identical":
            details.append((name, kind, outcome, diff))

    # The simulations: the events of the board with their instants, the serial lines in their order.
    simulation_rows, simulation_verdicts, simulation_details = [], {}, []
    for key in sorted(set(left_runs) | set(right_runs)):
        example, run_name = key
        one, other = left_runs.get(key, {}), right_runs.get(key, {})
        stem = "simulation" if run_name == "as it is" else "simulation-" + run_name.split(":")[0].replace("with ", "")
        file_name = f"{example}/{one.get('events file') or other.get('events file') or stem + '-events.txt'}"
        left_lines, right_lines = read_lines(left_dir / file_name), read_lines(right_dir / file_name)
        until = one.get("simulated seconds compared") or other.get("simulated seconds compared")
        if left_lines is None or right_lines is None or not one or not other:
            verdict, result = "missing on one machine", {}
        else:
            result = pcbsim_events.compare(left_lines, right_lines, until)
            verdict = pcbsim_events.verdict(result)
            if not left_lines or one.get("exit_code") != 0 or other.get("exit_code") != 0:
                verdict = "different"
        simulation_verdicts[f"{example}: {run_name}"] = {
            "verdict": verdict, "board events": result.get("board events"), "board events identical": result.get("board events identical"),
            "serial lines": result.get("serial lines"), "serial lines identical": result.get("serial lines identical"),
            "largest shift of a serial line (s)": result.get("largest shift of a serial line (s)"),
            "first difference": result.get("first difference"),
            "second run": {LEFT: one.get("second run"), RIGHT: other.get("second run")},
        }
        simulation_rows.append((example, run_name, one, other, result, verdict))
        if verdict not in ("identical", "same simulation"):
            diff = list(difflib.unified_diff(left_lines or [], right_lines or [], LEFT, RIGHT, lineterm="", n=1))
            simulation_details.append((file_name, verdict, result, diff))
    total = len(simulation_rows)
    identical_runs = sum(1 for row in simulation_rows if row[5] == "identical")
    same_runs = sum(1 for row in simulation_rows if row[5] in ("identical", "same simulation"))

    problems = {LEFT: (left_report or {}).get("problems"), RIGHT: (right_report or {}).get("problems")}
    judged = {kind: count for kind, count in counts.items() if kind != "after the compared instant (not judged)"}
    all_identical = bool(rows) and set(judged) <= {"identical"}
    lines = [f"# PCBSim's example boards on {LEFT} and on {RIGHT}: the same answers?", ""]
    if left_report is None or right_report is None:
        lines += [f"**A report is missing** ({LEFT}: {'yes' if left_report else 'NO'}, {RIGHT}: {'yes' if right_report else 'NO'}).", ""]
    examples = sorted(set((left_report or {}).get("examples") or {}) | set((right_report or {}).get("examples") or {}))
    lines.append(f"- Examples: {', '.join(examples) or 'none'}.")
    lines.append(f"- What PCBSim answers about each board (Prepare, command line, MCP server): {len(rows)} files compared; "
                 + ", ".join(f"{kind}: **{count}**" for kind, count in sorted(counts.items(), key=lambda item: -item[1])) + ".")
    lines.append(f"- Simulations: {total}. The same events of the board at the same instants and the same serial lines in the same order: "
                 f"**{same_runs} of {total}** ({identical_runs} of them printed line for line in the same order).")
    for label, found in problems.items():
        lines.append(f"- Problems reported on {label}: {('; '.join(found)) if found else ('none' if found is not None else 'no report')}.")
    lines.append("")

    lines += ["## Simulations (deterministic mode, the same firmware images)", "",
              f"| Example | Run | Board events {LEFT} / {RIGHT} | The same, at the same instants | Serial lines {LEFT} / {RIGHT} | The same, in the same order "
              f"| Printed line for line alike | A second run on {LEFT} / on {RIGHT} |",
              "|---|---|---|---|---|---|---|---|"]
    yes_no = {True: "**yes**", False: "**NO**", None: "-"}
    for example, run_name, one, other, result, verdict in simulation_rows:
        counts_board = " / ".join(str(count) for count in result.get("board events") or ["-", "-"])
        counts_serial = " / ".join(str(count) for count in result.get("serial lines") or ["-", "-"])
        again = " / ".join(str(run.get("second run", "-")) for run in (one, other))
        lines.append(f"| {example} | {run_name} | {counts_board} | {yes_no[result.get('board events identical')]} | {counts_serial} | "
                     f"{yes_no[result.get('serial lines identical')]} | {'yes' if verdict == 'identical' else ('no' if result else verdict)} | {again} |")
    lines += ["",
              "The events of the board (LEDs, relays, buttons, the power supply) come from the simulated chip's clock. A serial line gets the instant at "
              "which PCBSim's reading thread took it, so it can be printed before or after a board event of the same instant, on any system: the last "
              "column shows what a second run on the same machine gave (\"same simulation\" there means exactly this, \"identical\" means line for line).", ""]

    lines += ["## File by file", "", "| Example | What PCBSim answered | Result | Note |", "|---|---|---|---|"]
    for example, item, kind, note in rows:
        shown = kind if kind == "identical" else f"**{kind}**"
        lines.append(f"| {example} | {item} | {shown} | {note.replace('|', '/')} |")
    lines.append("")

    if details or simulation_details:
        lines += ["## The differences", ""]
        for file_name, verdict, result, diff in simulation_details:
            lines += [f"### {file_name}: {verdict}", "", f"- {result.get('first difference') or 'no events to compare'}", "",
                      "```diff", *[line[:220] for line in diff[:40]], "```", ""]
        for name, kind, outcome, diff in details:
            lines += [f"### {name}: {kind}", ""]
            if outcome.numbers:
                lines.append(f"- {outcome.numbers} numbers are not exactly equal; the largest difference is {outcome.largest:.2e} at {outcome.where}")
            for other in outcome.other[:8]:
                lines.append(f"- {other}")
            if len(outcome.other) > 8:
                lines.append(f"- ... and {len(outcome.other) - 8} more")
            if diff:
                lines += ["", "```diff", *[line[:220] for line in diff[:40]], "```"]
                if len(diff) > 40:
                    lines.append(f"({len(diff) - 40} more lines of difference)")
            lines.append("")

    lines += ["## Tools on each machine (pcbsim verificar)", ""]
    for label, report in ((LEFT, left_report), (RIGHT, right_report)):
        general = (report or {}).get("general") or {}
        lines += [f"**{label}**: {(report or {}).get('machine')}, Python {(report or {}).get('python')}", "", "```",
                  (general.get("pcbsim verificar") or {}).get("text", "no report"), "```", ""]

    (out_dir / f"{ARGS.out_name}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out_dir / f"{ARGS.out_name}.json").write_text(json.dumps({
        "files_compared": len(rows),
        "counts": counts,
        "all_judged_files_identical": all_identical,
        "simulations": total,
        "simulations_same": same_runs,
        "simulations_printed_identically": identical_runs,
        "simulation_verdicts": simulation_verdicts,
        "not_identical": [{"file": name, "result": kind, "numbers": outcome.numbers, "largest_difference": outcome.largest,
                           "where": outcome.where, "other": outcome.other[:20]} for name, kind, outcome, _ in details],
        "problems": problems,
    }, indent=1, ensure_ascii=False), encoding="utf-8")
    print("\n".join(lines[:60]))


if __name__ == "__main__":
    main()
