"""PCBSim's real window on Windows: does it open, show the board and simulate?

Scenarios, done the way a user does them:
  A. "pcbsim simular <project> --flash <image>": the window opens on the project and the
     simulation starts by itself.
  B. The application launcher without a console ("pythonw -m pcbsim.app_win file.pcb_sim"):
     the window opens in Prepare; a second launch with another file hands that file to the
     first window and exits; the simulation is started through the window's own interface;
     no console window appears for QEMU; closing the window stops everything.
  C. Control for the console windows: what happens without and with PCBSim's fix.
  D. No window: PCBSim without a console is as fast as with one.
  E. Control for A: the same run without PCBSim's watch over the process that draws the window. That
     process runs above the other programs; on a machine whose processors do the drawing (no graphics
     card) it leaves almost nothing for QEMU. PCBSim's watch then gives it normal priority.
  F. A once more, after E: the same warm start as the control, with the watch.

Screenshots and a JSON report are written to --out-dir. Windows only.
"""
import argparse
import ctypes
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from ctypes import wintypes
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("--out-dir", required=True)
parser.add_argument("--flash", required=True, help="firmware image for the blink example")
parser.add_argument("--examples", default="examples")
ARGS = parser.parse_args()

OUT_DIR = Path(ARGS.out_dir).resolve()
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
PROBLEMS = []
FACTS = {}
STARTED = []  # every program the scenarios start, so that none outlives its scenario
# GitHub's runner starts its steps below normal priority and programs started from there inherit that.
# A person starts PCBSim from the desktop or a terminal, at normal priority: so do the scenarios with a window.
AS_A_PERSON = subprocess.NORMAL_PRIORITY_CLASS
CONSOLE_CLASSES = ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "PseudoConsoleWindow")


def note(key, value):
    FACTS[key] = value
    print(f"{key}: {value}", flush=True)


def problem(text):
    PROBLEMS.append(text)
    print(f"PROBLEM: {text}", flush=True)


# --- processes and windows (plain Win32 through ctypes) ----------------------------------------


class ProcessEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


def processes():
    """Every process as (pid, parent pid, name, base priority: 8 normal, 10 above normal)."""
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = kernel32.CreateToolhelp32Snapshot(0x2, 0)
    entry = ProcessEntry()
    entry.dwSize = ctypes.sizeof(ProcessEntry)
    found = []
    more = kernel32.Process32FirstW(wintypes.HANDLE(snapshot), ctypes.byref(entry))
    while more:
        found.append((entry.th32ProcessID, entry.th32ParentProcessID, entry.szExeFile, entry.pcPriClassBase))
        more = kernel32.Process32NextW(wintypes.HANDLE(snapshot), ctypes.byref(entry))
    kernel32.CloseHandle(wintypes.HANDLE(snapshot))
    return found


def descendants(root_pid):
    """The process and everything started from it: {pid: name}."""
    everything = processes()
    names = {pid: name for pid, _, name, _ in everything}
    family = {root_pid: names.get(root_pid, "?")}
    grew = True
    while grew:
        grew = False
        for pid, parent, name, _ in everything:
            if parent in family and pid not in family:
                family[pid] = name
                grew = True
    return family


def count_named(name):
    return sum(1 for _, _, process_name, _ in processes() if process_name.lower() == name.lower())


def windows(pids=None, visible_only=True):
    """Top-level windows, optionally only those of the given processes."""
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def visit(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pids is not None and pid.value not in pids:
            return True
        if visible_only and not user32.IsWindowVisible(hwnd):
            return True
        title = ctypes.create_unicode_buffer(512)
        user32.GetWindowTextW(hwnd, title, 512)
        class_name = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_name, 256)
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        found.append({
            "hwnd": int(hwnd), "pid": pid.value, "title": title.value, "class": class_name.value,
            "rect": [rect.left, rect.top, rect.right, rect.bottom], "maximized": bool(user32.IsZoomed(hwnd)),
            "owner": int(user32.GetWindow(hwnd, 4) or 0),
        })
        return True

    user32.EnumWindows(visit, 0)
    return found


