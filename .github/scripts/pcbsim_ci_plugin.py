"""pytest plugin used only by the CI runner (pcbsim_run_tests.py).

Writes one JSON line per event to the file named by PCBSIM_CI_PROGRESS, so the runner
knows which test is running (to stop a hanging one) and why a test did not pass.
It changes nothing in how the tests run.
"""
import json
import os
import time

PROGRESS = os.environ.get("PCBSIM_CI_PROGRESS")


def _write(event):
    if not PROGRESS:
        return
    try:
        event["time"] = time.time()
        with open(PROGRESS, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=True) + "\n")
    except OSError:
        pass


def _message(report):
    try:
        if report.skipped and isinstance(report.longrepr, tuple):
            return str(report.longrepr[2])
        crash = getattr(getattr(report, "longrepr", None), "reprcrash", None)
        head = crash.message if crash is not None else ""
        text = report.longreprtext
        return (head + "\n" + text[-2500:]).strip() if head else text[-3000:]
    except Exception as error:  # the plugin must never break the run
        return f"(no message: {error!r})"


def pytest_collectreport(report):
    if report.failed:
        _write({"event": "collect-error", "nodeid": report.nodeid, "message": _message(report)})


def pytest_runtest_logstart(nodeid, location):
    _write({"event": "start", "nodeid": nodeid})


def pytest_runtest_logreport(report):
    outcome = report.outcome
    if hasattr(report, "wasxfail"):
        outcome = "xfailed" if report.skipped else "xpassed"
    _write(
        {
            "event": "report",
            "nodeid": report.nodeid,
            "when": report.when,
            "outcome": outcome,
            "duration": round(getattr(report, "duration", 0.0), 3),
            "message": "" if report.passed else _message(report),
        }
    )


def pytest_runtest_logfinish(nodeid, location):
    _write({"event": "finish", "nodeid": nodeid})


def pytest_sessionfinish(session, exitstatus):
    _write({"event": "session-finish", "exitstatus": int(exitstatus)})
