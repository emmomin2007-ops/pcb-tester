"""PCBSim's Windows installer: does a person get a working application from it?

On a machine that has neither PCBSim's source nor its tools on the PATH:
  1. the installer runs without questions and without administrator rights;
  2. the application folder, the Start menu shortcut and the .pcb_sim association are there;
  3. what is inside the application starts by itself: QEMU with the patch, PlatformIO, arduino-cli, ngspice, the
     C bridge, the MCP server;
  4. PCBSim.exe opens on its home page; with a project, it shows it in its window, compiles the firmware with
     the PlatformIO inside the application and simulates it; a .pcb_sim opened from Explorer goes to the window
     that is open;
  5. the uninstaller removes the application and leaves the person's own files;
  6. the same once more with the application in a folder with spaces, accents and a Greek letter.

Screenshots and a JSON report are written to --out-dir. Windows only.
"""
import argparse
import ctypes
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import winreg
from ctypes import wintypes
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--installer", required=True)
parser.add_argument("--out-dir", required=True)
parser.add_argument("--examples", default="examples")
ARGS = parser.parse_args()

OUT_DIR = Path(ARGS.out_dir).resolve()
OUT_DIR.mkdir(parents=True, exist_ok=True)
HERE = Path(__file__).resolve().parent

# The window check next to this file has the tools for processes, windows, screenshots and the window's interface.
_arguments = sys.argv
sys.argv = [_arguments[0], "--out-dir", str(OUT_DIR), "--flash", "not used", "--examples", ARGS.examples]
_spec = importlib.util.spec_from_file_location("pcbsim_window_check", HERE / "pcbsim_window_check.py")
w = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(w)
sys.argv = _arguments
note, problem = w.note, w.problem

APP_ID = "{6E0C7A52-3B1D-4C8E-9A57-2F4B8D1E6C03}_is1"  # AppId of empacotar/windows/PCBSim.iss
UNINSTALL_KEY = "Software\\Microsoft\\Windows\\CurrentVersion\\Uninstall\\" + APP_ID
SHORTCUT = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "PCBSim.lnk"
LOG_FILE = Path(os.environ["LOCALAPPDATA"]) / "pcbsim" / "Logs" / "pcbsim.log"

# What PCBSim.exe reports about itself when asked as a Python (it is the Python of the application).
REPORT_CODE = """
import json, sys, traceback
from pathlib import Path
out = {}
try:
    import numpy, platformio, pypdf, webview
    import pcbsim
    from pcbsim import app_win, firmware, plataforma, ponte, qemu, spice
    app_win.preparar_ambiente()
    out["executable"] = sys.executable
    out["prefix"] = sys.prefix
    out["python"] = sys.version.split()[0]
    out["pcbsim"] = pcbsim.__version__
    out["resources"] = str(app_win.recursos())
    out["qemu"] = qemu.find_qemu()
    out["qemu version"] = qemu.check_qemu(out["qemu"])
    out["qemu patch warning"] = qemu.aviso_patch(out["qemu"])
    out["pio"] = firmware.find_pio()
    s = spice.Ngspice.carregar()
    out["ngspice"] = [str(spice.encontrar()), s.versao, len(s.codemodels), s.correr("t\\nV1 a 0 1\\nR1 a 0 1k", "op")["v(a)"]]
    lib = ponte.carregar()
    out["bridge"] = lib._name if lib is not None else "NOT LOADED: " + ponte.erro
    out["webview2"] = plataforma.tem_webview2()
    out["console python"] = plataforma.python_de_consola()
    out["writes bytecode"] = not sys.dont_write_bytecode
    out["numpy"], out["pywebview module"] = numpy.__version__, webview.__file__
except Exception:
    out["error"] = traceback.format_exc()
Path(sys.argv[1]).write_text(json.dumps(out, ensure_ascii=False, default=str), encoding="utf-8")
"""


def person_environment():
    """The environment of a person's PC: Windows itself on the PATH, nothing of PCBSim's or of Python's."""
    hidden = ("PCBSIM_", "PYTHON", "PLATFORMIO_", "PIP_", "VIRTUAL_ENV", "UV_")
    environment = {key: value for key, value in os.environ.items() if not key.upper().startswith(hidden)}
    system = os.environ.get("SystemRoot", "C:\\Windows")
    environment["PATH"] = os.pathsep.join([system + "\\System32", system, system + "\\System32\\Wbem",
                                           system + "\\System32\\WindowsPowerShell\\v1.0"])
    return environment