def main_window(pid, wait=90):
    """The application's window: visible, with a title, not owned, not a console."""
    deadline = time.time() + wait
    while time.time() < deadline:
        candidates = [window for window in windows({pid}) if window["title"] and not window["owner"]
                      and window["class"] not in CONSOLE_CLASSES and window["rect"][2] - window["rect"][0] > 300]
        if candidates:
            return candidates[0]
        time.sleep(1)
    return None


def console_windows(pids):
    return [window for window in windows(pids) if window["class"] in CONSOLE_CLASSES]


def screenshot(name):
    try:
        from PIL import ImageGrab

        picture = ImageGrab.grab(all_screens=True)
        picture.save(OUT_DIR / name)
        colors = picture.convert("RGB").resize((64, 48)).getcolors(64 * 48) or []
        note(f"screenshot {name}", f"{picture.size[0]}x{picture.size[1]}, {len(colors)} colours in a 64x48 sample")
        return len(colors)
    except Exception as error:  # the screenshot is evidence, not a requirement of the run
        note(f"screenshot {name}", f"not taken: {error!r}")
        return 0


def close_window(hwnd):
    user32.PostMessageW(wintypes.HWND(hwnd), 0x0010, 0, 0)  # WM_CLOSE


# --- the window's own HTTP interface -------------------------------------------------------------


def get_json(url, timeout=5):
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def post_json(url, body, timeout=30):
    request = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def wait_for(description, check, seconds, process=None, pause=1.0):
    deadline = time.time() + seconds
    last_error = None
    while time.time() < deadline:
        if process is not None and process.poll() is not None:
            problem(f"{description}: the process ended with code {process.returncode}")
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


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def listening_ports(pid):
    listing = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, errors="replace").stdout
    ports = []
    for line in listing.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[3] == "LISTENING" and parts[4] == str(pid) and parts[1].startswith("127.0.0.1:"):
            ports.append(int(parts[1].rsplit(":", 1)[1]))
    return sorted(set(ports))


def project_server(pid):
    """The port of the project's server: the one that answers /estado with a phase."""
    for port in listening_ports(pid):
        try:
            if "fase" in get_json(f"http://127.0.0.1:{port}/estado", timeout=3):
                return port
        except (OSError, ValueError, urllib.error.URLError):
            continue
    return None


def brief_state(state):
    peripherals = []
    for item in state.get("perifericos", [])[:8]:
        if isinstance(item, dict):
            peripherals.append({key: item[key] for key in ("ref", "tipo", "texto", "estado", "transicoes") if key in item})
    numbers = {key: value for key, value in state.items() if isinstance(value, (int, float)) and not isinstance(value, bool)}
    return {"fase": state.get("fase"), "erro": state.get("erro"), "nome": state.get("nome"),
            "ficheiro": state.get("ficheiro"), "tem_placa": state.get("tem_placa"), "perifericos": peripherals, "numbers": numbers}


def cpu_seconds_each(pids):
    """CPU time used so far by each of these processes: {pid: seconds}."""
    used = {}
    kernel32.OpenProcess.restype = wintypes.HANDLE
    for pid in pids:
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            continue
        created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
        if kernel32.GetProcessTimes(wintypes.HANDLE(handle), ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user)):
            used[pid] = sum((part.dwHighDateTime << 32) | part.dwLowDateTime for part in (kernel, user)) / 1e7
        kernel32.CloseHandle(wintypes.HANDLE(handle))
    return used


def cpu_seconds(pids):
    """CPU time used so far by each program name among these processes ({pid: name})."""
    totals = {}
    for pid, seconds in cpu_seconds_each(pids).items():
        name = pids[pid].lower()
        totals[name] = totals.get(name, 0.0) + seconds
    return totals


def cpu_use(label, root_pid, seconds=5.0):
    """Which programs under the window use the processors while it simulates (cores busy, per program)."""
    before = cpu_seconds(descendants(root_pid))
    time.sleep(seconds)
    after = cpu_seconds(descendants(root_pid))
    use = {name: round((after[name] - before.get(name, 0.0)) / seconds, 2) for name in after}
    note(f"{label}: processor cores busy, per program", {name: value for name, value in sorted(use.items()) if value >= 0.01})
    note(f"{label}: logical processors of this machine", os.cpu_count())


