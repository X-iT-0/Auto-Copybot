"""The `start` launcher: which services it starts and with what arguments."""
from wallet_tracker import launcher
from wallet_tracker.__main__ import main


def test_services_cover_up_live_sync_and_every_shard():
    names = [c.name for c in launcher.services(4, 8, 8780, 8781)]
    assert names == ["up", "live", "sync", "refresh", "m0112-0", "m0112-1", "m0112-2", "m0112-3"]
    shard = launcher.services(4, 8, 8780, 8781)[5]
    assert shard.args == ["m0112", "--shard", "1/4", "--workers", "8", "--port", "0"]  # only `live` serves the UI on 8781


def test_no_model_starts_only_up_live_sync_and_refresh():
    assert [c.name for c in launcher.services(0, 8, 8780, 8781)] == ["up", "live", "sync", "refresh"]


def test_start_refuses_when_a_port_is_taken(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "_port_busy", lambda host, port: port == 8780)
    monkeypatch.setattr(launcher, "_launch", lambda *a: (_ for _ in ()).throw(AssertionError("must not launch")))
    assert main(["start", "--db", str(tmp_path / "t.db")]) == 1


def test_pipeline_stops_at_a_failed_stage(monkeypatch, tmp_path):
    ran = []

    class P:
        def __init__(self, code):
            self.code = code

        def wait(self):
            return self.code

    class T:
        def join(self, timeout=None):
            pass

    def fake_launch(child, db):
        ran.append(child.name)
        child.proc, child.reader = P(1 if child.name == "resolutions" else 0), T()

    monkeypatch.setattr(launcher, "_launch", fake_launch)
    import threading
    launcher._run_pipeline(tmp_path / "t.db", threading.Event())
    assert ran == ["timeline", "strategy", "resolutions"]
