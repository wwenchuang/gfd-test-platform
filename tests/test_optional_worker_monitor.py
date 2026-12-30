"""Offline journal samples and the web worker's private queue schema, never a real worker."""
import json
import sqlite3
import sys
from unittest.mock import Mock

from test_server_log_monitor import MOBILE, monitor, result
from task_server.services import server_log_monitor_status as view

VISUAL = "midscene-visual-regression.service"
WEB = "midscene-web-acceptance.service"
NOW = 1800000000


def receipt(status="ok", errors=0):
    return {"MESSAGE": json.dumps(dict(status=status, scanned=2, reviewed=1, errors=errors))}


def visual(*rows):
    return monitor.observe(VISUAL, NOW - 300, NOW, Mock(side_effect=[result([{}]), result(rows)]))


def test_visual_uses_real_receipts_and_never_recovers_on_quiet_window(tmp_path, monkeypatch):
    monkeypatch.setattr(view, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(view.time, "time", lambda: NOW + 1800)
    send = Mock(return_value="sent")
    def run(t, *rows):
        return monitor.scan([VISUAL], tmp_path, NOW + t, observe_unit=lambda *_: visual(*rows), deliver=send)[VISUAL]
    assert run(0, receipt("partial", 1))["worker_issue"] == "partial"
    assert run(300)["worker_issue"] == "partial"
    assert run(600, receipt("deferred"))["worker_issue"] == "partial"
    assert send.call_count == 1
    assert run(900, {"MESSAGE": '{"status":"ok","errors":false,"reviewed":0,"scanned":0,"token":"PRIVATE"}'}
               )["worker_issue"] == "partial"
    assert run(1200, receipt())["worker_issue"] is None
    assert send.call_count == 2 and "恢复" in send.call_args.args[0]
    run(1500)
    source = view.read_status()["sources"][-1]
    assert source["unit"] == VISUAL and source["worker"]["status"] == "ok"
    assert source["worker"]["reviewed"] == 1
    assert source["last_healthy"] == source["last_recovered"] == NOW + 1200
    assert source["last_complete"] == NOW + 1500
    assert "PRIVATE" not in view.STATE_PATH.read_text()


def test_visual_deferred_and_missing_are_different_and_never_fabricate_a_backlog():
    state = {}
    for n in range(6):
        state = monitor._advance(VISUAL, state, visual(*([receipt("deferred")] if not n else [])), NOW + 300*n)
        if n < 4:
            assert state["worker"]["status"] == "deferred" and not state["worker_issue"]
    assert state["worker_issue"] == "missing"
    assert "积压" not in state["last_alert"]
    state = monitor._advance(VISUAL, state, visual(receipt()), NOW + 1800)
    assert state["last_recovered"] == NOW + 1800 and not state["worker_issue"]
    state = monitor._advance(VISUAL, state, visual({"MESSAGE": "ERROR: PRIVATE"}), NOW + 2100)
    assert state["error_active"]
    assert monitor._advance(VISUAL, state, visual(), NOW + 2400)["error_active"]


def test_web_queue_is_aggregate_only_read_only_and_follows_real_timeouts(tmp_path, monkeypatch):
    from task_server import identity
    db = tmp_path / 'web-acceptance.sqlite3'
    monkeypatch.setattr(identity, 'default_db_path', lambda: tmp_path / 'identity.sqlite3')
    monkeypatch.setattr(monitor.time, 'time', lambda: NOW)
    def observe():
        return monitor.observe(WEB, NOW - 300, NOW, Mock(side_effect=[result([{}]), result([])]))
    assert observe()["worker"]["status"] == "unknown" and not db.exists()
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE heartbeat (slot INTEGER PRIMARY KEY,stamp INTEGER)")
        conn.execute("CREATE TABLE runs (status TEXT, created INTEGER, lease INTEGER, record TEXT)")
        conn.execute("INSERT INTO heartbeat VALUES(1,?)", (NOW*1000-89999,))
        conn.executemany("INSERT INTO runs VALUES(?,?,?,'PRIVATE')", [
            ('queued', NOW*1000-1800000, None), ('queued', NOW*1000-1800001, None),
            ('running', 1, NOW*1000), ('interrupted', 1, None)])
    original = db.read_bytes()
    obs = observe()
    assert obs["worker"]["status"] == "backlog"
    assert obs["worker"]["queued"] == 2 and obs["worker"]["overdue"] == obs["worker"]["expired"] == 1
    assert db.read_bytes() == original and "PRIVATE" not in json.dumps(obs)
    state = monitor._advance(WEB, {}, obs, NOW)
    assert "积压" in state["last_alert"]
    with sqlite3.connect(db) as conn:
        conn.execute("DELETE FROM runs WHERE status='running' OR created < ?", (NOW*1000-1800000,))
        conn.execute("UPDATE heartbeat SET stamp=?", (NOW*1000-90000,))
    assert observe()["worker"]["status"] == "missing"
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE heartbeat SET stamp=?", (NOW*1000,))
    state = monitor._advance(WEB, state, observe(), NOW+300)
    assert state["worker"]["queued"] == 1 and not state["worker_issue"] and "恢复" in state["last_alert"]


def test_optional_sources_discovered_disabled_and_counted_independently(tmp_path, monkeypatch, capsys):
    paths = [tmp_path / name for name in ('mobile','visual','web')]
    for key,path in zip(("MOBILE_CONFIG","VISUAL_TIMER","WEB_CONFIG"), paths):
        monkeypatch.setattr(monitor,key,path)
    monkeypatch.setattr(sys, "argv", ["monitor.py", "--run"])
    monkeypatch.setenv("STATE_DIRECTORY",str(tmp_path))
    monkeypatch.setattr(view,"STATE_PATH",tmp_path/"state.json")
    probe = Mock(return_value=Mock(returncode=0))
    monkeypatch.setattr(monitor.subprocess, "run", probe)
    real_scan = monitor.scan
    def scan(*args,**kwargs):
        return real_scan(*args, **kwargs, observe_unit=lambda *_: dict(coverage="complete", matches={}),
                         deliver=lambda _: 'disabled')
    monkeypatch.setattr(monitor,"scan",scan)
    def run(now):
        monkeypatch.setattr(monitor.time, "time", lambda: now)
        assert monitor.main() == 0
        return json.loads(capsys.readouterr().out)["sources"]
    assert len(run(NOW)) == 4 and not probe.called
    for path in paths:
        path.touch()
    assert set(run(NOW+300)) == {*monitor.UNITS, MOBILE, WEB, VISUAL}
    assert {call.args[0][-1] for call in probe.call_args_list} == {
        "midscene-visual-regression.timer","midscene-mobile-acceptance.timer",WEB}
    probe.return_value.returncode = 2
    run(NOW+600)
    assert len(view.read_status()['sources']) == 7
    probe.return_value.returncode = 3
    run(NOW+900)
    assert len(view.read_status()['sources']) == 4
    _,total,expected = view.overlapping_windows(NOW+1,NOW+900)
    assert total == expected == 15


def test_public_worker_status_rejects_unknown_fields_and_future_records(monkeypatch):
    monkeypatch.setattr(view.time,"time",lambda:NOW)
    sample = dict(window_end=NOW,coverage='complete',worker_issue='PRIVATE',last_recovered=NOW+300,
                  last_healthy=True,worker=dict(status='PRIVATE',raw='PRIVATE',reviewed=-1,errors=True))
    monkeypatch.setattr(view,'_load',lambda:{VISUAL:sample, WEB:sample})
    data = view.read_status()
    assert len(data['sources']) == 6 and 'PRIVATE' not in json.dumps(data)
    for source in data['sources'][-2:]:
        assert source['last_healthy'] is None and source['last_recovered'] is None
        assert source['worker']['status'] == 'unknown' and source['worker_issue'] is None


def test_recovered_journal_visibility_does_not_confer_worker_recovery():
    failed = monitor._advance(VISUAL, {}, dict(coverage='source_unavailable',matches={}), NOW)
    quiet = monitor._advance(VISUAL, failed, visual(), NOW+300)
    assert not quiet['last_recovered'] and not quiet['last_healthy']
    ok = monitor._advance(VISUAL, quiet, visual(receipt()), NOW+600)
    assert ok['last_recovered'] == NOW+600 and "恢复" in ok['last_alert']
    assert not monitor._advance(VISUAL, {}, visual(receipt('deferred',1)), NOW)['last_healthy']


def test_incomplete_visual_sample_never_marks_healthy():
    state = monitor._advance(VISUAL, {}, visual(receipt("partial", 1)), NOW)
    partial = monitor._advance(VISUAL, state, visual(receipt(),{"MESSAGE":None}), NOW+300)
    assert partial["worker_issue"] == "partial" and not partial["last_healthy"]
    assert not partial["last_recovered"]
    bad = visual({"MESSAGE": '{"status":"ok","scanned":false,"reviewed":0,"errors":0}'})
    assert "worker" not in bad


def test_nps_online_does_not_mask_an_unserved_generic_queue(tmp_path,monkeypatch):
    from task_server import identity
    marker = tmp_path/'nps.conf'
    marker.touch()
    monkeypatch.setattr(monitor,'WEB_CONFIG',tmp_path/'generic')
    monkeypatch.setattr(monitor,'NPS_CONFIG',marker)
    monkeypatch.setattr(identity,'default_db_path',lambda:tmp_path/'identity.sqlite3')
    monkeypatch.setattr(monitor.time,'time',lambda:NOW)
    monkeypatch.setattr(monitor.subprocess,'run',Mock(return_value=Mock(returncode=0)))
    assert monitor._web_enabled()
    path=tmp_path/'web-acceptance.sqlite3'
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE runs (status TEXT, created INTEGER, lease INTEGER)")
        db.execute("CREATE TABLE heartbeat (slot INTEGER, stamp INTEGER)")
        db.execute("CREATE TABLE nps_browser (slot INTEGER, pulse INTEGER)")
        db.execute("INSERT INTO nps_browser VALUES (1,?)",(NOW*1000,))
    assert monitor._web_queue()['status']=='ok'
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO runs VALUES ('queued',?,NULL)",(NOW*1000,))
    assert monitor._web_queue()['status']=='missing'