class ThreadEntry(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ThreadID", wintypes.DWORD),
        ("th32OwnerProcessID", wintypes.DWORD), ("tpBasePri", ctypes.c_long), ("tpDeltaPri", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
    ]


def thread_times(pid):
    """{thread id: (base priority, CPU seconds used so far)} for the threads of one process."""
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel32.OpenThread.restype = wintypes.HANDLE
    snapshot = kernel32.CreateToolhelp32Snapshot(0x4, 0)  # TH32CS_SNAPTHREAD
    entry = ThreadEntry()
    entry.dwSize = ctypes.sizeof(ThreadEntry)
    found = {}
    more = kernel32.Thread32First(wintypes.HANDLE(snapshot), ctypes.byref(entry))
    while more:
        if entry.th32OwnerProcessID == pid:
            handle = kernel32.OpenThread(0x0800, False, entry.th32ThreadID)  # THREAD_QUERY_LIMITED_INFORMATION
            if handle:
                created, exited, kernel, user = (wintypes.FILETIME() for _ in range(4))
                if kernel32.GetThreadTimes(wintypes.HANDLE(handle), ctypes.byref(created), ctypes.byref(exited), ctypes.byref(kernel), ctypes.byref(user)):
                    ticks = sum((part.dwHighDateTime << 32) | part.dwLowDateTime for part in (kernel, user))
                    found[entry.th32ThreadID] = (entry.tpBasePri, ticks / 1e7)
                kernel32.CloseHandle(wintypes.HANDLE(handle))
        more = kernel32.Thread32Next(wintypes.HANDLE(snapshot), ctypes.byref(entry))
    kernel32.CloseHandle(wintypes.HANDLE(snapshot))
    return found


def thread_use(pid, seconds=3.0):
    """The threads of one process by base priority: {priority: [how many threads, cores they keep busy]}."""
    before = thread_times(pid)
    time.sleep(seconds)
    after = thread_times(pid)
    table = {}
    for thread, (priority, used) in after.items():
        count, busy = table.get(priority, (0, 0.0))
        table[priority] = (count + 1, busy + (used - before.get(thread, (priority, used))[1]) / seconds)
    return {str(priority): [count, round(busy, 2)] for priority, (count, busy) in sorted(table.items())}


def command_lines(name):
    """{pid: command line} of the processes with this program name (Windows tells, through PowerShell)."""
    script = (f"Get-CimInstance Win32_Process -Filter \"Name='{name}'\" | "
              "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }")
    try:
        listing = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                                 capture_output=True, text=True, errors="replace", timeout=240, stdin=subprocess.DEVNULL).stdout
    except (OSError, subprocess.TimeoutExpired):
        return {}
    found = {}
    for line in listing.splitlines():
        pid, _, command = line.partition("\t")
        if pid.strip().isdigit():
            found[int(pid)] = command
    return found


def webview_kind(command):
    """What a WebView2 process is, from its command line: browser, gpu-process, renderer, utility..."""
    parts = command.split()
    kind = next((part[len("--type="):] for part in parts if part.startswith("--type=")), "browser" if command else "?")
    if kind == "utility":
        detail = next((part.split("=", 1)[1] for part in parts if part.startswith("--utility-sub-type=")), "")
        if detail:
            kind = f"utility ({detail.rsplit('.', 1)[-1]})"
    return kind


