"""Compare what PCBSim answered about its example boards on two machines (pcbsim_examples_run.py).

Every kept file of one machine is put next to the same file of the other:
  identical            the same bytes (after the folders of each machine were taken out);
  same numbers         the same text or structure, numbers equal to within a tolerance (the largest
                       difference is written down, with the place where it is);
  different            another text, another structure, or a file that only one machine has.
The lists of simulation events must be identical: a difference there is shown line by line.

Writes <out-name>.md and <out-name>.json in --out-dir. Never fails: a missing report is written down as missing.
"""
import argparse
import difflib
import json
import re
from pathlib import Path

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


def main():
    out_dir = Path(ARGS.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    left_report, right_report = load(ARGS.left_report), load(ARGS.right_report)
    left_dir, right_dir = Path(ARGS.left_dir), Path(ARGS.right_dir)
    names = sorted({path.relative_to(folder).as_posix() for folder in (left_dir, right_dir) if folder.is_dir()
                    for path in folder.rglob("*") if path.is_file()})
    left_runs, right_runs = simulations(left_report), simulations(right_report)

    # The end of a run (summary, power, what the display shows) depends on the instant the run was stopped
    # when a second run on the same machine already prints another end.
    unstable_ends = set()
    for runs in (left_runs, right_runs):
        for (example, _), run in runs.items():
            if run.get("end identical in the second run") is False:
                unstable_ends.add(example)

    rows, details, counts = [], [], {}
    events_total, events_same = 0, 0
    for name in names:
        outcome, diff = compare_file(name, left_dir / name, right_dir / name)
        kind = outcome.kind()
        example, _, item = name.partition("/")
        is_events = item.endswith("-events.txt")
        is_end = item.endswith("-end.txt")
        if is_events:
            events_total += 1
            events_same += kind == "identical"
            if kind != "identical":
                kind = "different"
        if is_end and kind != "identical" and example in unstable_ends:
            kind = "depends on the stopping instant"
        counts[kind] = counts.get(kind, 0) + 1
        note = ""
        if outcome.numbers:
            note = f"{outcome.numbers} numbers, largest difference {outcome.largest:.1e} ({outcome.where[:150]})"
        if outcome.other:
            note = (note + "; " if note else "") + f"{len(outcome.other)} other: {outcome.other[0][:200]}"
        rows.append((example, item, kind, note))
        if kind != "identical":
            details.append((name, kind, outcome, diff))

    problems = {LEFT: (left_report or {}).get("problems"), RIGHT: (right_report or {}).get("problems")}
    all_identical = bool(names) and set(counts) <= {"identical"}
    lines = [f"# PCBSim's example boards on {LEFT} and on {RIGHT}: the same answers?", ""]
    if left_report is None or right_report is None:
        lines += [f"**A report is missing** ({LEFT}: {'yes' if left_report else 'NO'}, {RIGHT}: {'yes' if right_report else 'NO'}).", ""]
    examples = sorted(set((left_report or {}).get("examples") or {}) | set((right_report or {}).get("examples") or {}))
    lines.append(f"- Examples: {', '.join(examples) or 'none'}. Files compared: {len(names)}.")
    lines.append("- " + ", ".join(f"{kind}: **{count}**" for kind, count in sorted(counts.items(), key=lambda item: -item[1])) + ".")
    lines.append(f"- Lists of simulation events: {events_same} of {events_total} identical on the two machines.")
    for label, found in problems.items():
        lines.append(f"- Problems reported on {label}: {('; '.join(found)) if found else ('none' if found is not None else 'no report')}.")
    lines.append("")

    lines += ["## Simulations (deterministic mode, the same firmware images)", "",
              f"| Example | Run | Events {LEFT} / {RIGHT} | Same events | Second run the same on {LEFT} / {RIGHT} | Seconds {LEFT} / {RIGHT} |",
              "|---|---|---|---|---|---|"]
    verdict_runs = {}
    for key in sorted(set(left_runs) | set(right_runs)):
        one, other = left_runs.get(key, {}), right_runs.get(key, {})
        same = bool(one) and bool(other) and one.get("digest") == other.get("digest") and bool(one.get("events"))
        same_by_instant = bool(one) and one.get("digest by instant") == other.get("digest by instant")
        verdict_runs[f"{key[0]}: {key[1]}"] = same
        text = "**yes**" if same else ("only the order within an instant differs" if same_by_instant else "**NO**")
        again = " / ".join("yes" if run.get("second run identical") else ("-" if not run else "NO") for run in (one, other))
        lines.append(f"| {key[0]} | {key[1]} | {one.get('events', '-')} / {other.get('events', '-')} | {text} | {again} | "
                     f"{one.get('wall_seconds', '-')} / {other.get('wall_seconds', '-')} |")
    lines.append("")

    lines += ["## File by file", "", "| Example | What PCBSim answered | Result | Note |", "|---|---|---|---|"]
    for example, item, kind, note in rows:
        shown = kind if kind == "identical" else f"**{kind}**"
        lines.append(f"| {example} | {item} | {shown} | {note.replace('|', '/')} |")
    lines.append("")

    if details:
        lines += ["## The differences", ""]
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
        "files_compared": len(names),
        "counts": counts,
        "all_files_identical": all_identical,
        "event_lists": events_total,
        "event_lists_identical": events_same,
        "simulations_same_events": verdict_runs,
        "not_identical": [{"file": name, "result": kind, "numbers": outcome.numbers, "largest_difference": outcome.largest,
                           "where": outcome.where, "other": outcome.other[:20]} for name, kind, outcome, _ in details],
        "problems": problems,
    }, indent=1, ensure_ascii=False), encoding="utf-8")
    print("\n".join(lines[:60]))


if __name__ == "__main__":
    main()
