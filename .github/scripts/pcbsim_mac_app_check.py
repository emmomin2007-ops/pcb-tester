"""The PCBSim.app built from this branch, opened on a Mac the way a person opens it.

  1. What is inside the application: its size, its Python, the QEMU with PCBSim's patch, ngspice,
     arduino-cli and PlatformIO, asked from the application itself.
  2. PCBSim.app opened with a copy of examples/blink (a double click on the .pcb_sim): the window in
     Prepare, a screenshot.
  3. Simulate: the application compiles the firmware with the PlatformIO it brings and runs it in its
     own QEMU; the LED has to blink every 0.5 s; a screenshot.
  4. Quit: nothing is left running.

The same steps as the check of the Windows installer (pcbsim_installer_check.py), so that the two
applications can be put side by side. Output in --out-dir: mac-app-check.json, mac-app-*.png and
mac-app-pcbsim.log. The exit code is 1 when a step found a problem.
"""
import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--app", required=True, help="the PCBSim.app to open")
parser.add_argument("--out-dir", required=True)
parser.add_argument("--examples", default="examples")
ARGS = parser.parse_args()

OUT_DIR = Path(ARGS.out_dir).resolve()
APP = Path(ARGS.app).resolve()
RESOURCES = APP / "Contents" / "Resources"
EXECUTABLE = APP / "Contents" / "MacOS" / "PCBSim"
LOG_FILE = Path.home() / "Library" / "Logs" / "pcbsim" / "pcbsim.log"
PROBLEMS = []
FACTS = {}

# What PCBSim.app reports about itself when asked as a Python (it is the Python of the application).
REPORT_CODE = """
import json, sys, traceback
from pathlib import Path
out = {}
try:
    import numpy, platformio, webview
    import pcbsim
    from pcbsim import app_mac, firmware, ponte, qemu, spice
    app_mac.preparar_ambiente()
    out["executable"] = sys.executable
    out["python"] = sys.version.split()[0]
    out["pcbsim"] = pcbsim.__version__
    out["resources"] = str(app_mac.recursos())
    out["qemu"] = qemu.find_qemu()
    out["qemu version"] = qemu.check_qemu(out["qemu"])
    out["qemu patch warning"] = qemu.aviso_patch(out["qemu"])
    out["pio"] = firmware.find_pio()
    s = spice.Ngspice.carregar()
    out["ngspice"] = [str(spice.encontrar()), s.versao, len(s.codemodels), s.correr("t\\nV1 a 0 1\\nR1 a 0 1k", "op")["v(a)"]]
    lib = ponte.carregar()
    out["bridge"] = lib._name if lib is not None else "NOT LOADED: " + ponte.erro
    out["numpy"], out["pywebview module"] = numpy.__version__, webview.__file__
except Exception:
    out["error"] = traceback.format_exc()
Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False, default=str), encoding="utf-8")
"""


def note(key, value):
    FACTS[key] = value
    print(f"{key}: {json.dumps(value, ensure_ascii=False, default=str)}", flush=True)


def problem(text):
    PROBLEMS.append(text)
    print("PROBLEM: " + text, flush=True)