def webview_use(label, root_pid, seconds=5.0):
    """The WebView2 processes under the window, one by one: what each is, its priority, the cores it keeps busy."""
    family = [pid for pid, name in descendants(root_pid).items() if name.lower() == "msedgewebview2.exe"]
    commands = command_lines("msedgewebview2.exe")
    priorities = {pid: priority for pid, _, _, priority in processes()}
    before = cpu_seconds_each(family)
    time.sleep(seconds)
    after = cpu_seconds_each(family)
    rows = []
    for pid in family:
        if pid in after:
            rows.append([webview_kind(commands.get(pid, "")), priorities.get(pid), round((after[pid] - before.get(pid, 0.0)) / seconds, 2)])
    rows.sort(key=lambda row: -row[2])
    note(f"{label}: WebView2 processes (kind, base priority where 8 is normal and 10 above normal, cores busy)", rows)
    browser = next((commands[pid] for pid in family if webview_kind(commands.get(pid, "")) == "browser"), "")
    note(f"{label}: feature switches WebView2 was started with",
         [part for part in browser.split() if part.startswith(("--disable-features=", "--enable-features="))])
    drawing = next((pid for pid in family if webview_kind(commands.get(pid, "")) == "gpu-process"), None)
    note(f"{label}: how the process that draws was started",
         [part for part in commands.get(drawing, "").split()
          if part.startswith(("--use-", "--disable-gpu", "--enable-unsafe", "--gpu-preferences")) and len(part) < 60])
    if drawing is not None:
        note(f"{label}: threads of the process that draws, base priority: [how many, cores busy]", thread_use(drawing))
    simulators = [priorities.get(pid) for pid, name in descendants(root_pid).items() if name.lower().startswith("qemu-system")]
    note(f"{label}: base priority of PCBSim and of its QEMU (8 normal, 10 above normal)", [priorities.get(root_pid), simulators])
    return rows


def above_normal_seen(root_pid, started, seconds):
    """For some seconds, once a second: does a WebView2 process under the window run above normal priority?
    Returns when that was first and last seen, in seconds after the start (None, None if never)."""
    first = last = None
    deadline = time.time() + seconds
    while time.time() < deadline:
        family = descendants(root_pid)
        priorities = {pid: priority for pid, _, _, priority in processes()}
        if any(name.lower() == "msedgewebview2.exe" and priorities.get(pid, 0) > 8 for pid, name in family.items()):
            last = round(time.time() - started, 1)
            first = last if first is None else first
        time.sleep(1)
    return [first, last]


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
        "first LED change (simulated s)": changes[0] if changes else None,
        "last LED change (simulated s)": changes[-1] if changes else None,
        "LED changes": len(changes),
        "median gap (s)": gaps[len(gaps) // 2] if gaps else None,
        "longest gap (s)": gaps[-1] if gaps else None,
        "gaps over 1 s": sum(1 for gap in gaps if gap > 1.0),
    }


def state_of(base):
    """The window's state in brief; on a machine kept busy by the drawing, the answer may not come."""
    try:
        return brief_state(get_json(base + "/estado", timeout=20))
    except (OSError, ValueError, urllib.error.URLError) as error:
        return {"no answer within 20 s": repr(error)}


def end_leftovers():
    """Nothing a scenario started may still run when the next one begins: it would take its processors."""
    for process in STARTED:
        if process.poll() is None:
            print(f"ending a program left running (pid {process.pid})", flush=True)
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
    STARTED.clear()
    subprocess.run(["taskkill", "/F", "/IM", "qemu-system-xtensa.exe"], capture_output=True)


def stop(process, label):
    """Close through the window, as the user does, and see what is left behind."""
    window = main_window(process.pid, wait=5)
    if window:
        close_window(window["hwnd"])
    try:
        process.wait(timeout=45)
        note(f"{label}: exit code after closing the window", process.returncode)
        if process.returncode != 0:
            problem(f"{label}: exit code {process.returncode} after closing the window")
    except subprocess.TimeoutExpired:
        problem(f"{label}: still running 45 s after its window was closed")
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)
    time.sleep(3)
    left = count_named("qemu-system-xtensa.exe")
    note(f"{label}: QEMU processes left behind", left)
    if left:
        problem(f"{label}: {left} QEMU process(es) left running")
        subprocess.run(["taskkill", "/F", "/IM", "qemu-system-xtensa.exe"], capture_output=True)


def project_copy(name, flash):
    """A copy of an example whose .pcb_sim names a ready firmware image, so nothing is compiled."""
    source = Path(ARGS.examples) / name
    copy = OUT_DIR / "work" / name
    shutil.rmtree(copy, ignore_errors=True)
    shutil.copytree(source, copy, ignore=shutil.ignore_patterns(".pcbsim", ".pio"))
    project_file = copy / f"{name}.pcb_sim"
    text = project_file.read_text(encoding="utf-8")
    assert '[firmware]\npasta = "firmware"\n' in text, "the example's .pcb_sim changed"
    text = text.replace('[firmware]\npasta = "firmware"\n', f'[firmware]\npasta = "firmware"\nflash = "{Path(flash).as_posix()}"\n')
    project_file.write_text(text, encoding="utf-8", newline="\n")
    return copy, project_file