def registry_value(key, name=""):
    """A value of the current user's registry (None if it is not there)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            return winreg.QueryValueEx(handle, name)[0]
    except OSError:
        return None


def image_path(pid):
    """The full path of the program a process runs."""
    w.kernel32.OpenProcess.restype = wintypes.HANDLE
    handle = w.kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        if w.kernel32.QueryFullProcessImageNameW(wintypes.HANDLE(handle), 0, buffer, ctypes.byref(size)):
            return buffer.value
        return ""
    finally:
        w.kernel32.CloseHandle(wintypes.HANDLE(handle))


def folder_size(folder):
    files = [path for path in Path(folder).rglob("*") if path.is_file()]
    return [len(files), round(sum(path.stat().st_size for path in files) / 1e6)]


def copy_example(name):
    """A copy of an example as it is in the repository: the application has to compile its firmware."""
    source = Path(ARGS.examples) / name
    copy = OUT_DIR / "work" / name
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(source, copy, ignore=shutil.ignore_patterns(".pcbsim", ".pio"))
    return copy / f"{name}.pcb_sim"


# --- 1 and 2. install ----------------------------------------------------------------------------------


def install(installer, folder=None):
    """Runs the installer without questions; with `folder`, into the folder a person chose instead of the usual one."""
    note("installer: MB", round(installer.stat().st_size / 1e6, 1))
    log = OUT_DIR / ("installer-setup-log.txt" if folder is None else "installer-setup-log-other-folder.txt")
    command = [str(installer), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-", f"/LOG={log}"]
    if folder is not None:
        command.append(f"/DIR={folder}")
    started = time.time()
    done = subprocess.run(command, timeout=1800)
    note("install: exit code and seconds", [done.returncode, round(time.time() - started, 1)])
    if done.returncode != 0:
        problem(f"the installer ended with code {done.returncode}")
    location = registry_value(UNINSTALL_KEY, "InstallLocation")
    note("install: where Windows says the application is", location)
    note("install: name and version in Windows' list of applications",
         [registry_value(UNINSTALL_KEY, "DisplayName"), registry_value(UNINSTALL_KEY, "DisplayVersion")])
    if not location:
        problem("Windows does not list PCBSim for this user after the installer ran")
        return None
    app = Path(location)
    expected = Path(folder) if folder is not None else Path(os.environ["LOCALAPPDATA"]) / "Programs" / "PCBSim"
    if os.path.normcase(str(app).rstrip("\\")) != os.path.normcase(str(expected)):
        problem(f"the application is in {app}, not in {expected}")
    for part in ("PCBSim.exe", "python\\python.exe", "python\\pythonw.exe", "ferramentas\\qemu\\bin\\qemu-system-xtensa.exe",
                 "ferramentas\\bin\\pio.exe", "ferramentas\\bin\\arduino-cli.exe", "ferramentas\\ngspice\\bin\\ngspice.dll",
                 "ferramentas\\ngspice\\share\\ngspice\\scripts\\spinit", "LICENSE.txt", "TERCEIROS.txt", "LEIA-ME.txt", "unins000.exe"):
        if not (app / part).is_file():
            problem(f"missing after the install: {part}")
    note("install: files and MB in the application folder", folder_size(app))
    note("install: Start menu shortcut", SHORTCUT.is_file())
    if not SHORTCUT.is_file():
        problem(f"there is no Start menu shortcut ({SHORTCUT})")
    kind = registry_value("Software\\Classes\\.pcb_sim")
    command = registry_value("Software\\Classes\\PCBSim.Projeto\\shell\\open\\command")
    note("install: what opens a .pcb_sim", [kind, command])
    if kind != "PCBSim.Projeto" or command != f'"{app / "PCBSim.exe"}" "%1"':
        problem(f"the .pcb_sim files are not associated with the installed PCBSim.exe: {kind!r}, {command!r}")
    return app


# --- 3. what is inside starts by itself ------------------------------------------------------------------


def tools(app, environment):
    for label, command in (("QEMU", [app / "ferramentas" / "qemu" / "bin" / "qemu-system-xtensa.exe", "--version"]),
                           ("arduino-cli", [app / "ferramentas" / "bin" / "arduino-cli.exe", "version"]),
                           ("PlatformIO", [app / "ferramentas" / "bin" / "pio.exe", "--version"])):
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
    done = subprocess.run([str(app / "PCBSim.exe"), "-c", f"exec(open(r'{code_file}', encoding='utf-8').read())", str(report_file)],
                          env=environment, timeout=600, stdin=subprocess.DEVNULL)
    note("inside: PCBSim.exe as a Python, exit code and seconds", [done.returncode, round(time.time() - started, 1)])
    report = json.loads(report_file.read_text(encoding="utf-8")) if report_file.is_file() else {"error": "PCBSim.exe wrote no report"}
    note("inside: what PCBSim.exe says about itself", report)
    if report.get("error"):
        problem(f"PCBSim.exe could not report on itself: {report['error'][-600:]}")
        return
    inside = os.path.normcase(str(app))
    for key in ("executable", "prefix", "resources", "qemu", "pio", "bridge", "console python"):
        if not os.path.normcase(str(report.get(key, ""))).startswith(inside):
            problem(f"{key} is not the one inside the application: {report.get(key)!r}")
    if not os.path.normcase(str((report.get("ngspice") or [""])[0])).startswith(inside):
        problem(f"ngspice is not the one inside the application: {report.get('ngspice')}")
    if os.path.normcase(report.get("executable", "")) != os.path.normcase(str(app / "PCBSim.exe")):
        problem(f"the Python of the application does not run as PCBSim.exe: {report.get('executable')!r}")
    if report.get("qemu patch warning"):
        problem(f"the QEMU inside is not the one of this PCBSim's patch: {report['qemu patch warning']}")
    if (report.get("ngspice") or [0, 0, 0])[2] < 1 or (report.get("ngspice") or [0, 0, 0, [0]])[3] != [1.0]:
        problem(f"ngspice inside the application did not solve a divider with its XSPICE models: {report.get('ngspice')}")
    if report.get("writes bytecode"):
        problem("the application would write .pyc files into its own folder")

    # The MCP server that Claude Desktop starts: the console Python of the application.
    request = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}}}
    try:
        done = subprocess.run([report["console python"], "-m", "pcbsim", "mcp"], input=(json.dumps(request) + "\n").encode("utf-8"),
                              capture_output=True, timeout=300, env=environment)
        answer = json.loads(done.stdout.decode("utf-8").splitlines()[0])
        note("inside: MCP server, exit code and who answered", [done.returncode, answer["result"]["serverInfo"]])
        if answer["result"]["serverInfo"].get("name") != "pcbsim":
            problem(f"the MCP server of the application answered {answer}")
    except Exception as error:  # whatever goes wrong here is a finding of the check
        problem(f"the MCP server of the application: {error!r}")
    leftovers = [str(path.relative_to(app)) for path in app.rglob("__pycache__") if any(path.glob("*.pyc")) and
                 any(pyc.stat().st_mtime > started - 5 for pyc in path.glob("*.pyc"))]
    note("inside: folders with .pyc files written after the install", leftovers[:5])
    if leftovers:
        problem(f"using the application wrote .pyc files into its folder: {leftovers[:3]}")


# --- 4a. opened from the Start menu, without a file: the home page ----------------------------------------------


def home(app, environment):
    process = subprocess.Popen([str(app / "PCBSim.exe")], env=environment, stdin=subprocess.DEVNULL, creationflags=w.AS_A_PERSON,
                               cwd=str(Path.home()))
    w.STARTED.append(process)
    started = time.time()
    try:
        window = w.main_window(process.pid, wait=240)
        if window is None:
            problem("home: PCBSim.exe opened no window")
            return
        note("home: window and seconds until it appeared", [window["title"], round(time.time() - started, 1)])
        port = w.wait_for("home: the application's interface answers", lambda: w.project_server(process.pid), 180, process, pause=2)
        if port:
            state = w.get_json(f"http://127.0.0.1:{port}/estado", timeout=20)
            note("home: phase and where its own pages are", [state.get("fase"), state.get("inicio")])
            if state.get("fase") != "inicio":
                problem(f"home: opened without a file, the application is not on its home page: {state.get('fase')!r}")
        time.sleep(12)
        w.screenshot("installer-app-home.png")
        names = sorted(set(name.lower() for name in w.descendants(process.pid).values()))
        note("home: programs of the application", names)
        if "pcbsim.exe" not in names or "msedgewebview2.exe" not in names:
            problem(f"home: the window is not PCBSim.exe with WebView2: {names}")
    finally:
        w.stop(process, "home")


# --- 4. the application, as a person uses it -----------------------------------------------------------------


def use(app, environment, brief=False):
    suffix = "-other-folder" if brief else ""
    blink_file, pot_file = copy_example("blink"), copy_example("potenciometro")
    if LOG_FILE.exists():
        LOG_FILE.unlink()
    process = subprocess.Popen([str(app / "PCBSim.exe"), str(blink_file)], env=environment, stdin=subprocess.DEVNULL,
                               creationflags=w.AS_A_PERSON, cwd=str(Path.home()))
    w.STARTED.append(process)
    started = time.time()
    try:
        window = w.main_window(process.pid, wait=240)
        if window is None:
            problem("app: PCBSim.exe opened no window")
            return
        note("app: window and seconds until it appeared", [{key: window[key] for key in ("title", "class", "rect", "maximized")},
                                                           round(time.time() - started, 1)])
        port = w.wait_for("app: the project's interface answers", lambda: w.project_server(process.pid), 180, process, pause=2)
        if not port:
            return
        base = f"http://127.0.0.1:{port}"
        state = w.get_json(base + "/estado", timeout=20)
        note("app: state after opening blink.pcb_sim", w.brief_state(state))
        if state.get("fase") != "preparar" or not str(state.get("ficheiro", "")).endswith("blink.pcb_sim"):
            problem("app: the window is not in Prepare on blink.pcb_sim")
        drawn = w.wait_for("app: the page shows the project", lambda: "blink" in ((w.main_window(process.pid, wait=2) or {}).get("title") or ""),
                           240, process, pause=2)
        note("app: seconds from the start until the page showed the project", round(time.time() - started, 1) if drawn else None)
        time.sleep(10)
        w.screenshot(f"installer-app-prepare{suffix}.png")

        # Simulate: nothing is compiled yet, so the application compiles with the PlatformIO it brings.
        pressed = time.time()
        note("app: answer to 'simulate'", w.post_json(base + "/fase", {"fase": "simular"}))
        programs, running, state = {}, False, {}
        while time.time() - pressed < 2400:
            if process.poll() is not None:
                problem(f"app: PCBSim.exe ended with code {process.returncode} while compiling")
                return
            for pid, name in w.descendants(process.pid).items():
                if pid != process.pid and name.lower() not in programs:
                    programs[name.lower()] = image_path(pid)
            state = w.state_of(base)
            if state.get("fase") == "simular":
                running = True
                break
            if state.get("erro"):
                break
            time.sleep(3)
        note("app: seconds from 'simulate' to the simulation running (the firmware is compiled first)", round(time.time() - pressed, 1))
        outside = sorted(f"{name}: {path}" for name, path in programs.items()
                         if path and not os.path.normcase(path).startswith((os.path.normcase(str(app)), os.path.normcase(str(Path.home() / ".platformio")),
                                                                            os.path.normcase(os.environ.get("SystemRoot", "C:\\Windows")),
                                                                            os.path.normcase("C:\\Program Files (x86)\\Microsoft\\EdgeWebView"),
                                                                            os.path.normcase("C:\\Program Files\\Microsoft\\EdgeWebView"))))
        note("app: programs it started", sorted(programs))
        note("app: programs it started from outside the application, PlatformIO's folder and Windows", outside)
        full = w.get_json(base + "/estado", timeout=30)
        (OUT_DIR / f"installer-app-compile-log{suffix}.txt").write_text("\n".join(full.get("registo") or []), encoding="utf-8")
        if not running:
            problem(f"app: the simulation did not start: {state.get('erro') or state}")
        else:
            def blinking():
                current = w.get_json(base + "/estado", timeout=20)
                changes = max((item.get("transicoes") or 0) for item in current.get("perifericos", []) if isinstance(item, dict))
                return changes >= 4 and [changes, current.get("tempo")]

            note("app: LED changes and simulated time when it was seen blinking", w.wait_for("app: the LED blinks", blinking, 240, process, pause=3))
            family = w.descendants(process.pid)
            simulators = [image_path(pid) for pid, name in family.items() if name.lower().startswith("qemu-system")]
            note("app: the QEMU that simulates", simulators)
            if not simulators or not all(os.path.normcase(path).startswith(os.path.normcase(str(app))) for path in simulators):
                problem(f"app: the simulation does not run on the QEMU inside the application: {simulators}")
            consoles = w.console_windows(set(family))
            note("app: console windows of its programs", [[item["class"], item["title"]] for item in consoles])
            if consoles:
                problem(f"app: {len(consoles)} console window(s) appeared")
            note("app: state while simulating", w.state_of(base))
            if not brief:
                w.cpu_use("app", process.pid)
                rows = w.webview_use("app", process.pid)
                if w.simulation_behind("app", rows):
                    problem(w.simulation_behind("app", rows))
            w.screenshot(f"installer-app-simulating{suffix}.png")

        # A .pcb_sim opened from Explorer (the association the installer made) goes to the window that is open.
        os.startfile(str(pot_file))
        shown = w.wait_for("app: the open window receives the file opened from Explorer",
                           lambda: str(w.get_json(base + "/estado", timeout=20).get("ficheiro", "")).endswith("potenciometro.pcb_sim"),
                           180, process, pause=2)
        if shown:
            w.wait_for("app: the window shows the second project",
                       lambda: "potenciometro" in ((w.main_window(process.pid, wait=2) or {}).get("title") or ""), 120, process, pause=2)
            note("app: window title with the file opened from Explorer", (w.main_window(process.pid, wait=5) or {}).get("title"))
        copies = [pid for pid, _, name, _ in w.processes() if name.lower() == "pcbsim.exe"]
        note("app: PCBSim.exe processes after opening the second file", len(copies))
        if len(copies) != 1:
            problem(f"app: {len(copies)} PCBSim.exe processes instead of 1 after opening a second file")
        time.sleep(8)
        w.screenshot(f"installer-app-second-file{suffix}.png")
    finally:
        w.stop(process, "app")
        if LOG_FILE.is_file():
            text = LOG_FILE.read_text(encoding="utf-8", errors="replace")
            (OUT_DIR / f"installer-app-pcbsim{suffix}.log").write_text(text, encoding="utf-8")
            note("app: firmware start and LED rhythm from the application's log", w.led_rhythm(text))
            note("app: what PCBSim said about the 3D view", [line for line in text.splitlines() if line.startswith("Vista 3D")])
        else:
            problem(f"app: no log at {LOG_FILE}")


# --- 5. uninstall ---------------------------------------------------------------------------------------------


def uninstall(app):
    started = time.time()
    done = subprocess.run([str(app / "unins000.exe"), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"], timeout=900)
    deadline = time.time() + 180
    while time.time() < deadline and (app / "PCBSim.exe").exists():
        time.sleep(2)
    time.sleep(5)
    note("uninstall: exit code and seconds", [done.returncode, round(time.time() - started, 1)])
    left = [str(path.relative_to(app)) for path in app.rglob("*")][:8] if app.exists() else []
    note("uninstall: what is left in the application folder", left)
    if left:
        problem(f"the uninstaller left files in {app}: {left}")
    for label, gone in (("the Start menu shortcut", not SHORTCUT.exists()),
                        ("the entry in Windows' list of applications", registry_value(UNINSTALL_KEY, "DisplayName") is None),
                        ("the .pcb_sim association", registry_value("Software\\Classes\\PCBSim.Projeto\\shell\\open\\command") is None)):
        if not gone:
            problem(f"after the uninstall, {label} is still there")
    kept = {"the log": LOG_FILE.is_file(), "the projects used": (OUT_DIR / "work" / "blink" / "blink.pcb_sim").is_file(),
            "PlatformIO's downloads": (Path.home() / ".platformio").is_dir()}
    note("uninstall: the person's own files that stay", kept)
    if not all(kept.values()):
        problem(f"the uninstall removed files that are the person's: {kept}")


# --- 6. once more, in a folder a person may choose ---------------------------------------------------------------


def other_folder(installer, environment):
    """Installs into a folder with spaces, accents and a Greek letter, uses the application there, uninstalls."""
    global note
    folder = OUT_DIR / "work" / "Programas do Jos\u00e9 \u03a9" / "PCBSim"
    plain = w.note

    def prefixed(key, value):
        plain(f"other folder, {key}", value)

    note = w.note = prefixed
    try:
        app = install(installer, folder)
        if app is not None:
            tools(app, environment)
            use(app, environment, brief=True)
            uninstall(app)
    finally:
        note = w.note = plain


def main():
    w.user32.SetProcessDPIAware()
    note("screen", [w.user32.GetSystemMetrics(0), w.user32.GetSystemMetrics(1)])
    environment = person_environment()
    app = None
    installer = Path(ARGS.installer).resolve()
    steps = (("install", lambda: install(installer)), ("tools", lambda: tools(app, environment)),
             ("home", lambda: home(app, environment)), ("use", lambda: use(app, environment)), ("uninstall", lambda: uninstall(app)),
             ("other folder", lambda: other_folder(installer, environment)))
    for name, step in steps:
        if name != "install" and app is None:
            break
        try:
            result = step()
            if name == "install":
                app = result
        except Exception as error:  # one step must not hide the others
            import traceback

            problem(f"{name}: {error!r}")
            traceback.print_exc()
        w.end_leftovers()
    shutil.rmtree(OUT_DIR / "work", ignore_errors=True)
    report = {"problems": w.PROBLEMS, "facts": w.FACTS}
    (OUT_DIR / "installer-check.json").write_text(json.dumps(report, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    print("PROBLEMS:", w.PROBLEMS or "none", flush=True)
    return 1 if w.PROBLEMS else 0


if __name__ == "__main__":
    sys.exit(main())
