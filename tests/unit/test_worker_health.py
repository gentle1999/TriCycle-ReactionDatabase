from tricycle_reaction_db.core import worker_health


def test_marker_requires_recent_progress_and_throttles_idle_writes(monkeypatch, tmp_path):
    marker = tmp_path / "progress"
    monkeypatch.setenv("TRICYCLE_WORKER_HEARTBEAT_FILE", str(marker))
    now = 100.0
    monkeypatch.setattr(worker_health, "monotonic", lambda: now)
    assert not worker_health.check_progress()
    worker_health.record_progress("idle")
    assert worker_health.check_progress()
    initial = marker.read_text()
    now += 10
    worker_health.record_progress("idle")
    assert marker.read_text() == initial
    worker_health.record_progress("busy")
    assert marker.read_text().startswith("busy ")
    now += 240
    assert worker_health.check_progress()
    now += 61
    assert not worker_health.check_progress()
    worker_health.record_progress("idle", poll_seconds=300)
    now += 300
    assert worker_health.check_progress()
    marker.write_text("interrupted")
    assert not worker_health.check_progress()


def test_health_probe_is_optional_outside_compose(monkeypatch):
    monkeypatch.delenv("TRICYCLE_WORKER_HEARTBEAT_FILE", raising=False)
    worker_health.record_progress("idle")
    assert not worker_health.check_progress()