# --- A, E and F. pcbsim simular: the window on the project, simulating --------------------------------


def window_run(label, flash, environment=None, picture=None, must_blink=True):
    """`pcbsim simular <project> --flash <image>` with its window; returns the LED's rhythm and the WebView2 processes."""
    port = free_port()
    blink, _ = project_copy("blink", flash)
    log_path = OUT_DIR / f"window-{label.lower()}-log.txt"
    rows = []
    with open(log_path, "wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "pcbsim", "simular", str(blink), "--porta", str(port), "--flash", flash, "--serie"],
            stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=environment, creationflags=AS_A_PERSON,
        )
        STARTED.append(process)
        started = time.time()
        base = f"http://127.0.0.1:{port}"
        try:
            if wait_for(f"{label}: the project's interface answers", lambda: get_json(base + "/estado"), 150, process):
                note(f"{label}: seconds until the interface answered", round(time.time() - started, 1))
                window = main_window(process.pid)
                if window is None:
                    problem(f"{label}: no window appeared")
                else:
                    note(f"{label}: window", {key: window[key] for key in ("title", "class", "rect", "maximized")})
                running = wait_for(f"{label}: the simulation is running",
                                   lambda: get_json(base + "/estado", timeout=20).get("fase") == "simular", 180, process, pause=2)
                # Let the 3D view draw and the LED blink a few times, and meanwhile follow the drawing process.
                note(f"{label}: a WebView2 process above normal priority, first and last seen (seconds after the start)",
                     above_normal_seen(process.pid, started, 15))
                family = descendants(process.pid)
                webviews = sum(1 for name in family.values() if name.lower() == "msedgewebview2.exe")
                note(f"{label}: WebView2 processes of the window", webviews)
                if not webviews:
                    problem(f"{label}: no WebView2 process, so the window is not the Edge (Chromium) one")
                note(f"{label}: QEMU running under the window", sum(1 for name in family.values() if name.lower() == "qemu-system-xtensa.exe"))
                if picture:
                    colours = screenshot(picture)
                    if 0 < colours < 12:
                        problem(f"{label}: the screenshot looks blank ({colours} colours)")
                if running:
                    note(f"{label}: state", state_of(base))
                    cpu_use(label, process.pid)
                    note(f"{label}: state 5 s later", state_of(base))
                    rows = webview_use(label, process.pid)
                window = main_window(process.pid, wait=5)
                if window:
                    note(f"{label}: window title while simulating", window["title"])
        finally:
            stop(process, label)
    text = log_path.read_text(encoding="utf-8", errors="replace")
    events = [line for line in text.splitlines() if line.startswith("[") and "s] " in line]
    note(f"{label}: events printed while the window simulated", len(events))
    note(f"{label}: first events", events[:6])
    if must_blink and len([line for line in events if "s\u00e9rie" not in line]) < 3:
        problem(f"{label}: fewer than 3 LED changes while simulating in the window")
    rhythm = led_rhythm(text)
    note(f"{label}: firmware start and LED rhythm (it blinks every 0.5 s)", rhythm)
    note(f"{label}: what PCBSim said about the 3D view", [line for line in text.splitlines() if line.startswith("Vista 3D")])
    note(f"{label}: end of the log", text[-1200:])
    return rhythm, rows


def drawing_ahead(rows):
    """The WebView2 processes that keep more than a core busy and still run above normal priority."""
    return [row for row in rows if (row[1] or 0) > 8 and row[2] > 1.2]


def simulation_behind(label, rows):
    """With the processors drawing the 3D view (more than a core busy), PCBSim and QEMU must run ahead of the drawing."""
    busy = [row for row in rows if row[2] > 1.2]
    priorities = FACTS.get(f"{label}: base priority of PCBSim and of its QEMU (8 normal, 10 above normal)") or [None, []]
    if not busy:
        return None
    drawing = max((row[1] or 0) for row in busy)
    if (priorities[0] or 0) <= drawing or any((priority or 0) <= drawing for priority in priorities[1]):
        return f"{label}: the processors draw the 3D view {busy}, yet PCBSim and QEMU are not ahead of it: {priorities}"
    return None


