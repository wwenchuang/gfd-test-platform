"""Fence the legacy QA timers only for actual workbench-owned build selections."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
import sqlite3

from . import requirement_design as designs

_approved = ContextVar("verified_joint_command", default=None)
_FIELDS = ("platform", "build_id", "environment", "package", "version_name", "version_code")
_ERRORS = (OSError, sqlite3.Error, ValueError, LookupError, AttributeError, TypeError)


@contextmanager
def approved(job_id):
    """Used only around the worker's already verified remaining-phase call."""
    token = _approved.set(job_id)
    try:
        yield
    finally:
        _approved.reset(token)


def _build(build, fields=_FIELDS):
    values = {k: build[k] for k in fields}
    for key in ("build_id", "version_code"):
        if type(values[key]) is int:
            values[key] = str(values[key])
    if (values["platform"] not in ("ios", "android") or values["environment"] != "qa"
            or not all(isinstance(v, str) and v.strip() for v in values.values())):
        raise ValueError("invalid_build")
    return values


def _eligible(row, outer):
    return (outer.get("joint_required") is True and
            (row["intent"] in ("run_tests", "regress_build")
             or row["intent"] == "design_cases" and outer.get("full_lifecycle") is True))


def reserve(row, cfg, version_id, builds):
    """Pin before the first mobile submission, even if the worker later loses its lease."""
    try:
        selected = sorted((_build(b, (*_FIELDS, "source_id")) for b in builds), key=lambda b: b["platform"])
        if (not isinstance(version_id, str) or not version_id or not selected
                or len({b["platform"] for b in selected}) != len(selected)
                or row["owner"] != cfg["user_id"] or type(row["worker_lease"]) is not int
                or row["worker_lease"] <= 0):
            raise ValueError()
        marker = {"version_id": version_id, "builds": selected}
        with designs._db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT * FROM requirement_commands WHERE id=? AND owner=? AND story=? AND due=?",
                                 (row["id"], row["owner"], row["story"], row["worker_lease"])).fetchone()
            if not current or json.loads(current["config_key"]) != [cfg["project_key"], cfg["app_id"]]:
                raise ValueError()
            original = json.loads(current["result"])
            if (not _eligible(current, original)
                    or (original.get("selection") or {}).get("planning_version_id", version_id) != version_id
                    or original.get("_joint_reservation", marker) != marker):
                raise ValueError()
            saved = original.get("lifecycle_execution") or original
            if saved.get("builds"):
                frozen = sorted((_build(b, (*_FIELDS, "source_id")) for b in saved["builds"]), key=lambda b: b["platform"])
                if frozen != selected or saved.get("planning_version_ids") != [version_id]:
                    raise ValueError()
                return
            if "_joint_reservation" not in original:
                original["_joint_reservation"] = marker
                db.execute("UPDATE requirement_commands SET result=? WHERE id=?",
                           (json.dumps(original, ensure_ascii=False), row["id"]))
    except _ERRORS:
        raise ValueError("joint_reservation_unverified") from None


def recover(marker, version, cfg, event, source_id):
    """A lease can expire after reserve and before the worker saves the smoke receipt."""
    from .feishu_build_plan import specified_build

    try:
        if marker["version_id"] != version or not isinstance(marker["builds"], list):
            return None
        selected, numbers = [], {}
        for frozen in marker["builds"]:
            platform = frozen["platform"]
            if platform in numbers or frozen["source_id"] != source_id:
                return None
            state, build, number = specified_build(cfg, event, source_id,
                                                    dict(platform=platform, id=frozen["build_id"]))
            if (state != "ready" or type(number) is not int or number <= 0
                    or _build(build, (*_FIELDS, "source_id")) != frozen):
                return None
            selected.append(build)
            numbers[platform] = dict(build_id=build["build_id"], sequence=number)
        return (selected, numbers) if selected else None
    except _ERRORS:
        return None


def _held(row, outer, owner, build, version, issue):
    if not _eligible(row, outer):
        return False
    run = outer.get("lifecycle_execution") or outer
    marker = outer.get("_joint_reservation") or {}
    frozen = run.get("builds") or marker.get("builds")
    if not frozen:
        return False
    if not any(_build(item) == build for item in frozen):
        return False
    versions = run.get("planning_version_ids") or [marker.get("version_id")]
    if version and len(versions) == 1 and versions[0] and versions[0] != version:
        return False
    if issue and row["intent"] == "regress_build":
        selected = (outer.get("selection") or {}).get("issue")
        if selected and str(selected) != str(issue):
            return False
    if _approved.get() == row["id"] and row["owner"] == owner:
        return False
    joint = run.get("joint_api") or {}
    # A pending job alone does not reserve any other build, even for the same story.
    released = (joint.get("status") == "api_passed" and joint.get("api_evidence_verified") is True
                or joint.get("status") == "api_not_applicable" and joint.get("reason")
                and not joint.get("api_execution_id"))
    return not (released and (run.get("remaining") or run.get("status") in ("completed", "defect_closed")))


def held(cfg, story, build, *, version=None, issue=None):
    """Do not filter by owner. A shared Feishu node cannot be confirmed by another user."""
    try:
        with designs._db() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='requirement_commands'").fetchone():
                return False
            rows = db.execute("""SELECT id,owner,config_key,intent,result FROM requirement_commands
                                 WHERE story=? AND intent IN ('run_tests','design_cases','regress_build')""", (str(story),))
            for row in rows:
                if json.loads(row["config_key"]) != [cfg["project_key"], cfg["app_id"]]:
                    continue
                if _held(row, json.loads(row["result"]), cfg["user_id"], _build(build),
                         version or cfg.get("_joint_planning_version_id"), issue):
                    return True
        return False
    except _ERRORS:
        return True


def release_held(cfg, story, scope, *, issue=None):
    proof = scope.get("proof") or {}
    versions = proof.get("planning_version_ids") or []
    if proof.get("project_key", cfg["project_key"]) != cfg["project_key"]:
        return True
    build = dict(platform=scope.get("platform"), build_id=scope.get("message_id"), environment="qa",
                 package=scope.get("package"), version_name=scope.get("version"), version_code=scope.get("code"))
    return held(cfg, story, build, version=versions[0] if len(versions) == 1 else None, issue=issue)
