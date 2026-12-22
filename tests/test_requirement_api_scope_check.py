"""Exercise only the CLI and temporary files, with no platform environment or connections."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/check-requirement-api-scope.py"
PROJECT = "private-project-not-for-display"
STORY = "7199999999999"
SECRET = "credential-not-for-display"
ZERO = {"未绑定": 0, "仅调试": 0, "异常": 0, "已声明不适用": 0, "范围已声明待实测": 0}
RULE = {
    "planning_version_id": "206",
    "project_id": "api-internal",
    "source_revision_id": "source-revision",
    "environment_revision_id": "qa-revision",
    "base_url": "https://private.example.test",
    "baseline_ids": ["baseline-internal"],
    "material_source_id": "a"*64,
    "scenarios": [dict(id="balance",source_ref="P1",kind="normal",title="积分余额",
                       precondition="已有积分",steps=["读取余额"],expected="可用积分为19",
                       baseline_id="baseline-internal",assertion_path="$.data.balance")],
}
SKIP = {"applicable": False, "planning_version_id": "206", "reason": SECRET}


def invoke(tmp_path, *args, policy=None, env_file=None):
    env = {"MIDSCENE_ENV_FILE": str(env_file or tmp_path / "no-platform-config")}
    if policy is not None:
        env["MIDSCENE_REQUIREMENT_COMMAND_POLICY"] = str(policy)
    result = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), *args], cwd=tmp_path,
                            env=env, text=True, capture_output=True, timeout=10)
    assert result.stderr == ""
    counts = json.loads(result.stdout)
    assert set(counts) == set(ZERO)
    assert all(type(v) is int and v >= 0 for v in counts.values())
    for private in (str(tmp_path), SECRET, STORY, PROJECT, "api-internal", "baseline-internal",
                    "private.example.test", "source-revision", "qa-revision"):
        assert private not in result.stdout
    return result.returncode, counts


def save(tmp_path, body):
    path = tmp_path / (SECRET + ".json")
    path.write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")
    return path


def test_mixed_policy_counts_only_and_exact_selection(tmp_path):
    data = {PROJECT: {"_version_case_sync": {"206": {}},
                      STORY: {"joint_api": RULE, "aliases": [SECRET]},
                      "2": {"api_test": {"token": SECRET}},
                      "3": {"joint_api": SKIP, "planning_version_id": "206"}},
            "other": {STORY: {}}}
    policy = save(tmp_path, data)
    assert invoke(tmp_path, policy=policy) == (1, dict(ZERO, 未绑定=1, 仅调试=1, 已声明不适用=1, 范围已声明待实测=1))
    assert invoke(tmp_path, "--policy", str(policy), "--project", PROJECT, "--story", STORY,
                  policy=tmp_path / "missing") == (0, dict(ZERO, 范围已声明待实测=1))
    assert invoke(tmp_path, "--story", "3", "--project", PROJECT, policy=policy) == (0, dict(ZERO, 已声明不适用=1))
    assert json.loads(policy.read_text()) == data


@pytest.mark.parametrize("entry", [
    {"planning_version_id": "207", "joint_api": RULE},
    {"joint_api": dict(RULE, baseline_ids=["a", "a"])},
    {"joint_api": dict(RULE, base_url="https://user:secret@private.example.test")},
    {"joint_api": dict(RULE, planning_version_id=206)},
    {"joint_api": dict(RULE, planning_version_id="v206")},
    {"joint_api": dict(SKIP, reason=" ")},
    {"joint_api": dict(SKIP, baseline_ids=["a"])},
    {"joint_api": None, "api_test": {"token": SECRET}},
    {"joint_api": {}}, {"api_test": SECRET}, [],
])
def test_invalid_or_conflicting_entry_stays_visible_in_aggregate(tmp_path, entry):
    policy = save(tmp_path, {PROJECT: {STORY: entry, "5": {"joint_api": SKIP}}})
    assert invoke(tmp_path, policy=policy) == (2, dict(ZERO, 异常=1, 已声明不适用=1))


@pytest.mark.parametrize("body", [
    "{", [], {PROJECT: []}, {PROJECT: {"invalid": {}}}, '{"p":{"2":{"value":NaN}}}',
    '{"p":{},"p":{"2":{}}}', '{"p":{"2":{},"2":{}}}',
    '{"p":{"2":{"joint_api":{"applicable":true,"applicable":false}}}}',
])
def test_bad_json_duplicate_mapping_or_bad_scope(tmp_path, body):
    assert invoke(tmp_path, policy=save(tmp_path, body)) == (2, dict(ZERO, 异常=1))


@pytest.mark.parametrize("args", [
    ("--project", PROJECT), ("--story", STORY), ("--project", PROJECT, "--story", "7 1"),
    ("--project", PROJECT, "--story", "5"), ("--project", "other", "--story", STORY),
    ("--project", "other", "--project", PROJECT, "--story", STORY),
    ("--wrong-option", SECRET), ("--policy", ""), ("--project", "", "--story", STORY),
])
def test_bad_argument_or_empty_selection_does_not_fall_back(tmp_path, args):
    policy = save(tmp_path, {PROJECT: {STORY: {"joint_api": RULE}}})
    assert invoke(tmp_path, *args, policy=policy)[0] == 2


def test_missing_or_empty_policy_and_no_environment_file_fallback(tmp_path):
    policy = save(tmp_path, {PROJECT: {STORY: {"joint_api": RULE}}})
    env = tmp_path / "private.env"
    env.write_text(f"MIDSCENE_REQUIREMENT_COMMAND_POLICY={policy}\n")
    os.chmod(env, 0o600)
    assert invoke(tmp_path, env_file=env)[0] == 2
    assert invoke(tmp_path, policy=tmp_path / SECRET)[0] == 2
    assert invoke(tmp_path, policy=save(tmp_path, {PROJECT: {"_version_case_sync": {}}})) == (2, ZERO)


def test_policy_checker_never_opens_the_service_environment_or_a_connection(tmp_path):
    policy = save(tmp_path, {PROJECT: {STORY: {"joint_api": RULE}}})
    # Exit immediately on an unexpected action, even if an import catches exceptions.
    probe = """
import os, sys, runpy
service_env = os.environ["MIDSCENE_ENV_FILE"]
def audit(event, args):
    if event in ("socket.connect", "socket.getaddrinfo", "subprocess.Popen", "sqlite3.connect"):
        os._exit(95)
    if event == "open" and args[0] == service_env:
        os._exit(96)
sys.addaudithook(audit)
sys.argv = sys.argv[1:]
runpy.run_path(sys.argv[0], run_name="__main__")
"""
    config = tmp_path / "service.env"
    config.write_text("")
    config.chmod(0o600)
    result = subprocess.run([sys.executable, "-I", "-B", "-c", probe, str(SCRIPT), "--policy", str(policy)],
                            cwd=tmp_path, text=True, capture_output=True, timeout=10,
                            env={"MIDSCENE_ENV_FILE": str(config)})
    assert result.returncode == 0 and not result.stderr
    assert json.loads(result.stdout) == dict(ZERO, 范围已声明待实测=1)


def test_legacy_declaration_needs_explicit_scenario_binding(tmp_path):
    old={key:val for key,val in RULE.items() if key not in {'material_source_id','scenarios'}}
    policy=save(tmp_path,{PROJECT:{STORY:{'joint_api':old}}})
    assert invoke(tmp_path, policy=policy)==(1,dict(ZERO,未绑定=1))
