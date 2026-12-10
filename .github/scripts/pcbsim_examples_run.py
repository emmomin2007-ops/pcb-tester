"""PCBSim's example boards, analysed and simulated the same way on every machine.

For each project in examples/:
  1. what the window shows in Prepare, asked from PCBSim's own local server without opening the window: the
     state (peripherals, power, warnings), the board for the 3D view and the 3D models it draws, the editor's
     configuration, the thermal map, the multimeter;
  2. what the command line prints: "pcbsim validar", the SPICE netlist of "pcbsim spice" and the operating
     point that ngspice finds for it ("pcbsim spice --correr op");
  3. what the MCP server answers (the one an AI assistant talks to): the board inspected, the pins the firmware
     uses, the netlist with its operating point, the temperatures, the multimeter;
  4. deterministic simulations with a firmware image built once for all machines (the board without a
     microcontroller is simulated as it is): as the project is, and with inputs changed on the way (a button,
     the voltage of a potentiometer, the temperature of an I2C sensor, the reset button). Each one twice:
     the two runs are compared as pcbsim_events.py explains (the events of the board with their instants,
     the serial lines in their order).

Everything PCBSim answered is kept in examples-<label>/, with this machine's folders taken out and no number
rounded: two machines are compared on those files (pcbsim_compare_examples.py).
Output in --out-dir: examples-<label>.json and the folder examples-<label>/.
"""
import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pcbsim_events  # noqa: E402  (beside this script)

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--label", required=True)
parser.add_argument("--out-dir", required=True)
parser.add_argument("--examples", default="examples")
parser.add_argument("--firmware-dir", default="", help="folder with <example>-flash.bin, built once for every machine")
parser.add_argument("--seconds", type=float, default=3.0, help="simulated seconds that are compared")
parser.add_argument("--only", default="", help="comma-separated example names (default: all)")
ARGS = parser.parse_args()

OUT_DIR = Path(ARGS.out_dir).resolve()
KEPT = OUT_DIR / f"examples-{ARGS.label}"
EXAMPLES = Path(ARGS.examples).resolve()
FIRMWARE = Path(ARGS.firmware_dir).resolve() if ARGS.firmware_dir else None
GENERAL = "_general"  # what does not belong to one example
EVENT = re.compile(r"^\[\s*(\d+)[.,](\d+)s\] ")
# A run goes on a little after the last compared instant, so that everything up to that instant was printed.
MARGIN = 0.25
# Inputs changed while the firmware runs (pcbsim simular --entrada), per example.
SCENARIOS = {
    "potenciometro": [("inputs", ["J3.1=3.0@1", "J3.1=0.3@2"])],
    "estacao": [("inputs", ["SHT1=31.5/72@1", "J3.1=0.4@2"])],
    "reles-4-canais": [("inputs", ["SW2=1@1.2", "SW2=0@1.6"]), ("reset", ["SW1=1@1.5", "SW1=0@1.7"])],
    "sem-mcu": [("inputs", ["SW2=1@0.2", "SW1=1@0.4", "SW1=0@0.8"])],
}
PROBLEMS = []


def roots():
    """This machine's folders and what they are called in the kept texts, the longest first."""
    found = [(EXAMPLES, "<examples>"), (Path.home(), "<home>")]
    if FIRMWARE is not None:
        found.append((FIRMWARE, "<firmware>"))
    return sorted(found, key=lambda item: -len(str(item[0])))


def without_folders(text):
    """A text without this machine's folders: the examples folder becomes <examples>, with forward slashes."""
    for folder, name in roots():
        spellings = {str(folder), str(folder).replace("\\", "/"), str(folder).replace("\\", "\\\\")}
        for root in sorted(spellings, key=len, reverse=True):
            position = text.lower().find(root.lower())
            while position >= 0:
                end = position + len(root)
                rest = re.match(r"[^\s\"'()<>|]*", text[end:]).group(0)
                text = text[:position] + name + rest.replace("\\\\", "/").replace("\\", "/") + text[end + len(rest):]
                position = text.lower().find(root.lower(), position + len(name))
    return text