def scenario_a(flash):
    """PCBSim as it is, first start of the window on this machine."""
    environment = dict(os.environ)
    environment.pop("PCBSIM_VIGIA_DESENHO", None)
    _, rows = window_run("A", flash, environment, picture="window-a-simulating.png")
    if drawing_ahead(rows):
        problem(f"A: the process that draws the window still runs ahead of the simulation: {drawing_ahead(rows)}")


def scenario_e(flash):
    """The control: the same run without PCBSim's watch over the process that draws."""
    environment = dict(os.environ)
    environment["PCBSIM_VIGIA_DESENHO"] = "0"
    _, rows = window_run("E", flash, environment, must_blink=False)
    note("E: in the control, processes that draw ahead of the simulation", drawing_ahead(rows))


def scenario_f(flash):
    """PCBSim as it is, once more: a warm start like the control's."""
    environment = dict(os.environ)
    environment.pop("PCBSIM_VIGIA_DESENHO", None)
    rhythm, rows = window_run("F", flash, environment)
    if drawing_ahead(rows):
        problem(f"F: the process that draws the window still runs ahead of the simulation: {drawing_ahead(rows)}")
    if simulation_behind("F", rows):
        problem(simulation_behind("F", rows))
    control = FACTS.get("E: firmware start and LED rhythm (it blinks every 0.5 s)") or {}
    note("F against E (the control): LED changes, firmware start in simulated seconds, longest gap",
         {"with the watch": [rhythm["LED changes"], rhythm["firmware start (simulated s)"], rhythm["longest gap (s)"]],
          "without": [control.get("LED changes"), control.get("firmware start (simulated s)"), control.get("longest gap (s)")]})


# --- B. the launcher without a console, one single window ------------------------------------------


