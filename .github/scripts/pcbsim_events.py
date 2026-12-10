"""Lists of simulation events, as "pcbsim simular --sem-interface --serie" prints them, and how two are compared.

    [  0.380s] D1 aceso                       an event of the board: a LED, a relay, the power supply...
    [  0.380s] s\u00e9rie: blink: arranque         a line the firmware wrote to its serial port

In deterministic mode the events of the board come from the simulated chip's own clock: the same firmware
gives the same events at the same instants, on every machine. A serial line gets the instant at which
PCBSim's reading thread took it, and that thread runs beside the one that steps the clock: the same line
can be printed before or after a board event of the same instant, or get the instant of the next step.
That happens between two runs on one machine too. So two lists are "the same simulation" when
  - the events of the board are the same, with the same instants, and
  - the serial lines are the same, in the same order (their instants may differ by a step or two).
"""
import re

EVENT = re.compile(r"^\[\s*(\d+)[.,](\d+)s\] (.*)$")
SERIAL = "s\u00e9rie:"
# Two clock steps of 5 ms: how far the instant of a serial line may be from the edge of what is compared
# for that line to be allowed to be inside on one machine and outside on the other.
EDGE = 0.0105
# How far apart the instants of the same serial line may be: twenty steps. The reading thread is a step or two
# behind at most; more than this is not that thread any more.
SHIFT = 0.1


def parse(lines):
    """[(seconds, is it a serial line, text)] of the lines that are events."""
    events = []
    for line in lines:
        match = EVENT.match(line.rstrip())
        if not match:
            continue
        seconds = float(f"{match.group(1)}.{match.group(2)}")
        text = match.group(3)
        if text.startswith(SERIAL):
            events.append((seconds, True, text[len(SERIAL):].lstrip(" ")))
        else:
            events.append((seconds, False, text))
    return events


def board(events):
    """The events of the board, with their instants."""
    return [(seconds, text) for seconds, serial, text in events if not serial]


def serial(events):
    """The serial lines, with the instant PCBSim gave each one."""
    return [(seconds, text) for seconds, is_serial, text in events if is_serial]


def compare(left_lines, right_lines, until=None):
    """How two lists of events of one simulation differ. "until" is the last instant that was compared."""
    left, right = parse(left_lines), parse(right_lines)
    left_board, right_board = board(left), board(right)
    left_serial, right_serial = serial(left), serial(right)
    result = {
        "identical": left == right,
        "board events": [len(left_board), len(right_board)],
        "board events identical": left_board == right_board,
        "board events identical in another order": left_board != right_board and sorted(left_board) == sorted(right_board),
        "serial lines": [len(left_serial), len(right_serial)],
        "serial lines identical": False,
        "serial lines only on one side, at the edge": 0,
        "largest shift of a serial line (s)": 0.0,
        "first difference": "",
    }
    common = min(len(left_serial), len(right_serial))
    left_texts, right_texts = [text for _, text in left_serial], [text for _, text in right_serial]
    extra = (left_serial if len(left_serial) > common else right_serial)[common:]
    at_the_edge = until is not None and all(seconds >= until - EDGE for seconds, _ in extra)
    shifts = [abs(one[0] - other[0]) for one, other in zip(left_serial, right_serial)]
    result["largest shift of a serial line (s)"] = round(max(shifts), 3) if shifts else 0.0
    late = next((index for index, shift in enumerate(shifts) if shift > SHIFT), None)
    if left_texts[:common] == right_texts[:common] and (not extra or at_the_edge) and late is None:
        result["serial lines identical"] = True
        result["serial lines only on one side, at the edge"] = len(extra)
    if not result["board events identical"]:
        for index, (one, other) in enumerate(zip(left_board, right_board)):
            if one != other:
                result["first difference"] = f"board event {index + 1}: {one} / {other}"
                break
        else:
            result["first difference"] = f"board events: {len(left_board)} / {len(right_board)}"
    elif not result["serial lines identical"]:
        for index, (one, other) in enumerate(zip(left_texts, right_texts)):
            if one != other:
                result["first difference"] = f"serial line {index + 1}: {one!r} / {other!r}"
                break
        else:
            if late is not None:
                result["first difference"] = f"serial line {late + 1} at {left_serial[late][0]} s / {right_serial[late][0]} s: {left_texts[late]!r}"
        if not result["first difference"]:
            result["first difference"] = f"serial lines: {len(left_serial)} / {len(right_serial)}, the extra ones not at the edge: {extra[:3]}"
    return result


def same_simulation(result):
    """The same events of the board at the same instants, and the same serial lines in the same order."""
    return result["board events identical"] and result["serial lines identical"]


def verdict(result):
    """One of: identical, same simulation, different."""
    if result["identical"]:
        return "identical"
    return "same simulation" if same_simulation(result) else "different"
