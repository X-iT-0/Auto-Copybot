"""`python -m wallet_tracker start`: every long-running service in one terminal.

Starts the tracker + web UI (`up`, :8780), the live engine + paper bots (`live`, :8781), the history sync (`sync`,
which adds every wallet's new activity to history_delta.db), the recalculation of changed wallets (`refresh`) and the COPY-M0112 model job
(`m0112`, one process per shard) as child processes. Each child's output is shown with its name in front and also
appended to logs/<name>.log. A service that stops on its own is started again (waiting longer after each quick crash).
Ctrl+C stops them all: the console passes it to every child, which shuts down as it would on its own; any still
running after 20 s is killed.

With --pipeline it also runs the plan v2 analysis stages once, one after another, beside the services
(timeline -> strategy -> resolutions -> brackets -> verdicts -> stage4 -> walkforward -> weights -> candidates). The whole-history
load (`universe --history`) is not part of it: it runs for days and is started on its own.
"""

from __future__ import annotations

import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from .paths import ROOT

LOG_DIR = ROOT / "logs"
PIPELINE = ["timeline", "strategy", "resolutions", "brackets", "verdicts", "stage4", "walkforward", "weights", "candidates"]
_print_lock = threading.Lock()


@dataclass
class Child:
    name: str
    args: list[str]
    service: bool = True  # services are restarted when they stop; pipeline steps are not
    proc: subprocess.Popen | None = None
    started: float = 0.0
    wait: float = 0.0  # seconds before the next restart: 5 s, doubled after each quick crash, at most 5 min
    restart_at: float | None = None
    reader: threading.Thread | None = field(default=None, repr=False)


def _say(name: str, line: str) -> None:
    with _print_lock:
        print(f"[{name:>9}] {line}", flush=True)


def _pump(child: Child) -> None:
    """Copy one child's output to the terminal (prefixed) and to logs/<name>.log."""
    assert child.proc and child.proc.stdout
    with open(LOG_DIR / f"{child.name}.log", "a", encoding="utf8") as log:
        for line in child.proc.stdout:
            line = line.rstrip("\r\n")
            _say(child.name, line)
            log.write(line + "\n")
            log.flush()


def _launch(child: Child, db: Path) -> None:
    cmd = [sys.executable, "-X", "utf8", "-u", "-m", "wallet_tracker", *child.args, "--db", str(db)]
    child.proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                  encoding="utf8", errors="replace", bufsize=1)
    child.started = time.monotonic()
    child.reader = threading.Thread(target=_pump, args=(child,), daemon=True)
    child.reader.start()
    _say(child.name, f"started (pid {child.proc.pid}): {' '.join(child.args)}")


def _port_busy(host: str, port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def services(shards: int, workers: int, up_port: int, live_port: int) -> list[Child]:
    out = [Child("up", ["up", "--port", str(up_port)]), Child("live", ["live", "--port", str(live_port)]),
           Child("sync", ["sync", "--threads", "8", "--rate", "150"]),  # keeps every wallet's history up to date
           Child("refresh", ["refresh"])]  # recalculates the wallets whose history changed
    # the live process serves the UI on live_port, so no shard serves one (--port 0)
    out += [Child(f"m0112-{i}", ["m0112", "--shard", f"{i}/{shards}", "--workers", str(workers), "--port", "0"])
            for i in range(shards)]
    return out


def _run_pipeline(db: Path, stop: threading.Event) -> None:
    """The analysis stages in order; a failed stage stops the pipeline (the later ones read its output)."""
    for stage in PIPELINE:
        if stop.is_set():
            return
        child = Child(stage, [stage], service=False)
        _launch(child, db)
        code = child.proc.wait()
        child.reader.join(timeout=5)
        if code != 0:
            _say("pipeline", f"{stage} failed (exit {code}); later stages skipped. See logs/{stage}.log")
            return
        _say("pipeline", f"{stage} done")
    _say("pipeline", "all stages done")


def start(db: Path, shards: int = 4, workers: int = 8, up_port: int = 8780, live_port: int = 8781,
          pipeline: bool = False, no_model: bool = False) -> int:
    LOG_DIR.mkdir(exist_ok=True)
    busy = [p for p in (up_port, live_port) if _port_busy("127.0.0.1", p)]
    if busy:
        print(f"port {', '.join(map(str, busy))} is in use: the services already run (close their windows first).")
        return 1
    children = services(0 if no_model else shards, workers, up_port, live_port)
    for c in children:
        _launch(c, db)
    stop = threading.Event()
    if pipeline:
        threading.Thread(target=_run_pipeline, args=(db, stop), daemon=True).start()
    print(f"\nweb UI: http://127.0.0.1:{live_port} (tracker: http://127.0.0.1:{up_port}). Ctrl+C stops everything.\n",
          flush=True)
    try:
        while True:
            time.sleep(1)
            for c in children:
                if c.proc.poll() is None:
                    continue
                now = time.monotonic()
                if c.restart_at is None:
                    ran = now - c.started
                    c.wait = 5.0 if ran > 300 else min(max(c.wait, 2.5) * 2, 300)
                    c.restart_at = now + c.wait
                    _say(c.name, f"stopped (exit {c.proc.returncode}) after {ran:.0f}s; starting again in {c.wait:.0f}s")
                elif now >= c.restart_at:
                    c.restart_at = None
                    _launch(c, db)
    except KeyboardInterrupt:
        stop.set()
        print("\nstopping every service...", flush=True)
        deadline = time.monotonic() + 20
        running = [c for c in children if c.proc and c.proc.poll() is None]
        while True:
            try:
                for c in running:
                    c.proc.wait(timeout=max(0.1, deadline - time.monotonic()))
                break
            except subprocess.TimeoutExpired:
                for c in running:
                    if c.proc.poll() is None:
                        _say(c.name, "still running after 20 s: killed")
                        c.proc.kill()
                break
            except KeyboardInterrupt:  # a second Ctrl+C: kill now
                for c in running:
                    if c.proc.poll() is None:
                        c.proc.kill()
                break
        print("all stopped.", flush=True)
    return 0