def canonical(value):
    """The same structure with its keys in order and no folders of this machine."""
    if isinstance(value, dict):
        return {key: canonical(item) for key, item in sorted(value.items())}
    if isinstance(value, (list, tuple)):
        return [canonical(item) for item in value]
    if isinstance(value, float):
        return value + 0.0  # no negative zero
    if isinstance(value, str):
        return without_folders(value)
    return value


def keep(example, name, value, text=False):
    """Writes what PCBSim answered into the kept folder and returns its digest."""
    body = without_folders(value) if text else json.dumps(canonical(value), ensure_ascii=False, indent=1)
    if not body.endswith("\n"):
        body += "\n"
    folder = KEPT / example
    folder.mkdir(parents=True, exist_ok=True)
    (folder / (name + (".txt" if text else ".json"))).write_text(body, encoding="utf-8", newline="\n")
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def pcbsim(arguments, timeout=900, stdin=None):
    """Run "python -m pcbsim ..." and return (exit code, seconds, stdout as text, the end of stderr)."""
    started = time.time()
    try:
        done = subprocess.run([sys.executable, "-m", "pcbsim", *arguments], capture_output=True, timeout=timeout,
                              input=stdin, stdin=None if stdin is not None else subprocess.DEVNULL)
        code, out, err = done.returncode, done.stdout, done.stderr
    except subprocess.TimeoutExpired as error:
        code, out, err = "timeout", error.stdout or b"", error.stderr or b""
    text = out.decode("utf-8", "replace").replace("\r\n", "\n")
    return code, round(time.time() - started, 1), text, err.decode("utf-8", "replace").replace("\r\n", "\n")[-1500:]


# --- 1. Prepare, from PCBSim's own server ---------------------------------------------------------------------


def ask(base, path, body=None):
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(base + path, data=data, headers={"Content-Type": "application/json"} if data is not None else {})
    try:
        with urllib.request.urlopen(request, timeout=300) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return {"http error": error.code, "body": error.read().decode("utf-8", "replace")[:300]}