def scenario_b(flash):
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.is_file():
        problem(f"B: there is no {pythonw}")
        return
    _, blink_file = project_copy("blink", flash)
    _, pot_file = project_copy("potenciometro", flash)
    log_file = Path(os.environ["LOCALAPPDATA"]) / "pcbsim" / "Logs" / "pcbsim.log"
    if log_file.exists():
        log_file.unlink()
    first = subprocess.Popen([str(pythonw), "-m", "pcbsim.app_win", str(blink_file)], stdin=subprocess.DEVNULL, creationflags=AS_A_PERSON)
    STARTED.append(first)
    try:
        window = main_window(first.pid, wait=150)
        if window is None:
            problem("B: the launcher opened no window")
            return
        note("B: window", {key: window[key] for key in ("title", "class", "rect", "maximized")})
        port = wait_for("B: the project's interface answers", lambda: project_server(first.pid), 90, first, pause=2)
        if not port:
            return
        base = f"http://127.0.0.1:{port}"
        state = get_json(base + "/estado", timeout=20)
        note("B: state after opening blink.pcb_sim", brief_state(state))
        if state.get("fase") != "preparar" or not str(state.get("ficheiro", "")).endswith("blink.pcb_sim"):
            problem("B: the window is not in Prepare on blink.pcb_sim")
        time.sleep(10)
        screenshot("window-b-prepare.png")
        note("B: log file written", log_file.is_file() and log_file.stat().st_size > 0)
        if not log_file.is_file():
            problem(f"B: no log at {log_file}")

        # A second launch with another file: it must hand the file over and exit.
        started = time.time()
        try:
            second = subprocess.run([str(pythonw), "-m", "pcbsim.app_win", str(pot_file)], stdin=subprocess.DEVNULL, timeout=90,
                                    creationflags=AS_A_PERSON)
            note("B: second launch exit code and seconds", [second.returncode, round(time.time() - started, 1)])
            if second.returncode != 0:
                problem(f"B: the second launch ended with code {second.returncode}")
        except subprocess.TimeoutExpired:
            problem("B: the second launch did not exit (a second window?)")
        shown = wait_for("B: the first window shows the second file",
                         lambda: str(get_json(base + "/estado").get("ficheiro", "")).endswith("potenciometro.pcb_sim"), 90, first, pause=2)
        app_windows = [w for w in windows(set(descendants(first.pid))) if w["title"] and not w["owner"] and w["class"] not in CONSOLE_CLASSES
                       and w["rect"][2] - w["rect"][0] > 300 and w["class"].startswith("WindowsForms")]
        note("B: application windows after the second launch", len(app_windows))
        if len(app_windows) != 1:
            problem(f"B: {len(app_windows)} application windows instead of 1")
        if shown:
            # The page itself has to change, not only the program behind it: the page sets the window's title.
            title = wait_for("B: the window shows the second project",
                             lambda: "potenciometro" in ((main_window(first.pid, wait=2) or {}).get("title") or ""), 60, first, pause=2)
            note("B: window title with the second file", (main_window(first.pid, wait=5) or {}).get("title"))
            time.sleep(8)
            screenshot("window-b-second-file.png")
        # How long a hand-off takes, and where the time goes.
        for label, code in (("starting pythonw alone", "pass"), ("importing pcbsim.app_win", "import pcbsim.app_win")):
            started = time.time()
            subprocess.run([str(pythonw), "-c", code], stdin=subprocess.DEVNULL, timeout=120)
            note(f"B: seconds for {label}", round(time.time() - started, 2))
        timing = subprocess.run(
            [sys.executable, "-c", "import time; from pcbsim import app_win; t = time.time(); print(app_win.entregar(None), round(time.time() - t, 2))"],
            capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        note("B: 'come to the front' hand-off, result and seconds", timing.stdout.strip() or timing.stderr.strip()[-300:])

        # Simulate from the window's own interface; QEMU must not bring a console window.
        answer = post_json(base + "/fase", {"fase": "simular"})
        note("B: answer to 'simulate'", answer)
        running = wait_for("B: the simulation is running", lambda: get_json(base + "/estado").get("fase") == "simular", 180, first, pause=2)
        if running:
            time.sleep(12)
            family = descendants(first.pid)
            note("B: processes under the window", sorted(set(name.lower() for name in family.values())))
            consoles = console_windows(set(family))
            note("B: console windows of the window's programs", [[w["class"], w["title"]] for w in consoles])
            if consoles:
                problem(f"B: {len(consoles)} console window(s) appeared for the programs PCBSim runs")
            if not any(name.lower() == "qemu-system-xtensa.exe" for name in family.values()):
                problem("B: QEMU is not running under the window")
            note("B: state while simulating", state_of(base))
            cpu_use("B", first.pid)
            note("B: state 5 s later", state_of(base))
            rows = webview_use("B", first.pid)
            if drawing_ahead(rows):
                problem(f"B: the process that draws the window still runs ahead of the simulation: {drawing_ahead(rows)}")
            if simulation_behind("B", rows):
                problem(simulation_behind("B", rows))
            # On a machine without a graphics card the processors draw the 3D view and share them with QEMU,
            # so the firmware may boot more slowly here: wait for the LED instead of expecting it at once.
            started = time.time()

            def led_changes():
                state = get_json(base + "/estado")
                changes = max((item.get("transicoes") or 0) for item in state.get("perifericos", []) if isinstance(item, dict))
                return changes >= 2 and [changes, state.get("tempo")]

            blinking = wait_for("B: the LED blinks in the window", led_changes, 240, first, pause=3)
            note("B: LED changes and simulated time when it was seen blinking, and seconds waited", [blinking, round(time.time() - started, 1)])
            screenshot("window-b-simulating.png")
        else:
            note("B: state", state_of(base))
    finally:
        stop(first, "B")
        if log_file.is_file():
            text = log_file.read_text(encoding="utf-8", errors="replace")
            (OUT_DIR / "window-b-pcbsim.log").write_text(text, encoding="utf-8")
            rhythm = led_rhythm(text)
            note("B: LED rhythm, simulation started with the 3D view already on the screen", rhythm)
            # Without PCBSim's watch this took 30 to 34 simulated seconds on the machine of the checks (2 s with no window).
            if (rhythm["first LED change (simulated s)"] or 999) > 15:
                problem(f"B: the firmware needed {rhythm['first LED change (simulated s)']} simulated seconds to start with the 3D view on the screen")
            note("B: what PCBSim said about the 3D view", [line for line in text.splitlines() if line.startswith("Vista 3D")])
            note("B: end of the application's log", text[-1500:])


# --- C. control: console windows without and with the fix ------------------------------------------


def scenario_c():
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    child = "import subprocess, sys, time\n{fix}p = subprocess.Popen(['ping', '-n', '8', '127.0.0.1'], stdout=subprocess.DEVNULL)\ntime.sleep(6)\n"
    for label, fix in (("without the fix", ""), ("with the fix", "from pcbsim import plataforma\nplataforma.sem_janelas_de_consola()\n")):
        process = subprocess.Popen([str(pythonw), "-c", child.format(fix=fix)], stdin=subprocess.DEVNULL)
        time.sleep(3)
        consoles = console_windows(set(descendants(process.pid)))
        note(f"C: console windows {label}", len(consoles))
        process.wait(timeout=30)
        if label == "with the fix" and consoles:
            problem("C: a console window appeared although the fix was applied")


# --- D. no window: is a PCBSim without a console as fast as one with a console? ---------------------


def scenario_d(flash):
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    blink, _ = project_copy("blink", flash)
    for label, program in (("with a console (python)", sys.executable), ("without a console (pythonw)", str(pythonw))):
        out_path = OUT_DIR / f"window-d-{Path(program).stem}.txt"
        with open(out_path, "wb") as out:
            started = time.time()
            completed = subprocess.run(
                [program, "-m", "pcbsim", "simular", str(blink), "--sem-interface", "--flash", flash, "--duracao", "6", "--serie"],
                stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=300)
        text = out_path.read_text(encoding="utf-8", errors="replace")
        pace = next((line for line in text.splitlines() if line.startswith("Ritmo:")), "")
        summary = next((line for line in text.splitlines() if line.startswith("Resumo")), "")
        note(f"D: {label}", [completed.returncode, round(time.time() - started, 1), pace, summary])
        if completed.returncode != 0 or "D1" not in summary:
            problem(f"D: the simulation {label} did not finish well")
        if "terminou com erro" in text:
            problem(f"D: {label}: PCBSim said QEMU ended with an error after stopping it itself")


def versions():
    """Which pywebview and which WebView2 runtime drew the window."""
    try:
        from importlib import metadata

        note("pywebview", metadata.version("pywebview"))
    except Exception as error:  # a fact for the report, not a requirement of the run
        note("pywebview", f"unknown: {error!r}")
    import winreg

    client = "Microsoft\\EdgeUpdate\\Clients\\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\" + client),
                      (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + client), (winreg.HKEY_CURRENT_USER, "SOFTWARE\\" + client)):
        try:
            with winreg.OpenKey(root, key) as handle:
                note("WebView2 runtime", str(winreg.QueryValueEx(handle, "pv")[0]))
                return
        except OSError:
            continue
    note("WebView2 runtime", "not found in the registry")


def main():
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    user32.SetProcessDPIAware()
    note("screen", [user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)])
    flash = str(Path(ARGS.flash).resolve())
    versions()
    own = {pid: priority for pid, _, _, priority in processes()}.get(os.getpid())
    note("base priority this check runs with (8 is normal; GitHub's runner starts its steps below normal)", own)
    scenarios = ((scenario_a, (flash,)), (scenario_e, (flash,)), (scenario_f, (flash,)), (scenario_b, (flash,)),
                 (scenario_c, ()), (scenario_d, (flash,)))
    for scenario, arguments in scenarios:
        try:
            scenario(*arguments)
        except Exception as error:  # one scenario must not hide the others
            import traceback

            problem(f"{scenario.__name__}: {error!r}")
            traceback.print_exc()
        end_leftovers()
    shutil.rmtree(OUT_DIR / "work", ignore_errors=True)
    report = {"problems": PROBLEMS, "facts": FACTS}
    (OUT_DIR / "window-check.json").write_text(json.dumps(report, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    print("PROBLEMS:", PROBLEMS or "none", flush=True)
    return 1 if PROBLEMS else 0


if __name__ == "__main__":
    sys.exit(main())
