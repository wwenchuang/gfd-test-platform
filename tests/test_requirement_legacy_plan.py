"""Only a frozen plan for the exact build can consume a legacy Skill result."""
from contextlib import nullcontext
import hashlib
import sqlite3

import pytest

from task_server.services import feishu_build_plan as builds


@pytest.mark.parametrize("scenario", ["no_table", "empty", "other_owner", "other_app", "other_build", "same"])
def test_only_exact_frozen_build_can_consult_previous_skill(monkeypatch, scenario):
    db = sqlite3.connect(":memory:")
    cfg = dict(user_id="qa", app_id="app")
    event = dict(revision="r", requirement_id="7")
    value = dict(event, source_id="doc", build_id="b", platform="ios")
    seen = []
    monkeypatch.setattr(builds, "_check_build", lambda *args: None)
    monkeypatch.setattr(builds.requirement_design, "_db", lambda: nullcontext(db))
    monkeypatch.setattr(builds.development, "last_design",
                        lambda *_args, **kw: seen.append(kw.get("allow_legacy")))
    if scenario != "no_table":
        db.execute("CREATE TABLE feishu_qa_plans (owner TEXT,app TEXT,revision TEXT,plan TEXT)")
        if scenario != "empty":
            build = dict(value, build_id="x") if scenario == "other_build" else value
            digest = hashlib.sha256(builds.intake._json(build).encode()).hexdigest()
            db.execute("INSERT INTO feishu_qa_plans VALUES(?,?,?,?)",
                       ("user" if scenario == "other_owner" else "qa",
                        "dev" if scenario == "other_app" else "app", digest, "{}"))
    result = builds.submit_build(cfg, event, "", value, current_source="doc")
    db.close()
    assert result["status"] == "awaiting_design"
    assert seen == [scenario == "same"]