def model(base, index):
    """One 3D model as the 3D view receives it: its format, size and digest."""
    try:
        with urllib.request.urlopen(f"{base}/modelo/{index}", timeout=300) as response:
            data = response.read()
            return {"format": response.headers.get("X-Formato"), "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    except urllib.error.HTTPError as error:
        return {"http error": error.code}


def prepare(example, project_file):
    """What the window shows in Prepare, from PCBSim's own server (no window, no QEMU)."""
    from pcbsim import janela, server

    app = janela.Aplicacao(janela.Opcoes())
    httpd = server.serve(app, port=0)
    result = {}
    try:
        app.abrir(str(project_file))
        base = f"http://127.0.0.1:{httpd.server_address[1]}"
        state, board = ask(base, "/estado"), ask(base, "/placa")
        state.pop("inicio", None)  # the address of this machine's home page
        result["state"] = keep(example, "prepare-state", state)
        result["board"] = keep(example, "prepare-board", board)
        result["configuration"] = keep(example, "prepare-configuration", ask(base, "/config"))
        result["thermal map"] = keep(example, "prepare-thermal", ask(base, "/termica", {"mapa": True}))
        result["thermal at 60 C"] = keep(example, "prepare-thermal-60c", ask(base, "/termica", {"ambiente_c": 60}))
        rails = sorted((state.get("energia") or {}).get("tensoes") or {})
        measurements = {f"volts on {rail}": ask(base, "/medir", {"modo": "v", "vermelha": rail}) for rail in rails}
        measurements["amperes in R1"] = ask(base, "/medir", {"modo": "a", "ref": "R1"})
        measurements["ohms of R1"] = ask(base, "/medir", {"modo": "ohm", "vermelha": "R1.1", "preta": "R1.2"})
        measurements["diode D1, one way"] = ask(base, "/medir", {"modo": "diodo", "vermelha": "D1.2", "preta": "D1.1"})
        measurements["diode D1, the other way"] = ask(base, "/medir", {"modo": "diodo", "vermelha": "D1.1", "preta": "D1.2"})
        measurements["continuity R1.1 to D1.2"] = ask(base, "/medir", {"modo": "continuidade", "vermelha": "R1.1", "preta": "D1.2"})
        result["multimeter"] = keep(example, "prepare-multimeter", measurements)
        models = {reference: model(base, index) for index, reference in enumerate(board.get("modelos3d") or [])}
        result["3D models"] = keep(example, "prepare-3d-models", models)
        result["facts"] = {
            "peripherals": len(state.get("perifericos", [])),
            "warnings": len(state.get("avisos", [])),
            "supply rails": rails,
            "board components": len(board.get("componentes", [])),
            "3D models the board names": len(models),
            "3D models found": sum(1 for item in models.values() if item.get("sha256")),
            "3D model formats": sorted({str(item.get("format")) for item in models.values() if item.get("sha256")}),
        }
    finally:
        app.fechar()
        httpd.shutdown()
    return result


# --- 3. The MCP server ----------------------------------------------------------------------------------------


def mcp(calls):
    """One MCP server (pcbsim mcp), asked everything in "calls": [(name of the kept file, tool, arguments)]."""
    requests = [{"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}}}]
    for number, (_, tool, arguments) in enumerate(calls, 1):
        if tool == "tools/list":
            requests.append({"jsonrpc": "2.0", "id": number, "method": "tools/list"})
        else:
            requests.append({"jsonrpc": "2.0", "id": number, "method": "tools/call", "params": {"name": tool, "arguments": arguments}})
    lines = "".join(json.dumps(request) + "\n" for request in requests).encode("utf-8")
    code, seconds, text, errors = pcbsim(["mcp"], timeout=1500, stdin=lines)
    answers = {}
    for line in text.splitlines():
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if isinstance(message, dict):
            answers[message.get("id")] = message
    return code, seconds, answers, errors


def mcp_answers(example, calls):
    code, seconds, answers, errors = mcp(calls)
    entry = {"exit_code": code, "wall_seconds": seconds, "answers": {}}
    server_info = ((answers.get(0) or {}).get("result") or {}).get("serverInfo")
    entry["server"] = server_info
    for number, (name, tool, _) in enumerate(calls, 1):
        answer = answers.get(number)
        if answer is None:
            entry["answers"][name] = {"missing": True}
            PROBLEMS.append(f"{example}: the MCP server did not answer {tool}")
            continue
        result = answer.get("result") or {}
        if tool == "tools/list":
            entry["answers"][name] = {"digest": keep(example, f"mcp-{name}", result), "tools": len(result.get("tools", []))}
            continue
        content = result.get("content") or [{}]
        text = content[0].get("text", "") if "result" in answer else json.dumps(answer.get("error"), ensure_ascii=False)
        entry["answers"][name] = {"digest": keep(example, f"mcp-{name}", text, text=True), "is_error": bool(result.get("isError")),
                                  "lines": len(text.splitlines())}
    if code != 0 or server_info is None:
        PROBLEMS.append(f"{example}: the MCP server ended with {code}: {errors[-300:]}")
    return entry


# --- 4. Simulations -------------------------------------------------------------------------------------------


def one_run(arguments, until):
    """One run: its events up to "until", and what came after (later events, the summary of the end)."""
    code, seconds, text, errors = pcbsim(arguments, timeout=1500)
    lines = [line.rstrip() for line in text.splitlines()]
    events, later = [], []
    for line in lines:
        match = EVENT.match(line)
        if match:
            (events if float(f"{match.group(1)}.{match.group(2)}") <= until + 1e-9 else later).append(line)
    others = [line for line in lines if not EVENT.match(line)]
    pace = next((line for line in others if line.startswith("Ritmo:")), "")
    others = [line for line in others if not line.startswith("Ritmo:")]  # wall-clock time of this machine
    end = next((index for index, line in enumerate(others) if line.startswith("Resumo")), len(others))
    return {"code": code, "seconds": seconds, "events": events, "start": others[:end], "after": later + others[end:],
            "pace": pace, "errors": errors}


def digest_lines(lines):
    return hashlib.sha256("\n".join(str(line) for line in lines).encode("utf-8")).hexdigest()


def simulate(example, name, project_file, options):
    """A deterministic simulation, twice: the events up to --seconds, what was printed before, what came after."""
    until = ARGS.seconds
    arguments = ["simular", str(project_file), "--sem-interface", "--serie", *options, "--deterministico", "--duracao", f"{until + MARGIN:g}"]
    first, second = one_run(arguments, until), one_run(arguments, until)
    events = first["events"]
    parsed = pcbsim_events.parse(events)
    again = pcbsim_events.compare(events, second["events"], until)
    result = {
        "options": [without_folders(option) for option in options],
        "exit_code": first["code"],
        "wall_seconds": first["seconds"],
        "simulated seconds compared": until,
        "events": len(events),
        "board events": len(pcbsim_events.board(parsed)),
        "serial lines": len(pcbsim_events.serial(parsed)),
        "events file": f"{name}-events.txt",
        "digest": keep(example, f"{name}-events", "\n".join(events), text=True),
        "digest of the board events": digest_lines(pcbsim_events.board(parsed)),
        "digest of the serial lines": digest_lines(text for _, text in pcbsim_events.serial(parsed)),
        "second run": pcbsim_events.verdict(again),
        "second run, largest shift of a serial line (s)": again["largest shift of a serial line (s)"],
        "second run, first difference": again["first difference"],
        "printed before the events": keep(example, f"{name}-start", "\n".join(first["start"]), text=True),
        # Informative: a run does not stop at an exact instant, so what comes after the compared instant
        # (later events, the counts of the summary, the last reading of the power) depends on where it stopped.
        "printed after the compared instant": keep(example, f"{name}-after", "\n".join(first["after"]), text=True),
        "pace": first["pace"],
        "last events": events[-3:],
        "stderr": first["errors"][-600:] if first["code"] != 0 else "",
    }
    if not again["identical"]:
        keep(example, f"{name}-events-second-run", "\n".join(second["events"]), text=True)
    if first["code"] != 0 or second["code"] != 0 or not events:
        PROBLEMS.append(f"{example}: simulation {name!r} ended with {first['code']} and {second['code']}, {len(events)} events")
    if again["first difference"]:
        PROBLEMS.append(f"{example}: simulation {name!r} is not the same in a second run on this machine: {again['first difference']}")
    return result


# --- everything, for each example -----------------------------------------------------------------------------


def general():
    """What does not depend on a project: the catalogue of external parts and the tools of the MCP server."""
    entry = {}
    code, seconds, text, errors = pcbsim(["perifericos"])
    entry["pcbsim perifericos"] = {"exit_code": code, "digest": keep(GENERAL, "perifericos", text, text=True), "lines": len(text.splitlines())}
    entry["mcp"] = mcp_answers(GENERAL, [("tools", "tools/list", {}), ("formato", "formato", {}), ("listar-perifericos", "listar_perifericos", {})])
    code, seconds, text, errors = pcbsim(["verificar"], timeout=300)
    entry["pcbsim verificar"] = {"exit_code": code, "text": text.strip()}
    return entry


def one_example(folder):
    example = folder.name
    project_file = folder / f"{example}.pcb_sim"
    entry = {}
    try:
        entry["prepare"] = prepare(example, project_file)
    except Exception as error:  # a finding of the comparison, not a reason to stop
        entry["prepare"] = {"error": repr(error)}
        PROBLEMS.append(f"{example}: prepare: {error!r}")

    code, seconds, text, errors = pcbsim(["validar", str(project_file)])
    entry["validar"] = {"exit_code": code, "digest": keep(example, "validar", text, text=True), "lines": len(text.splitlines())}
    code, seconds, text, errors = pcbsim(["spice", str(project_file)])
    entry["spice netlist"] = {"exit_code": code, "digest": keep(example, "spice-netlist", text, text=True), "lines": len(text.splitlines())}
    code, seconds, text, errors = pcbsim(["spice", str(project_file), "--correr", "op"])
    entry["spice operating point"] = {"exit_code": code, "digest": keep(example, "spice-operating-point", text, text=True),
                                      "lines": len(text.splitlines()), "stderr": errors[-300:] if code != 0 else ""}

    target = {"projeto": str(project_file)}
    rails = (entry["prepare"].get("facts") or {}).get("supply rails") or []
    calls = [
        ("inspecionar-placa", "inspecionar_placa", target),
        ("ler-pcb-sim", "ler_pcb_sim", {"caminho": str(project_file)}),
        ("validar-pcb-sim", "validar_pcb_sim", {"caminho": str(project_file)}),
        ("pinos-firmware", "pinos_firmware", target),
        ("netlist-spice", "netlist_spice", dict(target, analise="op")),
        ("modelos-spice-em-falta", "modelos_spice_em_falta", target),
        ("temperaturas", "temperaturas", target),
        ("temperaturas-60c", "temperaturas", dict(target, ambiente_c=60)),
        ("medir-corrente-r1", "medir", dict(target, modo="a", ref="R1")),
    ]
    calls += [(f"medir-tensao-{index}", "medir", dict(target, modo="v", vermelha=rail)) for index, rail in enumerate(rails, 1)]
    entry["mcp"] = mcp_answers(example, calls)

    image = FIRMWARE / f"{example}-flash.bin" if FIRMWARE is not None else None
    has_firmware = (folder / "firmware").is_dir()
    entry["simulations"] = {}
    if has_firmware and (image is None or not image.is_file()):
        entry["simulations"] = {"skipped": "no firmware image for this example"}
        PROBLEMS.append(f"{example}: no firmware image")
    else:
        flash = []
        if has_firmware:
            flash = ["--flash", str(image)]
            entry["firmware image sha256"] = hashlib.sha256(image.read_bytes()).hexdigest()
        entry["simulations"]["as it is"] = simulate(example, "simulation", project_file, flash)
        for name, inputs in SCENARIOS.get(example, []):
            options = [*flash]
            for item in inputs:
                options += ["--entrada", item]
            entry["simulations"][f"with {name}: {' '.join(inputs)}"] = simulate(example, f"simulation-{name}", project_file, options)
    return entry


def brief(entry):
    simulations = entry.get("simulations", {})
    runs = {name: f"{run['board events']} board events, {run['serial lines']} serial lines, second run: {run['second run']}"
            for name, run in simulations.items() if isinstance(run, dict)}
    return json.dumps({"prepare": entry["prepare"].get("facts") or entry["prepare"], "simulations": runs or simulations}, ensure_ascii=False)


def main():
    if os.environ.get("PYTHONHASHSEED") != "0":
        # The order in which Python walks a set of names changes from run to run unless this is fixed;
        # it is fixed to the same value on every machine, for this script and everything it starts.
        return subprocess.run([sys.executable, *sys.argv], env=dict(os.environ, PYTHONHASHSEED="0")).returncode
    for stream in (sys.stdout, sys.stderr):
        # PCBSim prints what it reads of a board while it is opened here; on Windows the console's own
        # encoding does not have every character it uses.
        stream.reconfigure(encoding="utf-8", errors="replace")
    KEPT.mkdir(parents=True, exist_ok=True)
    wanted = [name for name in ARGS.only.split(",") if name]
    report = {"label": ARGS.label, "platform": sys.platform, "machine": platform.platform(), "python": sys.version.split()[0],
              "simulated seconds compared": ARGS.seconds, "general": general(), "examples": {}}
    for folder in sorted(path for path in EXAMPLES.iterdir() if path.is_dir()):
        if not (folder / f"{folder.name}.pcb_sim").is_file() or (wanted and folder.name not in wanted):
            continue
        started = time.time()
        report["examples"][folder.name] = one_example(folder)
        print(f"{folder.name:16} {round(time.time() - started)} s  {brief(report['examples'][folder.name])}", flush=True)
    report["problems"] = PROBLEMS
    (OUT_DIR / f"examples-{ARGS.label}.json").write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print("problems:", PROBLEMS or "none", flush=True)
    return 1 if PROBLEMS else 0


if __name__ == "__main__":
    sys.exit(main())
