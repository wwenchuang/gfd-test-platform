"""A long version design owns the story until the worker has saved its receipt."""
import json
import multiprocessing
from types import SimpleNamespace

import pytest

from task_server.services import requirement_command_jobs as jobs


@pytest.fixture
def queue(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs.designs, "_root", lambda: tmp_path)
    monkeypatch.setattr(jobs, "time", SimpleNamespace(time=lambda: 1000))
    for key, data in [("MIDSCENE_REQUIREMENT_COMMAND_POLICY", {"project": {"71": {"enabled": True}}}),
                      ("MIDSCENE_FEISHU_REQUIREMENT_CONFIG", [])]:
        config = tmp_path / key
        config.write_text(json.dumps(data))
        monkeypatch.setenv(key, str(config))

    def submit(story="71", version="52", owner="user", project="project"):
        command = dict(status="prepare_cases", intent="design_cases", title="Test", project=project,
                       app_id="app", requirement_id=story)
        if version:
            command["selection"] = dict(version_case_design=True, planning_version_id=version)
        return jobs.enqueue(owner, command)["id"]

    return submit


def _competitor(root):
    jobs.designs._root = lambda: root
    jobs.time = SimpleNamespace(time=lambda: 2200)
    jobs.advance = lambda *args: dict(status="completed", worker="competitor")
    jobs.tick()


def test_expired_lease_cannot_be_reclaimed_by_another_process(queue, tmp_path, monkeypatch):
    key = queue()

    def generate(row, rules, policy):
        assert row["worker_lease"] == 1600
        worker = multiprocessing.get_context("spawn").Process(target=_competitor, args=(tmp_path,))
        worker.start()
        try:
            worker.join(10)
            assert worker.exitcode == 0
        finally:
            if worker.is_alive():
                worker.terminate()
                worker.join()
        return dict(status="completed", worker="original")

    monkeypatch.setattr(jobs, "advance", generate)
    jobs.tick()
    assert jobs.read("user", key)["worker"] == "original"


@pytest.mark.parametrize("alternative", [dict(story="72"), dict(project="other"), dict(version=None)])
def test_other_version_and_owner_wait_but_unrelated_work_can_advance(queue, monkeypatch, alternative):
    original = queue()
    calls = []

    def generate(row, rules, policy):
        calls.append(row["id"])
        if row["id"] == original:
            other_version = queue(version="53", owner="colleague")
            independent = queue(**alternative)
            with jobs.designs._db() as db:
                db.execute("UPDATE requirement_commands SET due=1 WHERE id=?", (independent,))
            jobs.tick()
            assert calls == [original, independent]
            assert jobs.read("colleague", other_version)["status"] == "queued"
        return dict(status="completed")

    monkeypatch.setattr(jobs, "advance", generate)
    jobs.tick()
    jobs.tick()
    assert len(set(calls)) == len(calls) == 3


def test_unexpected_worker_error_releases_lock_for_later_recovery(queue, monkeypatch):
    key = queue()

    def interrupt(*args):
        raise ArithmeticError("worker interrupted")

    monkeypatch.setattr(jobs, "advance", interrupt)
    with pytest.raises(ArithmeticError):
        jobs.tick()
    monkeypatch.setattr(jobs, "time", SimpleNamespace(time=lambda: 1601))
    monkeypatch.setattr(jobs, "advance", lambda *args: dict(status="completed"))
    jobs.tick()
    assert jobs.read("user", key)["status"] == "completed"