def person_environment():
    """What an application opened from the Finder gets: a minimal PATH, nothing of PCBSim's or of Python's."""
    hidden = ("PCBSIM_", "PYTHON", "PLATFORMIO_", "PIP_", "VIRTUAL_ENV", "UV_")
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith(hidden)}
    environment["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"
    return environment


def processes():
    """Every process: {pid: (parent pid, program)}."""
    listing = subprocess.run(["ps", "-axo", "pid=,ppid=,comm="], capture_output=True, text=True, errors="replace").stdout
    found = {}
    for line in listing.splitlines():
        parts = line.split(None, 2)
        if len(parts) == 3 and parts[0].isdigit() and parts[1].isdigit():
            found[int(parts[0])] = (int(parts[1]), parts[2].strip())
    return found


def descendants(root_pid):
    """The process and everything it started: {pid: program}."""
    everything = processes()
    family = {root_pid: everything.get(root_pid, (0, ""))[1]}
    grew = True
    while grew:
        grew = False
        for pid, (parent, program) in everything.items():
            if parent in family and pid not in family:
                family[pid] = program
                grew = True
    return family


def simulators():
    """The QEMU programs that are running now, whoever started them."""
    return sorted(program for _, program in processes().values() if "qemu-system-xtensa" in program)


def get_json(url, timeout=5):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def post_json(url, body, timeout=30):
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def listening_ports(pid):
    listing = subprocess.run(["lsof", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN", "-P", "-n", "-Fn"],
                             capture_output=True, text=True, errors="replace").stdout
    ports = set()
    for line in listing.splitlines():
        if line.startswith("n") and ":" in line:
            port = line.rsplit(":", 1)[1]
            if port.isdigit():
                ports.add(int(port))
    return sorted(ports)


def project_server(pid):
    """The port of the application's own server: the one that answers /estado with a phase."""
    for port in listening_ports(pid):
        try:
            if "fase" in get_json(f"http://127.0.0.1:{port}/estado", timeout=3):
                return port
        except (OSError, ValueError, urllib.error.URLError):
            continue
    return None


def wait_for(description, check, seconds, process=None, pause=1.0):
    deadline = time.time() + seconds
    last_error = None
    while time.time() < deadline:
        if process is not None and process.poll() is not None:
            problem(f"{description}: the application ended with code {process.returncode}")
            return None
        try:
            value = check()
            if value:
                return value
        except (OSError, ValueError, urllib.error.URLError, KeyError) as error:
            last_error = error
        time.sleep(pause)
    problem(f"{description}: not within {seconds} s ({last_error!r})")
    return None


def brief_state(state):
    peripherals = []
    for item in state.get("perifericos", [])[:8]:
        if isinstance(item, dict):
            peripherals.append({key: item[key] for key in ("ref", "tipo", "texto", "transicoes") if key in item})
    return {"fase": state.get("fase"), "erro": state.get("erro"), "nome": state.get("nome"), "ficheiro": state.get("ficheiro"),
            "tem_placa": state.get("tem_placa"), "relogio": state.get("relogio"), "tempo": state.get("tempo"), "perifericos": peripherals}


def screenshot(name):
    """A picture of the whole screen; returns its size and how many colours it has (a blank picture has few)."""
    path = OUT_DIR / name
    try:
        done = subprocess.run(["screencapture", "-x", str(path)], capture_output=True, text=True, timeout=90)
    except (OSError, subprocess.TimeoutExpired) as error:
        problem(f"{name}: no screenshot: {error!r}")
        return None
    if done.returncode != 0 or not path.is_file():
        problem(f"{name}: no screenshot: exit code {done.returncode} {done.stderr.strip()[:200]}")
        return None
    facts = {"bytes": path.stat().st_size}
    try:
        from PIL import Image

        with Image.open(path) as picture:
            small = picture.convert("RGB").resize((320, 200))
            facts["size"] = list(picture.size)
            facts["colours"] = len(set(small.getdata()))
        if facts["colours"] < 12:
            problem(f"{name}: the screenshot looks blank ({facts['colours']} colours)")
    except Exception as error:  # the picture is still kept
        facts["not inspected"] = repr(error)
    note(f"screenshot {name}", facts)
    return facts


def led_rhythm(text, led="D1"):
    """From the events PCBSim prints: when the firmware started and how evenly its LED blinks (every 0.5 s)."""
    started = None
    changes = []
    for line in text.splitlines():
        if not line.startswith("[") or "s] " not in line:
            continue
        try:
            moment = float(line[1:line.index("s] ")])
        except ValueError:
            continue
        what = line[line.index("s] ") + 3:]
        if started is None and "blink: arranque" in what:
            started = moment
        if what.startswith(led + " "):
            changes.append(moment)
    gaps = sorted(round(later - earlier, 3) for earlier, later in zip(changes, changes[1:]))
    return {
        "firmware start (simulated s)": started,
        "LED changes": len(changes),
        "median gap (s)": gaps[len(gaps) // 2] if gaps else None,
        "longest gap (s)": gaps[-1] if gaps else None,
        "gaps over 1 s": sum(1 for gap in gaps if gap > 1.0),
    }


# --- 1. what is inside -------------------------------------------------------------------------------------------


def inside(environment):
    files = [path for path in APP.rglob("*") if path.is_file() and not path.is_symlink()]
    note("inside: files and MB", [len(files), round(sum(path.stat().st_size for path in files) / 1e6)])
    signed = subprocess.run(["codesign", "--verify", "--deep", str(APP)], capture_output=True, text=True)
    note("inside: codesign --verify --deep", [signed.returncode, signed.stderr.strip()[:200]])
    for label, command in (("QEMU", [RESOURCES / "ferramentas" / "qemu" / "bin" / "qemu-system-xtensa", "--version"]),
                           ("arduino-cli", [RESOURCES / "ferramentas" / "bin" / "arduino-cli", "version"]),
                           ("PlatformIO", [RESOURCES / "ferramentas" / "bin" / "pio", "--version"])):
        try:
            done = subprocess.run([str(part) for part in command], capture_output=True, text=True, errors="replace", timeout=300,
                                  env=environment, stdin=subprocess.DEVNULL)
            lines = (done.stdout + done.stderr).strip().splitlines()
            note(f"inside: {label}", [done.returncode, lines[0] if lines else ""])
            if done.returncode != 0:
                problem(f"{label} inside the application does not start: {lines[-3:]}")
        except (OSError, subprocess.TimeoutExpired) as error:
            problem(f"{label} inside the application: {error!r}")

    code_file, report_file = OUT_DIR / "work" / "report.py", OUT_DIR / "work" / "report.json"
    code_file.parent.mkdir(parents=True, exist_ok=True)
    code_file.write_text(REPORT_CODE, encoding="utf-8")
    started = time.time()
    try:
        done = subprocess.run([str(EXECUTABLE), "-c", f"exec(open({str(code_file)!r}, encoding='utf-8').read())", str(report_file)],
                              env=environment, timeout=600, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace")
        note("inside: PCBSim as a Python, exit code and seconds", [done.returncode, round(time.time() - started, 1)])
        if done.returncode != 0:
            note("inside: PCBSim as a Python, what it printed", (done.stdout + done.stderr)[-800:])
    except (OSError, subprocess.TimeoutExpired) as error:
        problem(f"PCBSim.app does not run as its own Python: {error!r}")
        return
    report = json.loads(report_file.read_text(encoding="utf-8")) if report_file.is_file() else {"error": "PCBSim.app wrote no report"}
    note("inside: what PCBSim.app says about itself", report)
    if report.get("error"):
        problem(f"PCBSim.app could not report on itself: {report['error'][-600:]}")
        return
    for key in ("executable", "resources", "qemu", "pio"):
        if not str(report.get(key, "")).startswith(str(APP)):
            problem(f"{key} is not the one inside the application: {report.get(key)!r}")
    if not str((report.get("ngspice") or [""])[0]).startswith(str(APP)):
        problem(f"ngspice is not the one inside the application: {report.get('ngspice')}")
    if report.get("qemu patch warning"):
        problem(f"the QEMU inside is not the one of this PCBSim's patch: {report['qemu patch warning']}")
    if (report.get("ngspice") or [0, 0, 0, [0]])[3] != [1.0]:
        problem(f"ngspice inside the application did not solve a divider: {report.get('ngspice')}")


# --- 2, 3 and 4. the application, as a person uses it --------------------------------------------------------------


def quit_application(process):
    """Command-Q, as a person quits; SIGTERM when the keys cannot be sent on this machine."""
    how = "Command-Q"
    script = ('tell application "System Events"\n'
              f'  set frontmost of (first process whose unix id is {process.pid}) to true\n'
              '  delay 1\n'
              '  keystroke "q" using command down\n'
              'end tell')
    try:
        keys = subprocess.run(["osascript", "-e", script], capture_output=True, text=True, timeout=60)
        if keys.returncode != 0:
            how = f"SIGTERM (Command-Q could not be sent: {keys.stderr.strip()[:160]})"
    except (OSError, subprocess.TimeoutExpired) as error:
        how = f"SIGTERM (Command-Q could not be sent: {error!r})"
    if how == "Command-Q":
        try:
            process.wait(timeout=45)
        except subprocess.TimeoutExpired:
            how = "SIGTERM (still running 45 s after Command-Q)"
    if process.poll() is None:
        process.send_signal(signal.SIGTERM)
        try:
            process.wait(timeout=45)
        except subprocess.TimeoutExpired:
            problem("the application was still running 45 s after SIGTERM")
            process.kill()
            process.wait(timeout=30)
    note("quit: how, and the exit code", [how, process.returncode])
    time.sleep(3)
    left = simulators()
    note("quit: QEMU processes left behind", left)
    if left:
        # Ended with SIGTERM the application has no chance to stop its QEMU: only a normal quit is judged.
        if how == "Command-Q":
            problem(f"{len(left)} QEMU process(es) left running after the application was closed")
        subprocess.run(["pkill", "-9", "qemu-system-xte"], capture_output=True)


def use(environment):
    source = Path(ARGS.examples) / "blink"
    copy = OUT_DIR / "work" / "blink"
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(source, copy, ignore=shutil.ignore_patterns(".pcbsim", ".pio"))
    blink_file = copy / "blink.pcb_sim"
    if LOG_FILE.exists():
        LOG_FILE.unlink()
    process = subprocess.Popen([str(EXECUTABLE), str(blink_file)], env=environment, stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(Path.home()))
    started = time.time()
    try:
        port = wait_for("the application's interface answers", lambda: project_server(process.pid), 240, process, pause=2)
        if not port:
            return
        note("app: seconds until its interface answered", round(time.time() - started, 1))
        base = f"http://127.0.0.1:{port}"
        state = get_json(base + "/estado", timeout=30)
        note("app: state after opening blink.pcb_sim", brief_state(state))
        if state.get("fase") != "preparar" or not str(state.get("ficheiro", "")).endswith("blink.pcb_sim"):
            problem("app: the window is not in Prepare on blink.pcb_sim")
        time.sleep(15)
        screenshot("mac-app-prepare.png")

        # Simulate: nothing is compiled yet, so the application compiles with the PlatformIO it brings.
        pressed = time.time()
        note("app: answer to 'simulate'", post_json(base + "/fase", {"fase": "simular"}))
        programs, running, state = {}, False, {}
        while time.time() - pressed < 2400:
            if process.poll() is not None:
                problem(f"app: PCBSim ended with code {process.returncode} while compiling")
                return
            for pid, program in descendants(process.pid).items():
                if pid != process.pid:
                    programs.setdefault(os.path.basename(program), program)
            try:
                state = brief_state(get_json(base + "/estado", timeout=30))
            except (OSError, ValueError, urllib.error.URLError) as error:
                state = {"no answer": repr(error)}
            if state.get("fase") == "simular":
                running = True
                break
            if state.get("erro"):
                break
            time.sleep(3)
        note("app: seconds from 'simulate' to the simulation running (the firmware is compiled first)", round(time.time() - pressed, 1))
        note("app: programs it started", sorted(programs.values()))
        full = get_json(base + "/estado", timeout=30)
        (OUT_DIR / "mac-app-compile-log.txt").write_text("\n".join(full.get("registo") or []), encoding="utf-8")
        if not running:
            problem(f"app: the simulation did not start: {state.get('erro') or state}")
            return

        def blinking():
            current = get_json(base + "/estado", timeout=30)
            changes = max((item.get("transicoes") or 0) for item in current.get("perifericos", []) if isinstance(item, dict))
            return changes >= 4 and [changes, current.get("tempo")]

        note("app: LED changes and simulated time when it was seen blinking", wait_for("app: the LED blinks", blinking, 240, process, pause=3))
        running_simulators = [program for program in descendants(process.pid).values() if "qemu-system-xtensa" in program]
        note("app: the QEMU that simulates", running_simulators)
        if not running_simulators or not all(program.startswith(str(APP)) for program in running_simulators):
            problem(f"app: the simulation does not run on the QEMU inside the application: {running_simulators}")
        note("app: state while simulating", brief_state(get_json(base + "/estado", timeout=30)))
        time.sleep(6)
        screenshot("mac-app-simulating.png")
        time.sleep(6)
        note("app: state 12 s later", brief_state(get_json(base + "/estado", timeout=30)))
    finally:
        quit_application(process)
        if LOG_FILE.is_file():
            text = LOG_FILE.read_text(encoding="utf-8", errors="replace")
            (OUT_DIR / "mac-app-pcbsim.log").write_text(text, encoding="utf-8")
            rhythm = led_rhythm(text)
            note("app: firmware start and LED rhythm from the application's log", rhythm)
            if rhythm["LED changes"] >= 3 and abs(rhythm["median gap (s)"] - 0.5) > 0.02:
                problem(f"app: the LED does not blink every 0.5 s of simulated time: {rhythm}")
            note("app: what PCBSim said about the 3D view", [line for line in text.splitlines() if line.startswith("Vista 3D")])
        else:
            problem(f"app: no log at {LOG_FILE}")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    environment = person_environment()
    note("machine", subprocess.run(["sw_vers"], capture_output=True, text=True).stdout.split())
    if not EXECUTABLE.is_file():
        problem(f"there is no application at {APP}")
    else:
        for step in (inside, use):
            try:
                step(environment)
            except Exception as error:  # whatever goes wrong is a finding of the check
                problem(f"{step.__name__}: {error!r}")
    shutil.rmtree(OUT_DIR / "work", ignore_errors=True)
    (OUT_DIR / "mac-app-check.json").write_text(json.dumps({"problems": PROBLEMS, "facts": FACTS}, indent=1, ensure_ascii=False, default=str),
                                                encoding="utf-8")
    print("problems:", PROBLEMS or "none", flush=True)
    return 1 if PROBLEMS else 0


if __name__ == "__main__":
    sys.exit(main())
