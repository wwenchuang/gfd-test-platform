"""Durable workbench commands reconciled by the mobile acceptance timer."""
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4

from . import requirement_joint, requirement_environment as environment
from . import requirement_design_progress as progress
from . import feishu_project_client as project, requirement_design as designs
from .feishu_requirement_sync import KEY, _config, _item, _scoped_id, _value
from .operation_attribution import actor_context, actor_from_trusted_username
from .ui_execution_contract import AccessDenied, require_ui_actor
from .requirement_agent_command import qa_verification_active
from . import requirement_qa_report as qa_report, workbench_design_materials as design_materials

CASE_REVIEW = "测试用例评审"
COMMAND_ACTIONS = {"prepare_api_tests", "prepare_cases", "prepare_and_run", "prepare_specified_build", qa_report.ACTION}
TERMINAL_DUE = 2**63 - 1
API_TERMINAL = {"api_passed", "api_failed", "api_generation_failed", "api_coverage_blocked",
                "api_material_changed", "api_scope_unconfigured"}


def _schema(db):
    progress.schema(db)
    db.execute("""CREATE TABLE IF NOT EXISTS requirement_commands (
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, config_key TEXT NOT NULL,
        story TEXT NOT NULL, intent TEXT NOT NULL, result TEXT NOT NULL,
        due INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS requirement_qa_report_details (
        owner TEXT NOT NULL, config_key TEXT NOT NULL, story TEXT NOT NULL,
        version TEXT NOT NULL, details TEXT NOT NULL,
        PRIMARY KEY (owner, config_key, story, version))""")


def _receipt(row):
    return {"id": row["id"], **json.loads(row["result"])}


def enqueue(owner, result, *, resume_synced_design=False, resume_unsynced_description=False,
            resume_completed_design=False, full_lifecycle=False, design_pin=None, daily_node=None,
            daily_review=None, daily_prd=None):
    if result["status"] not in COMMAND_ACTIONS:
        return result
    execution = full_lifecycle or result['intent'] in environment.EXECUTION_INTENTS
    if execution and (problem := environment.qa_blocker(result)):
        return problem
    key = (owner, result["project"], result["app_id"], str(result["requirement_id"]), result["intent"])
    selection = result.get("selection")
    identifier = hashlib.sha256(json.dumps((*key, selection) if selection else key, sort_keys=True).encode()).hexdigest()
    initial = {"status": "queued", "title": result["title"], "updated_at": int(time.time())}
    if execution:
        # QA-only commands retain the original deduplication key, including on upgrades.
        initial['test_environment'] = 'qa'
    if result.get('test_plan'):
        initial['test_plan'] = result['test_plan']
    if result["intent"] == "design_cases":
        from .requirement_coverage import DESIGN_SYNC_POLICY
        initial["design_sync_policy"] = DESIGN_SYNC_POLICY
    if full_lifecycle or result["intent"] in {"run_tests", "regress_build"}:
        initial["joint_required"] = True
    if selection:
        initial["selection"] = selection
    if selection and selection.get("auto_smoke_node"):
        initial.pop("joint_required", None)
        if selection.get("completed_smoke"):
            initial["smoke_confirmation"] = result["smoke_confirmation"]
    if design_pin:
        initial.update(design_only_recovery=True, design_pin=design_pin)
    if full_lifecycle:
        if not selection or not selection.get("version_case_design") or result["intent"] != "design_cases":
            raise ValueError("请选择版本中的需求提交全流程")
        initial.update(full_lifecycle=True, review_requested=True)
    with designs._db() as db:
        _schema(db)
        db.execute("BEGIN IMMEDIATE")
        if daily_node is not None:
            from .daily_case_design import previous
            if (not daily_node or result["intent"] != "design_cases" or full_lifecycle or design_pin
                    or not (selection or {}).get("version_case_design")):
                raise ValueError("invalid_daily_design")
            # Serialize the last check with manual requests, including differently keyed commands.
            existing = previous(db, *key[:4])
            if existing:
                return {"status": existing}
            initial.update(daily_design_node=daily_node, daily_audited_delivery=True,
                           manual_design_approval=True, review_requested=bool(daily_review))
            if daily_prd:
                initial['daily_prd'] = daily_prd
            if daily_review:
                initial['review_node_id'] = daily_review
        if design_pin:
            siblings = db.execute("SELECT id,result FROM requirement_commands WHERE owner=? AND config_key=? AND story=? AND intent=?",
                                  (owner,json.dumps(key[1:3]),key[3],key[4]))
            for sibling in siblings:
                if sibling['id'] != identifier or json.loads(sibling['result']).get('design_pin') != design_pin:
                    raise ValueError("此需求已有设计任务，请先回到原任务核对关联版本")
        inserted = db.execute("INSERT OR IGNORE INTO requirement_commands VALUES(?,?,?,?,?,?,?)", (
            identifier, owner, json.dumps(key[1:3]), key[3], key[4],
            json.dumps(initial), 0))
        if inserted.rowcount and result["intent"] == "design_cases":
            progress.record(db, identifier, "queued", initial["updated_at"])
        row = db.execute("SELECT * FROM requirement_commands WHERE id=?", (identifier,)).fetchone()
        if execution and (problem := environment.qa_blocker(_receipt(row))):
            return problem
        if initial.get('test_plan') and _receipt(row).get('test_plan') != initial['test_plan']:
            raise ValueError('test_note_conflict')
        if _receipt(row)['status'] == 'command_paused':
            return dict(_receipt(row), pause_control=_pause_control(row))
        if result["intent"] == "design_cases" and any(json.loads(row["result"]).get(k) for k in (
                "design_only_recovery", "design_gap_approval", "design_gap_revision")):
            if full_lifecycle or resume_completed_design:
                raise ValueError("已按仅恢复设计处理，不能在原任务追加评审或自动测试")
            return _receipt(row)
        if result["intent"] == "design_cases" and json.loads(row["result"]).get("delivery_checkpoint"):
            return _receipt(row)
        if full_lifecycle:
            previous = json.loads(row["result"])
            if not previous.get("full_lifecycle"):
                previous.update(full_lifecycle=True, review_requested=True, joint_required=True, test_environment='qa')
                due = 0 if row["due"] == TERMINAL_DUE else row["due"]
                db.execute("UPDATE requirement_commands SET result=?,due=? WHERE id=?", (
                    json.dumps(previous, ensure_ascii=False), due, identifier))
                return {"id": identifier, **previous}
            return _receipt(row)
        if resume_synced_design and result["intent"] == "design_cases" and row["due"] == TERMINAL_DUE:
            previous = json.loads(row["result"])
            needs_review = (resume_completed_design and previous["status"] == "completed"
                            and previous.get("design_node") == "completed"
                            and previous.get("review_node") != "completed")
            if (previous["status"] == "figma_design_synced" or needs_review) and (
                    previous.get("agiletc_url") and previous.get("design")):
                resumed = {**previous, "status": "design_node_pending", "design_node_requested": True,
                           "updated_at": initial["updated_at"]}
                db.execute("UPDATE requirement_commands SET due=0,result=? WHERE id=? AND due=?", (
                    json.dumps(resumed, ensure_ascii=False), identifier, TERMINAL_DUE))
                return {"id": identifier, **resumed}
        if (resume_unsynced_description and result["intent"] == "design_cases"
                and row["due"] == TERMINAL_DUE):
            previous = _receipt(row)
            if previous["status"] == "description_changed" and not previous.get("agiletc_url"):
                db.execute("UPDATE requirement_commands SET due=0,result=? WHERE id=? AND due=?", (
                    json.dumps(initial, ensure_ascii=False), identifier, TERMINAL_DUE))
                return {"id": identifier, **initial}
        if (selection and selection.get("auto_smoke_node") and row["due"] == TERMINAL_DUE
                and _receipt(row)["status"] in {"auto_smoke_blocked", "auto_smoke_unverified", "stage_changed"}):
            db.execute("UPDATE requirement_commands SET result=?,due=0 WHERE id=?", (json.dumps(initial), identifier))
            return {"id":identifier, **initial}
        if result["intent"] == "run_api_tests" and row["due"] == TERMINAL_DUE:
            db.execute("UPDATE requirement_commands SET due=0,result=? WHERE id=? AND due=?", (
                json.dumps(initial, ensure_ascii=False), identifier, TERMINAL_DUE))
            return {"id": identifier, **initial}
        if result["intent"] == "qa_report" and row["due"] == TERMINAL_DUE:
            previous = _receipt(row)
            if previous["status"] != "qa_completed" and not previous.get("feishu_report_submitted"):
                result = {**previous, "status": "queued"}
                db.execute("UPDATE requirement_commands SET due=0,result=? WHERE id=? AND due=?", (
                    json.dumps({k: v for k, v in result.items() if k != "id"}, ensure_ascii=False),
                    identifier, TERMINAL_DUE))
                return result
        return _receipt(row)


def _version_design_lock_path(row):
    project_key, _ = json.loads(row["config_key"])
    key = hashlib.sha256(json.dumps([project_key, row["story"]]).encode()).hexdigest()
    return designs._root() / f".requirement-version-design-{key}.lock"


def _exclusively_locked(path):
    """Observe an existing writer without creating or taking over its lock."""
    import fcntl
    import stat

    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if stat.S_ISREG(os.fstat(fd).st_mode):
            try:
                fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
        return False
    finally:
        os.close(fd)


def _incomplete_draft(old, receipt):
    """A completed model call is not necessarily a complete, reviewed design."""
    from . import requirement_coverage as coverage

    note = "prd_audit_incomplete"
    if (old["status"] != "completed" or old["error"] is not None or not old["result"]
            or receipt.get("reason") != note or receipt["design"].get("reason") != note):
        return False
    draft = json.loads(old["result"])
    evidence = draft["evidence"]
    audit = evidence["embedded_prd_audit"]
    return (draft["checks"]["partial"] is True and audit["completed"] is False
            and audit["skill_revision"] == coverage.AUDIT_REVISION
            and evidence["audit_sha256"] == coverage.audit_fingerprint(draft)
            and not coverage.audit_complete(draft))


def _live_design_retry(db, row, receipt, cache):
    """Only a display hint. Never change the stored result used by the worker."""
    from . import feishu_development_design as generation

    selection = receipt.get("selection") or {}
    previous = receipt.get("design") or {}
    version = selection.get("planning_version_id")
    updated = receipt.get("updated_at")
    claimed = row["due"] - 600
    if (row["intent"] != "design_cases" or receipt.get("status") != "design_failed"
            or previous.get("status") != "design_failed" or selection.get("version_case_design") is not True
            or not version or receipt.get("planning_version_ids") != [version]
            or type(updated) is not int or not updated < claimed <= time.time()
            or any(receipt.get(k) for k in ("agiletc_url", "design_node", "review_node", "material_refresh",
                                            "prd_only_completed", "design_node_requested", "qa_report"))):
        return False
    owner, story = row["owner"], row["story"]
    sid = previous["source_id"]
    # One scoped snapshot per display request, never cached across users or polls.
    if "running" not in cache:
        cache["running"] = []
        if _exclusively_locked(designs._root() / ".requirement-design.lock"):
            cache["running"] = db.execute("""SELECT owner,source,request,created,finished,error,result IS NOT NULL AS saved
                                              FROM designs WHERE status='running' LIMIT 2""").fetchall()
    active = cache["running"]
    if (len(active) != 1 or active[0]["owner"] != owner or active[0]["source"] != sid
            or active[0]["finished"] is not None or active[0]["error"] is not None or active[0]["saved"]
            or not claimed <= active[0]["created"] <= time.time()):
        return False
    project_key, app = json.loads(row["config_key"])
    key = (owner, project_key, app, story, "design_cases", selection)
    if hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest() != row["id"]:
        return False
    if receipt.get("design_only_recovery") or "design_pin" in receipt:
        pin = receipt.get("design_pin")
        if not (receipt.get("design_only_recovery") is True and isinstance(pin, list) and len(pin) == 4
                and pin[:2] == [story, version] and pin[2] and isinstance(pin[3], list) and version in pin[3]):
            return False
    # The worker lock is per story, not per version. Ambiguity must keep the last receipt.
    others = db.execute("""SELECT config_key FROM requirement_commands WHERE story=? AND intent='design_cases'
                           AND id<>? AND due<>?""", (story, row["id"], TERMINAL_DUE))
    if any(json.loads(other["config_key"])[0] == project_key for other in others):
        return False
    source = db.execute("SELECT meta FROM sources WHERE owner=? AND id=?", (owner, sid)).fetchone()
    if not source:
        return False
    meta = json.loads(source["meta"])
    revision = receipt.get("material_revision")
    if (not revision or meta.get("version") != revision or meta.get("app") != app or designs._source_id(meta) != sid
            or meta.get("requirement_ref") != dict(source="feishu-project:" + project_key, requirement_id=story,
                                                   app_id=app, revision=revision)):
        return False
    old = db.execute("""SELECT request, status, finished, error, result FROM designs
                        WHERE owner=? AND source=? AND id=?""", (owner, sid, previous["design_id"])).fetchone()
    if not old or not old["finished"] or old["finished"] > updated + 1:
        return False
    if old["status"] != "failed" and not _incomplete_draft(old, receipt):
        return False
    recovery = generation._embedded_recovery_requests(sid)
    embedded = [generation.design_request(sid, i, embedded_review=True) for i in range(3)]
    ordinary = [generation.design_request(sid, i) for i in range(3)]
    pair = old["request"], active[0]["request"]
    families = [embedded]
    if old["status"] == "failed":
        families.append(ordinary)
    pinned = receipt.get("design_only_recovery") is True
    if pinned:
        families.append(recovery)
    elapsed = active[0]["created"] - old["finished"]
    if not (any(pair == (keys[i], keys[i + 1]) and elapsed >= delay
                for keys in families for i, delay in enumerate((300, 1800)))
            or (pinned and pair[0] in embedded and pair[1] == recovery[0])):
        return False
    # The SQL lease can expire while the original worker still owns both file locks.
    return (_exclusively_locked(_version_design_lock_path(row))
            and _exclusively_locked(designs._root() / ".requirement-design.lock"))


def design_delivery_view(receipt):
    """Project progress for readers without changing the stored worker receipt."""
    # A successful execution still has a separate report and QA writeback step.
    stage = receipt.get('status')
    if receipt.get('lifecycle_status') == 'completed' and stage in (
            'lifecycle_pending', 'lifecycle_blocked', 'command_blocked', 'qa_completed'):
        return dict(receipt, lifecycle_status='qa_report_pending' if stage == 'lifecycle_pending' else stage)
    selection = receipt.get('selection') or {}
    if (selection.get('version_case_design') is True and receipt.get('status') == 'completed'
            and receipt.get('design_node') == 'completed'):
        from .requirement_version_report import CASE_LINK
        ref = receipt.get('design') or {}
        approval = receipt.get('design_gap_approval') or {}
        accepted = (ref.get('status') == 'design_failed' and ref.get('reason') == 'prd_audit_incomplete'
                    and receipt.get('manual_audit') and receipt['manual_audit'] == approval.get('manual_audit')
                    and approval.get('design') == ref.get('design_id') and approval.get('revision')
                    and receipt.get('manual_design_delivery') == approval['revision'])
        if not ((ref.get('status') == 'design_completed' or accepted) and ref.get('design_id') and ref.get('source_id')
                and type(receipt.get('case_count')) is int and receipt['case_count'] > 0
                and isinstance(receipt.get('agiletc_url'), str) and CASE_LINK.fullmatch(receipt['agiletc_url'])):
            return dict(receipt, delivery_unverified=True)
    return receipt


def display_design_retry(db, row, receipt, cache):
    """Project only the live UI status, never expose stale draft or API evidence."""
    if receipt.get("status") == "design_failed":
        try:
            if _live_design_retry(db, row, receipt, cache):
                view = dict(receipt, status="design_running")
                view.pop("reason", None)
                view.pop("design", None)
                return view
        except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, AttributeError, ImportError):
            pass  # A readback problem must never hide the last durable failure.
    return receipt


def _historical_design_coverage(db, row, result):
    """Show provenance of the exact delivered draft, without rescheduling the command."""
    if (row["intent"] != "design_cases" or result.get("status") != "completed"
            or result.get("design_node") != "completed" or result.get("delivery_unverified")
            or result.get("design_sync_policy") or not result.get("agiletc_url")):
        return
    from . import requirement_coverage, requirement_design_review
    try:
        ref = result["design"]
        owner, source = designs._source(db, row["owner"], ref["source_id"])
        if owner != row["owner"] or str(source["requirement_ref"]["requirement_id"]) != row["story"]:
            return
        match = db.execute("SELECT result FROM designs WHERE owner=? AND source=? AND id=? AND status='completed'",
                           (owner, ref["source_id"], ref["design_id"])).fetchone()
        if not match:
            return
        draft = requirement_design_review.apply_decisions(json.loads(match[0]), ref["design_id"], result)
        if len(draft["cases"]) != result.get("case_count"):
            return
        stats = requirement_coverage.design_sync_coverage(draft, result, requirement_coverage.review_gaps(draft))
        if stats:
            result["design_sync_coverage"] = stats
    except (designs.Missing, ValueError, TypeError, KeyError, AttributeError):
        return  # A legacy or partial archive cannot supply a verified percentage.


def recent_design_tasks(owner):
    with designs._db() as db:
        _schema(db)
        db.execute("BEGIN")
        rows = db.execute("""SELECT c.*, max(coalesce(json_extract(c.result, '$.updated_at'),0),
                             coalesce(p.updated,0)) AS last_update FROM requirement_commands c
                             LEFT JOIN design_progress p ON p.job=c.id AND p.lease=c.due
                             WHERE c.owner=? AND c.intent='design_cases'
                             ORDER BY last_update DESC, c.rowid DESC LIMIT 20""", (owner,))
        items, cache = [], {}
        for row in rows:
            receipt = design_delivery_view(display_design_retry(db, row, _receipt(row), cache))
            status = ('delivery_unverified' if receipt.get('delivery_unverified')
                      else receipt.get('lifecycle_status') or receipt['status'])
            item = dict(id=row['id'], title=receipt.get('title') or row['story'],
                        status=status, updated_at=row['last_update'])
            if status == 'draft_writeback_conflict':
                item['reason'] = receipt.get('reason')
            progress.snapshot(db, row, item, history=False)
            items.append(item)
        return items


def _pause_control(row):
    value = json.loads(row['result'])
    status = value.get('status')
    stage = value.get('paused_from') if status == 'command_paused' else status
    # A settled design may be waiting for review. Never suspend a delivery in flight.
    review_wait = stage in {'case_review_blocked', 'case_review_waiting', 'case_review_owner_unverified',
                            'case_review_node_unverified'} and row['intent'] == 'design_cases'
    if row['intent'] not in ('design_cases', 'run_tests') or value.get('delivery_checkpoint'):
        return None
    if not review_wait and any(value.get(key) for key in (
            'design_node_requested', 'agiletc_url', 'design_gap_approval',
            'prd_sync_approved_revision', 'full_lifecycle', 'joint_required', 'smoke', 'remaining',
            'material_refresh', 'lifecycle_execution')):
        return None
    if row['intent'] == 'run_tests' and not (value.get('selection') or {}).get('auto_smoke_node'):
        return None
    if status == 'command_paused' and row['due'] == TERMINAL_DUE:
        action = 'resume'
    elif ((review_wait or status in {'queued','awaiting_materials','awaiting_figma','awaiting_design_confirmation',
                     'design_waiting_node','command_blocked','design_failed','case_sync_target_missing',
                     'prd_design_coverage_pending','prd_only_design_ready','design_busy'})
          and row['due'] != TERMINAL_DUE
          and (row['due'] == 0 or row['due'] <= value.get('updated_at', 0) + 300)):
        action = 'pause'
    else:
        return None
    revision = hashlib.sha256(json.dumps([row['id'],row['result'],row['due']]).encode()).hexdigest()
    return dict(action=action, revision=revision)


def waiting_commands(owner):
    """Read the local queue even when the Feishu search service is unavailable."""
    with designs._db() as db:
        _schema(db)
        tasks = []
        for row in db.execute("""SELECT * FROM requirement_commands WHERE owner=?
                AND intent IN ('design_cases','run_tests')
                AND (due<>? OR json_extract(result,'$.status')='command_paused')
                ORDER BY rowid DESC""", (owner, TERMINAL_DUE)):
            control = _pause_control(row)
            if control:
                receipt = _receipt(row)
                tasks.append(dict(id=row['id'], title=receipt.get('title', ''), story=row['story'],
                                  intent=row['intent'], status=receipt['status']))
        return dict(tasks=tasks)


def set_paused(owner, identifier, pause, revision):
    if type(pause) is not bool or not isinstance(identifier, str) or not isinstance(revision, str):
        raise ValueError('任务参数有误')
    with designs._db() as db:
        _schema(db)
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT * FROM requirement_commands WHERE id=? AND owner=?', (identifier,owner)).fetchone()
        if not row:
            raise designs.Missing()
        if _pause_control(row) != dict(action='pause' if pause else 'resume', revision=revision):
            raise ValueError('任务已更新或正在执行，请刷新后核对')
        value = json.loads(row['result'])
        if pause:
            value.update(paused_from=value['status'], status='command_paused')
        else:
            value['status'] = value.pop('paused_from')
        value['updated_at'] = int(time.time())
        value['control_id'] = uuid4().hex
        db.execute('UPDATE requirement_commands SET result=?,due=? WHERE id=? AND owner=?',
                   (json.dumps(value,ensure_ascii=False), TERMINAL_DUE if pause else 0, identifier,owner))


def read(owner, identifier, *, include_story=False):
    with designs._db() as db:
        _schema(db)
        row = db.execute("SELECT * FROM requirement_commands WHERE id=? AND owner=?",
                         (identifier, owner)).fetchone()
        if row is None:
            raise designs.Missing()
        result = design_delivery_view(display_design_retry(db, row, _receipt(row), {}))
        _historical_design_coverage(db, row, result)
        if include_story and (control := _pause_control(row)):
            result['pause_control'] = control
        result.pop("design_experience", None)
        if row['intent'] == 'design_cases' and (result.get('design') or {}).get('source_id'):
            from . import delivery_knowledge
            try:
                experience = delivery_knowledge.design_experience(db, row, result)
                if experience:
                    result['design_experience'] = experience
            except (AccessDenied, designs.Missing, sqlite3.Error, OSError, ValueError, KeyError, TypeError, AttributeError):
                pass  # Advisory context must never hide the command receipt.
        if include_story and row['intent'] == 'design_cases':
            result['design_story_id'] = row['story']
        if result.get('status') == 'command_paused':
            return result
        progress.snapshot(db, row, result)
        resume = _submitted_design_retry(row, json.loads(row['result']))
        if resume:
            result['resume_design_delivery'] = resume
        if _can_check_saved_gaps(result, row['due']):
            result['can_check_saved_gaps'] = True
        report = result.get("qa_report")
        if (row["due"] == TERMINAL_DUE and report and result["status"] != "qa_completed"
                and not result.get("feishu_report_submitted")):
            scope = (owner, row["config_key"], row["story"], report["planning_version_id"])
            details, revision = _report_details(db, scope)
            result.update(qa_report=qa_report.with_details(report, details), details_revision=revision)
        return result


def can_resume_design_only(receipt, due):
    """Only a stopped, unsynced version command may be explicitly rearmed."""
    selection = receipt.get("selection") if isinstance(receipt, dict) else None
    if not isinstance(selection, dict):
        return False
    status = receipt.get("status")
    updated = receipt.get("updated_at")
    scheduled = (status == "design_failed" and type(updated) is int and updated > 0 and due == updated + 60)
    return ((due == TERMINAL_DUE or scheduled)
            and selection.get("version_case_design") is True
            and (status in {"version_design_scope_changed", "design_failed"}
                 or (status == "design_inputs_changed" and receipt.get("design_only_recovery") is True))
            and not any(receipt.get(key) for key in (
                "agiletc_url", "design_node", "review_node", "prd_only_completed", "design_node_requested",
                "material_refresh", "delivery_checkpoint", "lifecycle_execution", "qa_report", "feishu_report_submitted", "builds")))


def resume_design_only(owner, username, identifier, version, versions, node, *, prd_revision=None, confirmed_notes=None):
    """Re-read Feishu without a DB write lock, then archive and replace the exact stale receipt."""
    from .my_test_versions import _id
    from .requirement_version_case_design import read_feishu_status

    if (not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{64}", identifier)
            or not isinstance(node, str) or not KEY.fullmatch(node)
            or not isinstance(version, str) or not isinstance(versions, list) or version not in versions
            or not all(isinstance(v, str) and _id(v) for v in versions)
            or len(set(versions)) != len(versions)):
        raise ValueError("任务、规划版本或设计节点无效，请重新核对飞书状态")
    with designs._db() as db:
        _schema(db)
        row = db.execute("""SELECT * FROM requirement_commands
                            WHERE id=? AND owner=? AND intent='design_cases'""", (identifier, owner)).fetchone()
    if row is None:
        raise designs.Missing()
    prior = json.loads(row["result"])
    if (not can_resume_design_only(prior, row["due"])
            or prior["selection"].get("planning_version_id") != version):
        raise ValueError("该任务已处理或不符合仅恢复设计的条件，请刷新进度")
    current = read_feishu_status(owner, username, identifier)
    if not designs.authorized(owner, username):
        raise AccessDenied("permission_forbidden")
    recovery = current.get("recovery") or {}
    if (current.get("status") != "checked" or current.get("id") != identifier
            or current.get("story") != row["story"] or current.get("expected_version") != version
            or current.get("design") != {"status": "active", "owner": "assigned"}
            or recovery.get("available") is not True or recovery.get("design_node_id") != node
            or recovery.get("planning_version_ids") != current.get("current_versions")
            or sorted(current.get("current_versions") or []) != sorted(versions)):
        raise ValueError("原任务与飞书的版本、设计节点、负责人或用例关联已变化，请重新核对")
    pin = [current["story"], current["expected_version"], recovery["design_node_id"], sorted(current["current_versions"])]
    now = int(time.time())
    # An allowlist prevents carrying forward old approvals, snapshots and full-flow intent.
    queued = dict(status="queued", title=prior.get("title", ""), updated_at=now,
                  selection=dict(version_case_design=True, planning_version_id=version),
                  design_only_recovery=True, design_pin=pin)
    # Keep only a policy already assigned by the platform at enqueue.
    # No legacy upgrade, carried approval or caller-supplied threshold.
    from .requirement_coverage import DESIGN_SYNC_POLICY
    if prior.get("design_sync_policy") == DESIGN_SYNC_POLICY:
        queued["design_sync_policy"] = DESIGN_SYNC_POLICY
    if (prd_revision is not None or confirmed_notes is not None or prior.get("confirmed_criteria")
            or prior["status"] != "version_design_scope_changed" or recovery.get("prd_revision")):
        from .requirement_version_case_design import _design_clarifications

        if (not isinstance(prd_revision, str) or prd_revision != recovery.get("prd_revision")
                or not isinstance(confirmed_notes, list) or len(confirmed_notes) + recovery["prd_clause_count"] > 100
                or (not confirmed_notes and recovery.get("confirmed_notes"))):
            raise ValueError("需求文档或补充口径已变化，请重新核对")
        queued["confirmed_prd_revision"] = prd_revision
        if confirmed_notes:
            criteria = dict(story=row["story"], version=version, revision=prd_revision, notes=confirmed_notes)
            criteria["notes"] = _design_clarifications({"design_clarifications": criteria},
                                                        row["story"], version, prd_revision)
            queued["confirmed_criteria"] = criteria
    with designs._db() as db:
        db.execute("BEGIN IMMEDIATE")
        # Different version commands can still target the same Feishu node and case set.
        if db.execute("""SELECT 1 FROM requirement_commands WHERE config_key=? AND story=?
                         AND intent='design_cases' AND id<>? AND due<>? LIMIT 1""",
                      (row["config_key"], row["story"], identifier, TERMINAL_DUE)).fetchone():
            raise ValueError("同一需求还有用例设计任务在处理，请先核对进度")
        changed = db.execute("""UPDATE requirement_commands SET result=?, due=0
                                WHERE id=? AND owner=? AND intent='design_cases' AND config_key=?
                                AND story=? AND due=? AND result=?""",
                             (json.dumps(queued, ensure_ascii=False), identifier, owner, row["config_key"],
                              row["story"], row["due"], row["result"]))
        if changed.rowcount != 1:
            raise ValueError("任务已有新进度，请刷新后查看")
        if queued.get("confirmed_criteria"):
            from .confirmed_design_rules import remember
            remember(db, owner, row["config_key"], row["story"], version, prd_revision,
                     queued["confirmed_criteria"]["notes"])
        db.execute("""CREATE TABLE IF NOT EXISTS requirement_design_recoveries (
                      command_id TEXT NOT NULL, owner TEXT NOT NULL, config_key TEXT NOT NULL,
                      story TEXT NOT NULL, result TEXT NOT NULL, design_pin TEXT NOT NULL,
                      recovered_at INTEGER NOT NULL)""")
        db.execute("INSERT INTO requirement_design_recoveries VALUES(?,?,?,?,?,?,?)",
                   (identifier, owner, row["config_key"], row["story"], row["result"], json.dumps(pin), now))
    return {"id": identifier, **queued}


def confirm_figma_section(owner, identifier, revision, section_revision, frames):
    """Bind one offered subset. The worker independently re-reads the page before using it."""
    from .workbench_design_materials import FRAME_ID
    from .requirement_design_model import MAX_PROTOTYPES

    if (not all(isinstance(x, str) and re.fullmatch("[0-9a-f]{64}", x) for x in (identifier, revision, section_revision))
            or not isinstance(frames, list) or not 1 <= len(frames) <= MAX_PROTOTYPES
            or not all(isinstance(x, str) and FRAME_ID.fullmatch(x) for x in frames)
            or len(set(frames)) != len(frames)):
        raise ValueError("请选择当前分区下的有效画板")
    with designs._db() as db:
        _schema(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM requirement_commands WHERE id=? AND owner=? AND intent='design_cases'",
                         (identifier, owner)).fetchone()
        if row is None:
            raise designs.Missing()
        prior = json.loads(row["result"])
        selection = prior.get("selection") or {}
        pin = prior.get("section_design_pin")
        offered = prior.get("figma_candidates") or []
        if (row["due"] not in (TERMINAL_DUE, prior.get("updated_at", 0) + 300)
                or prior.get("status") != "awaiting_design_confirmation" or selection.get("version_case_design") is not True
                or prior.get("confirmation_revision") != revision
                or any(prior.get(key) for key in ("full_lifecycle", "review_requested", "joint_required",
                       "design_node", "agiletc_url", "design_node_requested", "prd_only_revision"))
                or not isinstance(pin, list) or len(pin) != 4
                or pin[:2] != [row["story"], selection.get("planning_version_id")]
                or prior.get("design_pin", pin) != pin or prior.get("confirmed_prd_revision", revision) != revision
                or len(offered) != 1 or offered[0].get("revision") != section_revision
                or not set(frames) <= set(offered[0].get("members", []))):
            raise ValueError("设计任务或画板已变化，请重新核对")
        prior.update(status="queued", design_only_recovery=True, design_pin=pin, confirmed_prd_revision=revision,
                     figma_section_selection=dict(revision=section_revision, frames=frames))
        for key in ("confirmation_revision", "figma_candidates", "section_design_pin", "materials", "reason",
                    "prd_sync_confirmation_revision", "prd_sync_approved_revision", "prd_sync_confirmed_at", "coverage_review"):
            prior.pop(key, None)
        db.execute("UPDATE requirement_commands SET result=?,due=0 WHERE id=?",
                   (json.dumps(prior, ensure_ascii=False), identifier))
        return {"id": identifier, "status": "queued", "design_only_recovery": True}


def _can_check_saved_gaps(receipt, due):
    draft = receipt.get('design') or {}
    stats = receipt.get('design_sync_coverage') or {}
    return (receipt.get('status') == 'prd_design_coverage_pending'
            and due in (TERMINAL_DUE, receipt.get('updated_at', 0) + 300)
            and (receipt.get('selection') or {}).get('version_case_design') is True
            and draft.get('status') == 'design_completed' and draft.get('design_id')
            and draft.get('source_id') and stats.get('met') is False and stats.get('missing')
            and all(receipt.get(k) for k in ('design_fields_revision','material_revision','prd_review_revision'))
            and not any(receipt.get(k) for k in ('design_gap_revision','design_gap_approval','design_gap_check','saved_gaps_checked',
                'agiletc_url','review_node','design_node','lifecycle_execution','_joint_reservation')))


def check_saved_gaps(owner, identifier, run):
    # Older drafts have no challenge. An explicit, read-only check may issue one.
    with designs._db() as db:
        _schema(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM requirement_commands WHERE id=? AND owner=? AND intent='design_cases'",
                         (identifier, owner)).fetchone()
        if not row:
            raise designs.Missing()
        value = json.loads(row['result'])
        if not _can_check_saved_gaps(value, row['due']) or run != value['design']['design_id']:
            raise ValueError('原草稿已变化或正在重新核对，请刷新任务')
        value.update(status='prd_design_rechecking', design_gap_check=run, updated_at=int(time.time()))
        db.execute('UPDATE requirement_commands SET result=?,due=0 WHERE id=?', (json.dumps(value),identifier))
        return dict(value,id=identifier)


def _submitted_design_retry(row, receipt):
    """Offer only re-verification of a submitted, previously approved design."""
    checkpoint = receipt.get('delivery_checkpoint') or {}
    approval = receipt.get('design_gap_approval') or {}
    draft = receipt.get('design') or {}
    if not (row['intent'] == 'design_cases' and row['due'] == TERMINAL_DUE
            and receipt.get('status') == 'draft_writeback_conflict'
            and checkpoint.get('phase') == 'submitted'
            and type(checkpoint.get('case_id')) is int and checkpoint['case_id'] > 0
            and re.fullmatch('[0-9a-f]{64}', str(checkpoint.get('sha256', '')))
            and approval.get('owner') == row['owner'] and approval.get('revision')
            and draft.get('design_id') and approval.get('design') == draft['design_id']
            and (receipt.get('selection') or {}).get('version_case_design') is True
            and not any(receipt.get(k) for k in ('full_lifecycle', 'review_requested', 'review_node',
                       'design_node', 'design_gap_revision', 'agiletc_url', 'material_refresh',
                       'lifecycle_execution', '_joint_reservation'))):
        return None
    # A delayed click for an earlier conflict must not restart a newer attempt.
    return hashlib.sha256(json.dumps(['resume-submitted', row['id'], row['owner'], checkpoint,
        approval['revision'], receipt.get('updated_at'), receipt.get('delivery_retry_count', 0)],
        sort_keys=True).encode()).hexdigest()


def confirm_design_gaps(owner, identifier, revision):
    """One approval is bound to one immutable draft and does not advance review or testing."""
    if not isinstance(revision, str) or not re.fullmatch('[0-9a-f]{64}', revision):
        raise ValueError('请刷新任务并重新核对缺口')
    with designs._db() as db:
        _schema(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM requirement_commands WHERE id=? AND owner=? AND intent='design_cases'",
                         (identifier,owner)).fetchone()
        if not row:
            raise designs.Missing()
        value = json.loads(row['result'])
        if _submitted_design_retry(row, value) == revision:
            # Keep the original approval and submitted checkpoint intact. The worker
            # rechecks scope and original content before writing only a missing link.
            value.pop('reason', None)
            value.update(status='prd_only_sync_queued', updated_at=int(time.time()),
                         delivery_retry_count=value.get('delivery_retry_count', 0) + 1)
            db.execute('UPDATE requirement_commands SET result=?,due=0 WHERE id=? AND owner=?',
                       (json.dumps(value, ensure_ascii=False), identifier, owner))
            return dict(value, id=identifier)
        if (value.get('design_gap_approval') or {}).get('revision') == revision and not value.get('design_gap_revision'):
            return _receipt(row)
        stats = value.get('design_sync_coverage') or {}
        draft = value.get('design') or {}
        partial = (value.get('manual_audit') and draft.get('status') == 'design_failed'
                   and draft.get('reason') == 'prd_audit_incomplete' and not stats
                   and value.get('case_count', 0) > 0 and not value.get('design_node'))
        if (value.get('status') != 'prd_design_coverage_pending' or value.get('design_gap_revision') != revision
                or (value.get('selection') or {}).get('version_case_design') is not True
                or not value.get('design_sync_audit')
                or (not partial and (not stats.get('missing') or stats.get('met') is not False))
                or any(g.get('code') == 'confirmed_rule_conflict' for g in value.get('review_gaps') or [])
                or value.get('agiletc_url') or value.get('lifecycle_execution') or value.get('_joint_reservation')
                or row['due'] not in (TERMINAL_DUE,value.get('updated_at',0)+300)):
            raise ValueError('草稿已变化或正在复核，请刷新后再确认')
        value['design_gap_approval'] = dict(revision=revision, owner=owner, confirmed_at=int(time.time()),
                                            design=draft['design_id'], missing=stats.get('missing', []),
                                            was_full_lifecycle=bool(value.get('full_lifecycle')))
        if value.get('manual_audit'):
            value['design_gap_approval']['manual_audit'] = value['manual_audit']
        value.pop('design_gap_revision')
        value.pop('design_gap_check',None)
        value.update(status='prd_only_sync_queued', review_requested=False, full_lifecycle=False,
                     updated_at=int(time.time()))
        db.execute('UPDATE requirement_commands SET result=?,due=0 WHERE id=?',
                   (json.dumps(value,ensure_ascii=False),identifier))
        return dict(value,id=identifier)


def confirm_prd_only(owner, identifier, revision):
    return _confirm_prd(owner, identifier, revision, publish=False)


def confirm_prd_sync(owner, identifier, revision, *, finish_review=False):
    if type(finish_review) is not bool:
        raise ValueError("评审确认参数无效")
    return _confirm_prd(owner, identifier, revision, publish=True, finish_review=finish_review)


def _confirm_prd(owner, identifier, revision, *, publish, finish_review=False):
    if not isinstance(revision, str) or len(revision) != 64:
        raise ValueError("需求文档版本无效，请刷新任务")
    if publish:
        ready, challenge, approval = "prd_only_design_ready", "prd_sync_confirmation_revision", "prd_sync_approved_revision"
    else:
        ready, challenge, approval = "awaiting_design_confirmation", "confirmation_revision", "prd_only_revision"
    with designs._db() as db:
        _schema(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM requirement_commands WHERE id=? AND owner=? AND intent='design_cases'",
                         (identifier, owner)).fetchone()
        if row is None:
            raise designs.Missing()
        prior = json.loads(row["result"])
        if prior.get("design_only_recovery") and finish_review:
            raise ValueError("本次只恢复设计，不能同时完成评审")
        if publish and (prior.get("selection") or {}).get("version_case_design") is not True:
            raise ValueError("请从版本进度打开对应的用例任务")
        if prior.get(challenge) != revision:
            if publish and prior.get(approval) == revision and prior["status"] != ready:
                return _receipt(row)
            raise ValueError("需求材料或草稿已变化，请刷新任务")
        if prior.get(approval) == revision:
            return _receipt(row)
        if prior["status"] != ready:
            raise ValueError("任务已继续处理，请刷新进度")
        if (publish and (finish_review or prior.get('full_lifecycle')) and
                prior.get('review_option') not in (None, 'waiting', 'active')):
            raise ValueError("当前没有可由你处理的独立评审节点，请先核对飞书流程")
        # Keep a running worker's lease. Its result writer checks for a concurrent approval.
        scheduled = prior.get("updated_at", 0) + 300
        due = 0 if row["due"] in (scheduled, TERMINAL_DUE) else row["due"]
        prior[approval] = revision
        if publish:
            prior["prd_sync_confirmed_at"] = int(time.time())
            prior["status"] = "prd_only_sync_queued"
            prior["review_requested"] = finish_review or prior.get("full_lifecycle", False)
        db.execute("UPDATE requirement_commands SET result=?,due=? WHERE id=?",
                   (json.dumps(prior, ensure_ascii=False), due, identifier))
        return {"id": identifier, **prior}


def save_coverage_review(owner, identifier, run_id, finding, clause, quote, note):
    from . import requirement_design_review as review

    with designs._db() as db:
        _schema(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM requirement_commands WHERE id=? AND owner=? "
                         "AND intent IN ('design_cases','run_tests','regress_build')",
                         (identifier, owner)).fetchone()
        if row is None:
            raise designs.Missing()
        prior = json.loads(row["result"])
        version_design = (prior.get("selection") or {}).get("version_case_design") or prior.get("audit_before_sync")
        run = prior.get("design") or {}
        review_statuses = {"prd_design_coverage_pending", "prd_design_rechecking"}
        if not version_design or prior["status"] not in review_statuses or run.get("design_id") != run_id:
            raise ValueError("草稿或流程已变化，请刷新原任务")
        sid = run["source_id"]
        source_owner, source = designs._source(db, owner, sid)
        if source_owner != owner or str((source.get("requirement_ref") or {}).get("requirement_id")) != row["story"]:
            raise designs.Missing()
        stored = db.execute("SELECT result FROM designs WHERE id=? AND owner=? AND source=? AND status='completed'",
                            (run_id, owner, sid)).fetchone()
        if stored is None:
            raise designs.Missing()
        entry = review.validate_finding(json.loads(stored["result"]), source, finding, clause, quote, note)
        decisions = review.current_decisions(run_id, prior)
        decisions[finding] = dict(entry, reviewer=owner, saved_at=int(time.time()))
        prior["coverage_review"] = dict(run=run_id, findings=decisions)
        prior["status"] = "prd_design_rechecking"
        due = 0 if row["due"] == TERMINAL_DUE or row["due"] <= prior["updated_at"] + 300 else row["due"]
        db.execute("UPDATE requirement_commands SET result=?, due=? WHERE id=?",
                   (json.dumps(prior, ensure_ascii=False), due, identifier))
        return {"id": identifier, **prior}


def queue_material_refresh(owner, identifier, focus=""):
    if not isinstance(focus, str) or len(focus) > 500:
        raise ValueError("本轮关注点须为不超过 500 字的文本")
    with designs._db() as db:
        _schema(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM requirement_commands WHERE id=? AND owner=? AND intent='design_cases'",
                         (identifier, owner)).fetchone()
        if row is None:
            raise designs.Missing()
        prior = json.loads(row["result"])
        current = prior.get("material_refresh") or {}
        if current.get("status") == "queued":
            return {"id": identifier, **prior}
        repair = prior.get("design_only_recovery") is True and not prior.get("agiletc_url")
        if repair:
            selection = prior.get("selection") or {}
            pin = prior.get("design_pin")
            version = selection.get("planning_version_id")
            eligible = (prior.get("status") in ("completed", "design_inputs_changed", "design_failed")
                        and selection.get("version_case_design") is True and isinstance(pin, list)
                        and len(pin) == 4 and pin[:2] == [row["story"], version]
                        and isinstance(pin[3], list) and version in pin[3]
                        and not any(prior.get(key) for key in ("review_requested", "full_lifecycle",
                                   "joint_required", "completed_design_delivery", "lifecycle_execution", "builds")))
        else:
            eligible = (prior.get("status") == "completed" and prior.get("design_node") == "completed"
                        and (prior.get("design") or {}).get("source_id"))
        if not eligible or row["due"] != TERMINAL_DUE:
            raise ValueError("请从已完成设计的原任务重新读取材料")
        lock = None
        if repair:
            if db.execute("""SELECT 1 FROM requirement_commands WHERE story=? AND config_key=?
                AND intent='design_cases' AND due<>?""", (row["story"], row["config_key"], TERMINAL_DUE)).fetchone():
                raise ValueError("同一需求的用例设计正在处理，请稍后重试")
            lock = _try_version_design_lock(row)
            if lock is None:
                raise ValueError("同一需求的用例设计正在处理，请稍后重试")
        try:
            request = dict(id=uuid4().hex, status="queued", requested_at=int(time.time()), focus=focus.strip())
            if repair:
                request["repair_draft"] = True
                db.execute("""CREATE TABLE IF NOT EXISTS requirement_material_refresh_history (
                    request TEXT PRIMARY KEY, command_id TEXT NOT NULL, owner TEXT NOT NULL, previous TEXT NOT NULL)""")
                db.execute("INSERT INTO requirement_material_refresh_history VALUES(?,?,?,?)",
                           (request["id"], identifier, owner, row["result"]))
            prior["material_refresh"] = request
            db.execute("UPDATE requirement_commands SET result=?,due=? WHERE id=?",
                       (json.dumps(prior, ensure_ascii=False), 0, identifier))
            db.commit()
            return {"id": identifier, **prior}
        finally:
            if lock is not None:
                os.close(lock)


def _report_details(db, scope):
    record = db.execute("""SELECT details FROM requirement_qa_report_details
        WHERE owner=? AND config_key=? AND story=? AND version=?""", scope).fetchone()
    details = json.loads(record["details"]) if record else qa_report.normalize_details({})
    revision = hashlib.sha256(json.dumps(details, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return details, revision


def save_qa_report_details(owner, identifier, version, revision, payload):
    details = qa_report.normalize_details(payload)
    with designs._db() as db:
        _schema(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT * FROM requirement_commands WHERE id=? AND owner=?", (identifier, owner)).fetchone()
        if row is None or row["intent"] != "qa_report":
            raise designs.Missing()
        prior = json.loads(row["result"])
        report = prior.get("qa_report") or {}
        if not isinstance(version, str) or not version or report.get("planning_version_id") != version:
            raise ValueError("报告的计划版本已变化，请重新打开报告")
        if row["due"] != TERMINAL_DUE or prior["status"] == "qa_completed" or prior.get("feishu_report_submitted"):
            raise ValueError("报告正在处理或已归档，请打开可编辑的 QA 报告")
        # Once a close command starts reading this snapshot, keep its input stable until that command settles.
        scope = (owner, row["config_key"], row["story"], version)
        active = db.execute("""SELECT result FROM requirement_commands
            WHERE owner=? AND config_key=? AND story=? AND intent='qa_report' AND due<?""",
            (*scope[:3], TERMINAL_DUE))
        for active_row in active:
            current = json.loads(active_row["result"])
            if (current.get("selection") or {}).get("finish_qa") and (
                    current.get("qa_report") or {}).get("planning_version_id") in (None, version):
                raise ValueError("同一需求正在同步飞书，请待同步结束后再补录")
        _, current_revision = _report_details(db, scope)
        if revision != current_revision:
            raise ValueError("补录已在另一处更新，请刷新报告")
        db.execute("""INSERT INTO requirement_qa_report_details VALUES (?,?,?,?,?)
            ON CONFLICT(owner,config_key,story,version) DO UPDATE SET details=excluded.details""",
            (*scope, json.dumps(details, ensure_ascii=False)))
        _, new_revision = _report_details(db, scope)
        report = qa_report.with_details(report, details)
        status = prior["status"]
        if (prior.get("selection") or {}).get("finish_qa") and not report["accepted"]:
            status = "qa_report_incomplete"
        updated = {**prior, "status": status, "qa_report": report, "details_revision": new_revision,
                   "updated_at": int(time.time())}
        db.execute("UPDATE requirement_commands SET result=? WHERE id=?",
                   (json.dumps(updated, ensure_ascii=False), identifier))
        return {"id": identifier, **updated}


def _story(cfg, story, fields, headers):
    path = f"/open_api/{cfg['project_key']}/work_item/{cfg['work_item_type_key']}/query"
    rows = project.project_post(path, {
        "work_item_ids": [int(story)], "fields": list(dict.fromkeys(fields)),
        "expand": {"need_workflow": True, "need_rich_text_mark_down": True, "relation_fields_detail": True},
    }, headers=headers)["data"]
    if not isinstance(rows, list) or len(rows) != 1 or _scoped_id(cfg, rows[0]) != story:
        raise ValueError("feishu_story_mismatch")
    return rows[0]


def _material_rule(cfg, policy):
    field = policy.get("figma_field", cfg.get("figma_field"))
    if field is None:
        return cfg
    if not isinstance(field, str) or not KEY.fullmatch(field) or not cfg.get("figma_files"):
        raise ValueError("figma_mapping_invalid")
    return dict(cfg, figma_field=field)


def _material_checks(cfg, item):
    from .feishu_development_design import prototype_reference
    from .feishu_wiki_acceptance import wiki_reference

    checks = []
    prd_field = cfg.get("acceptance_field")
    if prd_field:
        value = _value(item["fields"], prd_field)
        document = (value.get("link") or value.get("url")) if isinstance(value, dict) else value
        row = {"source": "prd", "status": "linked"}
        try:
            if not document:
                raise ValueError("acceptance_text_required")
            if isinstance(document, str) and document.strip().lower().startswith(("https://", "http://")):
                wiki_reference(document.strip())
        except ValueError as error:
            row.update(status="blocked", reason=str(error))
        checks.append(row)
    link = None
    if cfg.get("figma_field"):
        link = _value(item["fields"], cfg["figma_field"])
        row = {"source": "figma", "status": "linked"}
        try:
            links = link if isinstance(link, list) else [link]
            if not 1 <= len(links) <= 8:
                raise ValueError("figma_frame_count_invalid")
            for url in links:
                prototype_reference(cfg, url)
        except ValueError as error:
            reason = str(error)
            row.update(status="blocked", reason=reason if reason.startswith("figma_") else "figma_frame_link_required")
        checks.append(row)
    return checks, link


def preview_materials(configs, result, policy):
    if result.get("intent") == "run_api_tests":
        return []
    mode = "development_design" if result.get("intent") == "design_cases" else "qa_build_smoke"
    rules = [cfg for cfg in configs if cfg.get("project_key") == result.get("project")
             and cfg.get("app_id") == result.get("app_id") and cfg.get("mode") == mode]
    if len(rules) != 1:
        return []
    if result.get("intent") in {"design_cases", "run_tests", "regress_build"}:
        return _preview_design_materials(rules[0], result["requirement_id"], policy)
    cfg = _material_rule(rules[0], policy)
    fields = [cfg[name] for name in ("acceptance_field", "figma_field") if name in cfg]
    story = _story(cfg, str(result["requirement_id"]), fields, project.project_headers())
    return _material_checks(cfg, story)[0]


def _preview_design_materials(cfg, story, policy):
    if policy.get("description_design") is True:
        from .feishu_prd_first import description_clauses
        keys = ["description", "planning_version", design_materials.design_field(cfg, policy)]
        item = _story(cfg, str(story), [key for key in keys if key], project.project_headers())
        try:
            clauses = description_clauses(item)
        except ValueError as error:
            return [{"source": "description", "status": "blocked", "reason": str(error)}]
        selected = design_materials.discover_figma(cfg, item, clauses, policy)
        return [{"source": "description", "status": "verified"},
                {"source": "figma", "status": "linked", "origin": selected.origin}
                if selected.links else {"source": "figma", "status": "waiting", "reason": selected.reason}]
    rule = policy.get("prd_first") or {}
    if rule.get("acceptance_field"):
        cfg = dict(cfg, acceptance_field=rule["acceptance_field"])
    scope = {**policy, **rule}
    try:
        keys = ["description", "planning_version", design_materials.document_field(cfg, scope), design_materials.design_field(cfg, scope)]
        item = _story(cfg, str(story), [key for key in keys if key], project.project_headers())
        prd = design_materials.document_material(cfg, item, scope).clauses
    except ValueError as error:
        reason = str(error)
        if reason.startswith("prd_document_"):
            return [{"source": "prd", "status": "blocked", "reason": reason}]
        raise
    if rule.get("figma_frame_links"):
        from .feishu_prd_first import _selected_figma
        try:
            links = _selected_figma(cfg, scope["figma_field"], rule, _value(item["fields"], scope["figma_field"]))
            selected = design_materials.FigmaDesign(links, "feishu", "")
        except ValueError as error:
            selected = design_materials.FigmaDesign(reason=str(error))
    else:
        selected = design_materials.discover_figma(cfg, item, prd, scope)
    return [
        {"source": "description" if design_materials.description_source(cfg, item, scope) else "prd", "status": "verified"},
        {"source": "figma", "status": "linked", "origin": selected.origin}
        if selected.links else {"source": "figma", "status": "waiting", "reason": selected.reason},
    ]


def _active(item):
    nodes = item.get("current_nodes")
    if not isinstance(nodes, list):
        raise ValueError("feishu_stage_unverified")
    return {node["id"] for node in nodes}


def _finish_node(cfg, story, name, node_id, fetch, headers):
    from .mobile_smoke_node import apply_node, date_ms, estimate

    today = date_ms(time.time_ns())
    path = f"/open_api/{cfg['project_key']}/workflow/story/{story}/node/{node_id}"

    def write(operation, body):
        if operation == "confirm":
            project.project_post(path + "/operate", body, headers=headers)
        else:
            project.project_put_node(path, body, headers=headers)

    return apply_node({"story_id": story, "node_id": node_id, "node_name": name},
                      (today, today), estimate(cfg["clause_count"]), fetch, write)


def _review_node(story):
    nodes = (story.get("workflow_infos") or {}).get("workflow_nodes") or []
    found = [node for node in nodes if node.get("name") == CASE_REVIEW and KEY.fullmatch(str(node.get("id", "")))]
    return found[0] if len(found) == 1 else None


def _review_design(cfg, story, policy, design, fetch, headers):
    from .requirement_coverage import review_gaps
    gaps = review_gaps(design["result"], policy.get("required_platforms", ()))
    if gaps:
        return {"status": "case_review_blocked", "review_gaps": gaps}
    node = _review_node(fetch())
    if not node:
        return {"status": "case_review_node_unverified"}
    expected_id = node["id"]
    phase = _finish_node(cfg, story, policy["design_node_name"], policy["design_node_id"], fetch, headers)
    if phase != "completed":
        return {"status": phase, "design_node": phase}
    return _finish_review_node(cfg, story, fetch, headers, expected_id=expected_id)


def _finish_review_node(cfg, story, fetch, headers, *, expected_id=None):
    class ReviewChanged(Exception):
        pass

    def verified():
        # apply_node reads again before scheduling and confirming. A reassignment
        # or a different same-name node must invalidate every pending write.
        current = fetch()
        node = _review_node(current)
        if not node or (expected_id is not None and node["id"] != expected_id):
            raise ReviewChanged("case_review_node_unverified")
        if node["id"] in _active(current):
            active = [n for n in current["current_nodes"] if n["id"] == node["id"]]
            if len(active) != 1:
                raise ReviewChanged("case_review_node_unverified")
            owners = active[0].get("owners", node.get("owners"))
            if not isinstance(owners, list) or not headers.get("X-USER-KEY") or headers["X-USER-KEY"] not in owners:
                raise ReviewChanged("case_review_owner_unverified")
        elif not node.get("actual_finish_time"):
            raise ReviewChanged("case_review_waiting")
        return current

    try:
        expected_id = _review_node(verified())["id"]
        phase = _finish_node(cfg, story, CASE_REVIEW, expected_id, verified, headers)
    except ReviewChanged as error:
        return {"status": str(error), "design_node": "completed"}
    return {"status": phase, "design_node": "completed", "review_node": phase}


def _linked(item, fields, url):
    from . import design_case_links
    try:
        return bool(url) and not design_case_links.missing(item, fields, url)
    except ValueError:
        return False


def _sync_and_writeback(cfg, story, policy, fields, headers, design, fetch, prior_url=None):
    from .agiletc_requirement_sync import sync_bound_case

    options = {"before_save": policy["_before_case_save"]} if "_before_case_save" in policy else {}
    url = prior_url or sync_bound_case(policy["agiletc"], policy["requirement_url"],
                                      story, design["result"]["cases"], **options)
    from . import design_case_links
    current = fetch()
    pending = design_case_links.missing(current, fields, url)
    if pending:
        path = f"/open_api/{cfg['project_key']}/work_item/story/{story}"
        project.project_put_item(path, {"update_fields": [
            {"field_key": field, "field_value": url} for field in pending
        ]}, headers=headers)
    if not _linked(fetch(), fields, url):
        raise ValueError("feishu_case_link_unverified")
    return url


def _advance_qa_report(row, cfg, actor, policy, *, execution_receipt=None):
    from functools import lru_cache
    from . import feishu_project_defects, my_test_versions, requirement_intake, ui_execution_service as execution
    from .requirement_version_report import CASE_LINK, FEISHU_LINK, _field_metadata
    from . import requirement_version_scope
    from .ui_execution_contract import AccessDenied

    require_ui_actor(actor, permission="ui.view", app_id=cfg["app_id"])
    story = row["story"]
    owner = row["owner"]
    rule = policy.get("qa_report")
    fields = ["planning_version", "current_nodes"]
    case_fields = [key for key in (policy.get("case_link_fields") or ()) if isinstance(key, str) and KEY.fullmatch(key)]
    fields.extend(case_fields)
    if qa_report.mapping(rule):
        fields.append(rule["link_field"])
    headers = project.project_headers()

    schema = {}
    if "joint_api" in policy:
        from functools import partial
        schema = _field_metadata(partial(project.project_post, headers=headers),
                                 cfg["project_key"], cfg["work_item_type_key"])
        fields.extend(requirement_version_scope.field_keys(schema))

    def fetch():
        return _story(cfg, story, fields, headers)

    item = fetch()
    if not isinstance(item["name"], str) or not any(alias in item["name"] for alias in policy.get("aliases", [])):
        return {"status": "requirement_not_found"}
    version = qa_report.planning_version(item)
    previous = json.loads(row["result"])
    prior_report = previous.get("qa_report") or {}
    selection = previous.get("selection") or {}
    if (not version or prior_report.get("planning_version_id") not in (None, version)
            or selection.get("planning_version_id") not in (None, version)):
        return {"status": "qa_version_unverified"}
    platforms = policy.get("required_platforms") or []
    if not platforms or len(set(platforms)) != len(platforms) or not set(platforms) <= {"android", "ios"}:
        return {"status": "qa_platform_scope_missing"}
    pending_execution = False
    execution_job_id = dict(row).get("id") if execution_receipt else None
    if execution_receipt is None:
        with requirement_intake._db() as db:
            app = cfg["app_id"]
            _, receipts = my_test_versions._receipts(db, owner, {cfg["project_key"]: {app}}, by_version=True)
        scoped, _ = my_test_versions.version_commands(receipts.get((cfg["project_key"], story), {}), version)
        # A targeted defect retest is not a replacement for the requirement's full execution.
        execution_receipt = {}
        current, latest = my_test_versions.latest_requirement_run(scoped)
        if current:
            intent = "design_cases" if scoped.get("design_cases") is current else "run_tests"
            run = next(my_test_versions._execution_commands({intent: current}, version, {app}), None)
            if run and run[1].get("builds"):
                execution_job_id = current.get("id")
                execution_receipt = dict(run[1], app_id=app)
        pending_execution = latest is not None and not execution_receipt
    # Check for a superseding release before closing QA, including on the automatic path.
    # Never fill an invalid explicitly supplied command with another run's results.
    elif (execution_receipt.get("app_id") != cfg["app_id"]
          or execution_receipt.get("planning_version_ids") != [version]
          or not execution_receipt.get("builds")):
        return {"status": "qa_version_unverified"}
    source_runs = my_test_versions._release_rows(owner)

    with designs._db() as db:
        _schema(db)
        scope = (owner, json.dumps([cfg["project_key"], cfg["app_id"]]), story, version)
        details, revision = _report_details(db, scope)

    @lru_cache(maxsize=64)
    def read_batch(batch_id):
        try:
            return execution.get_ui_batch(actor, batch_id)
        except AccessDenied:
            return None

    report = qa_report.summarize(cfg, owner, story, version, platforms, source_runs,
                                 execution_receipt, read_batch,
                                 review_batch=feishu_project_defects.batch_review)
    declared = requirement_version_scope.resolve(item, schema, policy, version)
    report = requirement_joint.evaluate(report, execution_receipt, cfg, policy, story, version, execution_job_id)
    report["scope"] = declared
    if (pending_execution or declared["status"] != "confirmed" or declared["api"] not in {"required", "not_applicable"}
            or set(declared["required_platforms"]).intersection(requirement_version_scope.MOBILE) != set(platforms)):
        report["accepted"] = False
    slug = item.get("simple_name") or cfg.get("project_slug")
    if isinstance(slug, str):
        url = f"https://project.feishu.cn/{slug}/story/detail/{story}"
        if FEISHU_LINK.fullmatch(url):
            report["requirement_url"] = url
    links = [_value(item["fields"], field) for field in case_fields]
    links = {value for raw in links for value in [raw.get("link") if isinstance(raw, dict) else raw]
             if isinstance(value, str) and CASE_LINK.fullmatch(value)}
    if len(links) == 1:
        report["case_url"] = next(iter(links))
    report = qa_report.with_details(report, details)
    result = {"qa_report": report, "details_revision": revision}
    # Once the link is submitted, it must keep resolving to the exact snapshot
    # sent to Feishu. Re-check both platforms, phase revisions and manual notes.
    if previous.get("feishu_report_submitted") and (
            report != prior_report or revision != previous.get("details_revision")):
        return {"status": "qa_report_incomplete", "evidence_changed": True,
                "qa_report": prior_report, "details_revision": previous.get("details_revision"),
                "feishu_report_submitted": True}
    if not selection.get("finish_qa"):
        return {**result, "status": "qa_report_ready"}
    if not report["accepted"]:
        return {**result, "status": "qa_report_incomplete"}
    url = qa_report.report_url(os.getenv("MIDSCENE_QA_REPORT_BASE_URL", ""), row["id"])
    if not qa_report.mapping(rule) or not url:
        return {**result, "status": "qa_report_mapping_missing"}

    # A link must already resolve to a persisted evidence snapshot before Feishu can receive it.
    if report != prior_report or revision != previous.get("details_revision"):
        return {**result, "status": "qa_report_publish_pending"}
    published = qa_report.publish(cfg, story, rule, url, version, fetch, headers)
    if published["status"] in {"qa_report_link_pending", "qa_confirmation_pending", "qa_completed"}:
        published["feishu_report_submitted"] = True
    return {**result, **published}


def _phase_ids(results, builds, phase):
    """Each selected platform must return exactly one batch for this stage."""
    if len(results) != len(builds):
        return None
    ids = set()
    for result, build in zip(results, builds):
        rows = result.get("batches") or []
        if len(rows) != 1 or rows[0].get("platform") != build.get("platform"):
            return None
        if (result.get("build_context") or {}).get("phase", phase) != phase:
            return None
        identifier = rows[0].get("ui_batch_id")
        if not isinstance(identifier, str) or not identifier or identifier in ids:
            return None
        ids.add(identifier)
    return ids or None


def _build_scope_matches(cfg, builds, required, source_id, selection, sequence):
    from . import my_test_versions

    if not builds or not all(isinstance(row, dict) for row in builds):
        return False
    platforms = [row.get("platform") for row in builds]
    if selection:
        if (len(builds) != 1 or platforms[0] not in required
                or selection.get("platform", platforms[0]) != platforms[0]
                or selection.get("sequence", sequence) != sequence
                or selection.get("id", builds[0].get("build_id")) != builds[0].get("build_id")):
            return False
    elif len(builds) != len(required) or set(platforms) != set(required) or len(set(platforms)) != len(builds):
        return False
    app = cfg["app_id"]
    packages = my_test_versions.package_bindings([cfg], cfg["project_key"], {app})[app]
    return (not my_test_versions.mixed_build_versions([{"version": row.get("version_name")} for row in builds])
            and all(row.get("source_id") == source_id and row.get("environment") == "qa"
                    and row.get("package") and row["package"] == packages.get(row.get("platform"))
                    and row.get("build_id") and row.get("version_name") and str(row.get("version_code") or "").strip()
                    for row in builds))


def _read_phase(actor, owner, app, receipt, phase):
    """Verify original batch evidence independently of the submitter's summary."""
    from .ui_execution_contract import AccessDenied
    from .ui_execution_service import get_ui_batch

    smoke = phase == "smoke"
    blocked = "smoke_blocked" if smoke else "regression_unverified"
    pending = "smoke_pending" if smoke else "remaining_pending"
    batches = []
    failed = False
    for row in receipt["builds"]:
        ids = qa_report.command_batches(receipt, row)[phase]
        if len(ids) != 1:
            return blocked, []
        identifier, = ids
        try:
            batch = get_ui_batch(actor, identifier)
        except AccessDenied:
            return blocked, []
        if not batch or not batch.get("execution_settled"):
            return pending, []
        build = dict(id=row["build_id"], package=row["package"], version=row["version_name"], code=row["version_code"])
        evidence = qa_report._phase(owner, app, row["platform"], build, batch, identifier)
        if not smoke and evidence["status"] == "failed":
            # An earlier device failure must not stop polling a still-running sibling.
            failed = True
            continue
        if evidence["status"] != "passed" or not evidence.get("settled"):
            return blocked, []
        if not evidence["archived"]:
            return (pending if batch.get("report_status") in {"pending", "generating"} else blocked), []
        batches.append(batch)
    return ("regression_failed", []) if failed else (None, batches)


def advance(row, rules, policy):
    from . import feishu_build_plan as builds, feishu_development_design as development
    from . import requirement_build_replay, requirement_intake as intake

    story = row["story"]
    owner = row["owner"]
    specified = row["intent"] == "regress_build"
    run = row["intent"] in {"run_tests", "regress_build"}
    if (run or row['intent'] == 'run_api_tests') and (problem := environment.qa_blocker(json.loads(row['result']))):
        return problem
    mode = "qa_build_smoke" if run or row["intent"] == "qa_report" else "development_design"
    candidates = [rule for rule in rules if rule.get("mode") == mode]
    if len(candidates) != 1:
        return {"status": "command_project_scope_unconfigured"}
    cfg, = candidates
    actor = actor_from_trusted_username(cfg["username"])
    if actor.get("user_id") != owner or not designs.authorized(owner, cfg["username"]):
        raise PermissionError()
    if row["intent"] == "design_cases" and (json.loads(row["result"]).get("selection") or {}).get("version_case_design"):
        from . import requirement_version_case_design

        with actor_context(actor):
            prior = json.loads(row["result"])
            if "design_only_recovery" in prior or "design_pin" in prior:
                pin = prior.get("design_pin")
                if (prior.get("design_only_recovery") is not True or not isinstance(pin, list)
                        or len(pin) != 4 or not isinstance(pin[3], list)
                        or cfg.get("work_item_type_key") != "story"):
                    return dict(status="version_design_scope_changed", reason="design_scope_unverified")
                return requirement_version_case_design.advance(row, cfg, policy,
                    design_pin=(pin[0], pin[1], pin[2], tuple(pin[3])))
            return requirement_version_case_design.advance(row, cfg, policy)
    if row["intent"] == "run_api_tests":
        from . import requirement_api_command
        with actor_context(actor):
            return requirement_api_command.advance(row, cfg, policy, story_reader=_story)
    if row["intent"] == "qa_report":
        with actor_context(actor):
            return _advance_qa_report(row, cfg, actor, policy)
    if row["intent"] == "design_cases" and policy.get("description_design") is True:
        from . import feishu_prd_first

        with actor_context(actor):
            return feishu_prd_first.advance_description(row, cfg, policy, story_reader=_story)
    if row["intent"] == "design_cases" and policy.get("prd_first"):
        from . import feishu_prd_first

        with actor_context(actor):
            return feishu_prd_first.advance(row, cfg, policy, story_reader=_story)
    if run:
        cfg = _material_rule(cfg, policy)
    case_fields = policy.get("case_link_fields", [])
    node_name = policy.get("design_node_name")
    design_node = policy.get("design_node_id")
    smoke_node = policy.get("smoke_node_id")
    if (cfg["work_item_type_key"] != "story" or not case_fields or not all(KEY.fullmatch(f) for f in case_fields)
            or not isinstance(node_name, str) or not design_node or not KEY.fullmatch(design_node)
            or (run and (not smoke_node or not KEY.fullmatch(smoke_node)
                         or smoke_node not in cfg.get("current_node_ids", [])))):
        return {"status": "feishu_command_mapping_unconfigured"}
    fields = ["description", "planning_version", *case_fields] + [cfg[key] for key in ("acceptance_field", "scenario_field", "revision_field",
                                                   "figma_field", "build_field") if key in cfg]
    fields.append(design_materials.document_field(cfg, policy))
    figma_field = design_materials.design_field(cfg, policy)
    if figma_field:
        fields.append(figma_field)
    headers = project.project_headers()
    prior = json.loads(row["result"])
    joint = run and prior.get("joint_required") is True
    schema = {}
    if joint and "joint_api" in policy:
        from functools import partial
        from . import requirement_version_scope
        from .requirement_version_report import _field_metadata
        schema = _field_metadata(partial(project.project_post, headers=headers),
                                 cfg["project_key"], cfg["work_item_type_key"])
        fields.extend(requirement_version_scope.field_keys(schema))

    def fetch():
        return _story(cfg, story, fields, headers)

    item = fetch()
    pinned = prior.get("builds")
    existing_url = prior.get("agiletc_url")
    selection = prior.get("selection") if specified else None
    if specified and not selection:
        return {"status": "specified_build_missing"}
    active = _active(item)
    if not any(alias in item["name"] for alias in policy.get("aliases", [])):
        return {"status": "requirement_not_found"}
    finished_smoke = any(node.get("id") == smoke_node and node.get("actual_finish_time")
                         for node in (item.get("workflow_infos") or {}).get("workflow_nodes", ()))
    lifecycle = run and prior.get("lifecycle_design") is True
    if joint:
        joint_version = qa_report.planning_version(item)
        selected_version = (prior.get("selection") or {}).get("planning_version_id")
        if (not joint_version or selected_version not in (None, joint_version)
                or policy.get("planning_version_id") not in (None, joint_version)
                or (pinned and prior.get("planning_version_ids") != [joint_version])):
            return {"status": "qa_version_unverified"}
        if "joint_api" in policy:
            declared = requirement_version_scope.resolve(item, schema, policy, joint_version)
            if (declared["status"] != "confirmed" or
                    set(declared["required_platforms"]).intersection(requirement_version_scope.MOBILE)
                    != set(policy.get("required_platforms") or [])):
                return {"status": "qa_build_scope_mismatch"}
    if lifecycle and qa_report.planning_version(item) != prior.get("lifecycle_version"):
        return {"status": "qa_version_unverified"}
    if run and smoke_node not in active and not pinned and not (
            specified and finished_smoke and qa_verification_active(item)):
        return {"status": "awaiting_smoke_node" if lifecycle and not finished_smoke else "stage_changed"}
    review = _review_node(item)
    if (not run and design_node not in active and not active.intersection(cfg.get("current_node_ids", []))
            and not (review and (review["id"] in active or (existing_url and review.get("actual_finish_time"))))):
        return {"status": "stage_changed"}

    with actor_context(actor):
        if run:
            require_ui_actor(actor, permission="ui.execute", app_id=cfg["app_id"])
        frozen = bool(run and (pinned or lifecycle) and prior.get("design_material_source") == "verified_prd")
        legacy_pinned = run and pinned and not frozen
        if frozen:
            if not existing_url or not prior.get("design"):
                return {"status": "design_changed_since_build"}
            design_result = prior["design"]
            source, _ = designs.completed_design(owner, design_result["source_id"], design_result["design_id"])
            ref = source.get("requirement_ref") or {}
            if (ref.get("source") != "feishu-project:" + cfg["project_key"] or
                    ref.get("app_id") != cfg["app_id"] or ref.get("requirement_id") != story or
                    ref.get("revision") != prior.get("material_revision")):
                return {"status": "design_changed_since_build"}
            if lifecycle:
                if not _linked(item, case_fields, existing_url):
                    return {"status": "design_case_link_changed"}
                current_material = design_materials.document_material(cfg, item, policy)
                if design_materials.approval_revision(item, current_material.clauses, cfg, policy,
                                                      images=current_material.images) != prior.get("prd_review_revision"):
                    return {"status": "design_inputs_changed"}
            event_id = story + "." + hashlib.sha256(ref["revision"].encode()).hexdigest()
            material = dict(ref, event_id=event_id, title=source["title"],
                            acceptance_criteria=[clause["text"] for clause in source["clauses"]])
            link = None
        elif legacy_pinned:
            checks, link = _material_checks(cfg, item)
            if any(row["status"] == "blocked" for row in checks):
                return {"status": "awaiting_materials", "materials": checks}
            if not existing_url:
                return {"status": "design_changed_since_build"}
            material, _ = _item(cfg, item, story)
        else:
            observed_cfg = cfg
            try:
                snapshot = design_materials.document_material(cfg, item, policy)
                prd = snapshot.clauses
            except ValueError as error:
                if not str(error).startswith("prd_document_"):
                    raise
                return {"status": "awaiting_materials", "materials": [
                    {"source": "prd", "status": "blocked", "reason": str(error)},
                ]}
            confirm_revision = design_materials.approval_revision(item, prd, cfg, policy, images=snapshot.images)

            def confirmation():
                return {**design_materials.confirmation(item, prd, selected, cfg, policy),
                        "confirmation_revision": confirm_revision, "prd_image_count": len(snapshot.images)}

            selected = design_materials.discover_figma(cfg, item, prd, policy)
            approved = prior.get("prd_only_revision") == confirm_revision
            if run and not selected.links:
                approved = design_materials.approved_prd_only(owner, cfg, story, confirm_revision)
            if not selected.links and not approved:
                decision = confirmation()
                if run:
                    return {**decision, "status": "design_confirmation_required", "confirmation_revision": None}
                return decision
            if not selected.links and prior.get("prd_only_completed") == confirm_revision:
                return {"status": "prd_only_design_synced"}
            cfg = dict(design_materials.generation_scope(cfg, selected), prd_images=snapshot.images)
            if selected.links and figma_field:
                cfg["figma_field"] = figma_field
            link = selected.links or None
            material, _ = _item(dict(cfg, acceptance_field=design_materials.document_field(cfg, policy)), item, story,
                                document_clauses=prd)
            checks = [{"source": "prd", "status": "verified"}]
            if link:
                checks.append({"source": "figma", "status": "linked", "origin": selected.origin})
        event = intake._event(material)
        cfg = dict(cfg, clause_count=len(event["acceptance_criteria"]))
        if prior.get("material_revision") and prior["material_revision"] != event["revision"]:
            if pinned:
                return {"status": "design_changed_since_build"}
            existing_url = None
        try:
            if existing_url and not frozen and development.store_source(cfg, event, link) != prior["design"]["source_id"]:
                if pinned:
                    return {"status": "design_changed_since_build"}
                existing_url = None
            if existing_url:
                design_result = prior["design"]
            else:
                design_result = development.create_design(cfg, event, link)
                intake.record_stage(event, "development_design", design_result)
        except ValueError as error:
            reason = str(error)
            if not reason.startswith("figma_"):
                raise
            if run:
                return {"status": "awaiting_materials", "materials": [
                    dict(row, status="blocked", reason=reason) if row["source"] == "figma" else row for row in checks
                ]}
            selected = design_materials.FigmaDesign(reason=reason)
            if not approved:
                return confirmation()
            if prior.get("prd_only_completed") == confirm_revision:
                return {"status": "prd_only_design_synced"}
            cfg = design_materials.generation_scope(cfg, selected)
            link = None
            design_result = development.create_design(cfg, event, link)
            intake.record_stage(event, "development_design", design_result)
        if design_result["status"] != "design_completed":
            return design_result
        source_id = design_result["source_id"]
        design_source, design = designs.completed_design(owner, source_id, design_result["design_id"])
        sync_stats = {}
        if not frozen and not legacy_pinned:
            from . import requirement_coverage, requirement_design_review
            from .feishu_prd_first import QUALITY_GAPS
            reviewed = requirement_design_review.apply_decisions(design["result"], design_result["design_id"], prior)
            gaps = requirement_coverage.review_gaps(reviewed)
            if not run:
                sync_stats = requirement_coverage.design_sync_coverage(reviewed, prior, gaps)
            if not sync_stats.get("eligible") and any(
                    gap["code"] in QUALITY_GAPS | {"expectations_unresolved"} for gap in gaps):
                return dict(status="prd_design_coverage_pending", design=design_result, audit_before_sync=True,
                            **({"design_sync_coverage": sync_stats} if sync_stats else {}),
                            review_gaps=gaps, coverage_review_findings=list(requirement_design_review.findings(reviewed)),
                            material_references=reviewed.get("coverage", {}).get("references", []),
                            case_count=len(reviewed.get("cases") or []))
            design = dict(design, result=reviewed)
        checked_frames = {}

        def checked_fetch(*, same_stage=True):
            latest = fetch()
            if not design_materials.current_inputs_match(observed_cfg, policy, item, latest, confirm_revision,
                                                        embedded=True, same_stage=same_stage):
                raise ValueError("design_inputs_changed")
            if link:
                design_materials.verify_bound_frames(cfg, design_source, checked_frames, links=link)
            return latest

        try:
            if frozen:
                url = existing_url
            elif legacy_pinned:
                url = _sync_and_writeback(cfg, story, policy, case_fields, headers, design, fetch, existing_url)
            else:
                checked_fetch()
                url = _sync_and_writeback(cfg, story, policy, case_fields, headers, design, checked_fetch,
                                         existing_url if run else None)
        except ValueError as error:
            if str(error) in {"design_inputs_changed", "figma_frame_unavailable"} or str(error).startswith("prd_document_"):
                return {"status": "design_inputs_changed"}
            raise
        receipt = {"agiletc_url": url, "design": design_result, "material_revision": event["revision"]}
        if not legacy_pinned:
            receipt["design_material_source"] = "verified_prd"
            if not frozen:
                receipt.update(prd_review_revision=confirm_revision, prd_image_count=len(snapshot.images))
        if not run:
            if sync_stats:
                receipt["design_sync_coverage"] = sync_stats
            version = qa_report.planning_version(item)
            if version:
                receipt["planning_version_ids"] = [version]
            receipt["case_count"] = len(design["result"]["cases"])
            if not link:
                from .requirement_coverage import review_gaps
                return {**receipt, "status": "prd_only_design_synced", "prd_only_completed": confirm_revision,
                        "review_gaps": review_gaps(design["result"], policy.get("required_platforms", ()))}
            # The design-to-review transition legitimately changes the active workflow stage.
            # Still reject a changed document or design link before any remaining node writes.
            try:
                review_result = _review_design(cfg, story, policy, design,
                                               lambda: checked_fetch(same_stage=False), headers)
            except ValueError as error:
                if str(error) in {"design_inputs_changed", "figma_frame_unavailable"} or str(error).startswith("prd_document_"):
                    return {"status": "design_inputs_changed"}
                raise
            return {**receipt, **review_result}

        sequence = prior.get("build_sequence")
        sequences = (prior.get("build_sequences") or {}) if pinned else {}
        if joint and not pinned and "_joint_reservation" in prior and cfg.get("build_source") == "packaging_hook":
            from . import requirement_joint_guard
            recovered = requirement_joint_guard.recover(prior["_joint_reservation"], joint_version, cfg, event, source_id)
            if not recovered:
                return {**receipt, "status": "qa_build_scope_mismatch"}
            pinned, sequences = recovered
            if specified:
                sequence = sequences[pinned[0]["platform"]]["sequence"]
        if specified and not pinned:
            if cfg.get("build_source") != "packaging_hook":
                return {**receipt, "status": "specified_build_inbox_required"}
            state, build, sequence = builds.specified_build(cfg, event, source_id, selection)
            if state != "ready":
                return {**receipt, "status": state}
            pinned = [build]
        if not pinned:
            # A command uses only QA build receipts scoped to this material revision.
            pinned = (builds.current_builds(cfg, event, sequences) if cfg.get("build_source") == "packaging_hook"
                      else [_value(item["fields"], cfg["build_field"])])
            pinned = [json.loads(value) if isinstance(value, str) else value for value in pinned if value]
            if not pinned:
                return {**receipt, "status": "awaiting_qa_build"}
        if not _build_scope_matches(cfg, pinned, policy.get("required_platforms") or (), source_id, selection, sequence):
            return {**receipt, "status": "qa_build_scope_mismatch"}
        planning = _value(item["fields"], "planning_version")
        version_ids = sorted({str(value) for value in planning
                              if type(value) in (str, int) and str(value).isdigit()}) if isinstance(planning, list) else []
        receipt["planning_version_ids"] = prior.get("planning_version_ids", []) if prior.get("builds") else version_ids
        receipt["builds"] = pinned
        if sequences:
            receipt["build_sequences"] = sequences
        if specified:
            receipt["build_sequence"] = sequence
            prepared = requirement_build_replay.prepare(cfg, event, source_id, design, pinned[0],
                                                        sequence, receipt["planning_version_ids"])
            if prepared["status"] != "ready":
                return {**receipt, "status": prepared["status"]}

        def launch(hold):
            if specified:
                return [requirement_build_replay.submit(cfg, event, source_id, design, prepared,
                                                        hold_remaining=hold)]
            return [builds.submit_build(cfg, event, link, build, current_source=source_id, hold_remaining=hold)
                    for build in pinned]

        if joint:
            from . import requirement_joint_guard
            if "worker_lease" in row:
                requirement_joint_guard.reserve(row, cfg, joint_version, pinned)

        # Mobile submission is idempotent. Once smoke has settled, wait for the API
        # receipt without submitting any mobile case again. Re-read the archived
        # batches below even when the worker is resuming a previous smoke result.
        smoke = prior.get("smoke") if joint and prior.get("status") in {
            "joint_api_pending", "joint_api_blocked", "joint_api_finishing"} else None
        smoke = smoke or launch(True)
        receipt["smoke"] = smoke
        joint_problem = None
        if joint:
            receipt["joint_required"] = True
            receipt["joint_api"] = requirement_joint.dispatch(
                row, cfg, policy, joint_version, pinned, prior.get("joint_api"), design_source, design["result"])
            joint_problem = requirement_joint.gate(receipt["joint_api"], policy, joint_version)

        def stop_smoke():
            if joint_problem == "joint_api_pending":
                return {**receipt, "status": "joint_api_finishing", "mobile_status": "smoke_blocked"}
            return {**receipt, "status": "smoke_blocked"}

        if any(result["status"] == "smoke_blocked" for result in smoke):
            return stop_smoke()
        if any(result["status"] != "smoke_passed" for result in smoke):
            return {**receipt, "status": "smoke_pending" if all(
                result["status"] in {"smoke_pending", "smoke_running", "smoke_passed", "submitted"} for result in smoke
            ) else "smoke_preflight_blocked"}
        smoke_ids = _phase_ids(smoke, pinned, "smoke")
        if not smoke_ids:
            return stop_smoke()
        problem, _ = _read_phase(actor, owner, cfg["app_id"], receipt, "smoke")
        if problem == "smoke_blocked":
            return stop_smoke()
        if problem:
            return {**receipt, "status": problem}
        if joint_problem:
            return {**receipt, "status": joint_problem}
        if not specified:
            if frozen and receipt["planning_version_ids"] and receipt["planning_version_ids"] != version_ids:
                return {**receipt, "status": "stage_changed"}
            node_status = _finish_node(cfg, story, "测试冒烟", smoke_node, fetch, headers)
            if node_status != "completed":
                return {**receipt, "status": node_status}
        if joint:
            with requirement_joint_guard.approved(row["id"]):
                remaining = launch(False)
        else:
            remaining = launch(False)
        receipt["remaining"] = remaining
        if not all(result.get("batches") for result in remaining):
            return {**receipt, "status": "remaining_pending"}
        regression_ids = _phase_ids(remaining, pinned, "remaining")
        if not regression_ids or not regression_ids.isdisjoint(smoke_ids):
            return {**receipt, "status": "regression_unverified"}
        problem, batches = _read_phase(actor, owner, cfg["app_id"], receipt, "remaining")
        if problem:
            return {**receipt, "status": problem}
        if selection and selection.get("issue"):
            from .requirement_defect_retest import close_verified
            problem, smoke_batches = _read_phase(actor, owner, cfg["app_id"], receipt, "smoke")
            if problem:
                return {**receipt, "status": problem}
            closure = close_verified(actor, cfg, item, policy, pinned[0], sequence,
                                     selection["issue"], [*smoke_batches, *batches], headers)
            return {**receipt, **closure}
        return {**receipt, "status": "completed"}


def _tick_material_refresh(row, rules, policy, lease, project_policies=None):
    from . import requirement_version_case_design

    prior = json.loads(row["result"])
    refresh = prior["material_refresh"]
    try:
        candidates = [rule for rule in rules if rule.get("mode") == "development_design"]
        if len(candidates) != 1:
            raise ValueError("command_project_scope_unconfigured")
        cfg, = candidates
        actor = actor_from_trusted_username(cfg["username"])
        if actor.get("user_id") != row["owner"] or not designs.authorized(row["owner"], cfg["username"]):
            raise ValueError("command_project_scope_unconfigured")
        with actor_context(actor):
            if refresh.get("repair_draft"):
                require_ui_actor(actor, permission="ui.execute", app_id=cfg["app_id"])
                policy = requirement_version_case_design.version_case_policy(
                    project_policies or {}, cfg["app_id"], row["story"], prior["selection"]["planning_version_id"])
            result = requirement_version_case_design.refresh_materials(row, cfg, policy, refresh["id"])
    except (ValueError, PermissionError, RuntimeError, OSError, ImportError, KeyError, TypeError) as exc:
        reason = str(exc)
        if not reason.isascii() or not reason.replace("_", "").isalnum() or len(reason) > 80:
            reason = type(exc).__name__
        result = dict(status="blocked", reason=reason)
    updated = int(time.time())
    queued = result["status"] == "queued"
    prior["material_refresh"] = {**refresh, **result, "updated_at": updated}
    with designs._db() as db:
        db.execute("UPDATE requirement_commands SET result=?,due=? WHERE id=? AND due=?",
                   (json.dumps(prior, ensure_ascii=False), updated + 60 if queued else TERMINAL_DUE,
                    row["id"], lease))


def _advance_lifecycle(row, rules, policy, prior):
    """Run and report against the exact design approved by the original command."""
    if problem := environment.qa_blocker(prior):
        return problem
    version = prior["selection"]["planning_version_id"]
    execution = prior.get("lifecycle_execution") or {}
    if execution.get("status") == "regression_unverified":
        return {"status": "lifecycle_blocked", "lifecycle_status": "regression_unverified"}
    if execution.get("status") not in {"completed", "regression_failed", "smoke_blocked", "joint_api_failed"}:
        seed = {**execution, **{key: prior[key] for key in
                 ("design", "agiletc_url", "material_revision", "prd_review_revision")},
                "design_material_source": "verified_prd", "lifecycle_design": True, "lifecycle_version": version}
        seed.setdefault('test_environment', 'qa')
        if prior.get("joint_required"):
            seed["joint_required"] = True
            if "_joint_reservation" in prior:
                seed["_joint_reservation"] = prior["_joint_reservation"]
        scoped = {**dict(row), "intent": "run_tests", "result": json.dumps(seed, ensure_ascii=False)}
        result = advance(scoped, rules, policy)
        execution = {**execution, **result}
        return {"status": "lifecycle_blocked" if result["status"] == "regression_unverified" else "lifecycle_pending",
                "lifecycle_status": result["status"],
                "lifecycle_execution": execution, **{key: result[key] for key in ("builds", "smoke", "remaining", "joint_api")
                                                     if key in result}}

    candidates = [cfg for cfg in rules if cfg.get("mode") == "qa_build_smoke"]
    if len(candidates) != 1:
        return {"status": "lifecycle_pending", "lifecycle_status": "command_project_scope_unconfigured"}
    cfg, = candidates
    actor = actor_from_trusted_username(cfg["username"])
    if actor.get("user_id") != row["owner"] or not designs.authorized(row["owner"], cfg["username"]):
        raise PermissionError()
    report_prior = {**prior, "selection": {"planning_version_id": version,
                                         "finish_qa": execution["status"] == "completed"}}
    scoped = {**dict(row), "result": json.dumps(report_prior, ensure_ascii=False)}
    with actor_context(actor):
        result = _advance_qa_report(scoped, cfg, actor, policy,
                                    execution_receipt={**execution, "app_id": cfg["app_id"]})
    stage = result.pop("status")
    if result.get("evidence_changed"):
        return {**result, "status": "lifecycle_blocked", "lifecycle_status": stage}
    failed = execution["status"] != "completed"
    return {**result, "status": "qa_completed" if stage == "qa_completed" else
            "lifecycle_blocked" if failed else "lifecycle_pending",
            "lifecycle_status": execution["status"] if failed else stage}


def checkpoint_delivery(row, evidence, checkpoint):
    """Persist the approved draft before any editor write, fenced by the current worker lease."""
    saved = dict(json.loads(row["result"]), **evidence, delivery_checkpoint=checkpoint)
    serialized = json.dumps(saved, ensure_ascii=False)
    with designs._db() as db:
        if not db.execute("""UPDATE requirement_commands SET result=?
                WHERE id=? AND owner=? AND story=? AND intent='design_cases' AND due=? AND result=?""",
                (serialized, row["id"], row["owner"], row["story"], row["worker_lease"], row["result"])).rowcount:
            raise ValueError("design_inputs_changed")
    row["result"] = serialized


def _try_version_design_lock(row):
    """Serialize all versions and owners targeting one Feishu story on this host."""
    import fcntl

    # Keep the inode stable across workers. Closing the descriptor releases the lock.
    path = _version_design_lock_path(row)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    except BaseException:
        os.close(fd)
        raise
    return fd


def tick():
    policy_path = os.getenv("MIDSCENE_REQUIREMENT_COMMAND_POLICY")
    source_path = os.getenv("MIDSCENE_FEISHU_REQUIREMENT_CONFIG")
    if not policy_path or not source_path:
        return
    policies = json.loads(Path(policy_path).read_text())
    configs = json.loads(Path(source_path).read_text())
    configs = configs if isinstance(configs, list) else [configs]
    for cfg in configs:
        _config(cfg)
    now = int(time.time())
    lock = None
    try:
        with designs._db() as db:
            _schema(db)
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT * FROM requirement_commands WHERE due<=? ORDER BY due", (now,)):
                if (row["intent"] == "design_cases"
                        and (json.loads(row["result"]).get("selection") or {}).get("version_case_design")):
                    lock = _try_version_design_lock(row)
                    if lock is None:
                        continue
                if not db.execute("UPDATE requirement_commands SET due=? WHERE id=? AND due=?",
                                  (now + 600, row["id"], row["due"])).rowcount:
                    return
                break
            else:
                return
        # The model lock ends before writeback. Keep this one through the final receipt.
        with progress.track(row, now + 600):
            _tick_claimed(dict(row, worker_lease=now + 600), now, configs, policies)
    finally:
        if lock is not None:
            os.close(lock)


def _tick_claimed(row, now, configs, policies):
    project_key, app_id = json.loads(row["config_key"])
    rules = [cfg for cfg in configs if (cfg["project_key"], cfg["app_id"], cfg["user_id"])
             == (project_key, app_id, row["owner"])]
    project_policies = policies.get(project_key, {})
    policy = project_policies.get(row["story"])
    prior_receipt = json.loads(row["result"])
    delivery_denied = False
    if (prior_receipt.get("material_refresh") or {}).get("status") == "queued":
        _tick_material_refresh(row, rules, policy or {}, now + 600, project_policies)
        return
    try:
        selection = prior_receipt.get("selection") or {}
        if not isinstance(selection, dict):
            selection = {}
        if selection.get("version_case_design"):
            from .requirement_version_case_design import version_case_policy

            policy = version_case_policy(project_policies, app_id, row["story"], selection["planning_version_id"])
        execution = prior_receipt.get('full_lifecycle') or row['intent'] in environment.EXECUTION_INTENTS
        problem = environment.qa_blocker(prior_receipt) if execution else None
        if problem:
            result = problem
        elif row["intent"] == "run_tests" and selection.get("auto_smoke_node"):
            from . import requirement_auto_smoke as auto
            cfg = auto.matched_rule(rules, row["owner"], project_key, app_id)
            actor = actor_from_trusted_username(cfg['username'])
            if actor.get('user_id') != row['owner'] or not designs.authorized(row['owner'], cfg['username']):
                raise PermissionError()
            with actor_context(actor):
                try:
                    result = auto.check(cfg, row['story'], prior_receipt, actor, _story)
                except (sqlite3.Error, designs.Missing, AttributeError):
                    result = dict(status='auto_smoke_unverified')
        elif prior_receipt.get("full_lifecycle") and prior_receipt.get("review_node") == "completed":
            result = _advance_lifecycle(row, rules, policy or {}, prior_receipt)
        else:
            result = advance(row, rules, policy or {}) if policy or selection.get("version_case_design") else {
                "status": "command_story_policy_unconfigured"}
            if prior_receipt.get("full_lifecycle") and result["status"] == "completed":
                if result.get("review_node") == "completed":
                    result.update(status="lifecycle_pending", lifecycle_status="awaiting_smoke_node")
                else:
                    result.update(status="case_review_blocked", reason="agiletc_review_content_unverified")
    except (ValueError, PermissionError, RuntimeError, OSError, ImportError, KeyError, TypeError) as exc:
        error = str(exc)
        safe_code = error if len(error) <= 80 and error.isascii() and error.replace("_", "").isalnum() else type(exc).__name__
        result = {"status": "command_blocked", "reason": safe_code}
        delivery_denied = isinstance(exc, PermissionError) and bool(json.loads(row["result"]).get("delivery_checkpoint"))
    completed = {"test_environment_unconfirmed", "test_environment_mismatch",
                 "completed", "joint_api_failed", "defect_closed", "smoke_blocked", "regression_failed", "regression_unverified", "stage_changed", "lifecycle_blocked",
                 "figma_design_synced", "draft_writeback_conflict", "version_design_scope_changed"} | qa_report.TERMINAL | API_TERMINAL
    if row['intent'] == 'run_tests' and selection.get('auto_smoke_node'):
        if result.get('status') == 'command_blocked':
            result = dict(status='auto_smoke_unverified')
        completed.add(result['status'])
    if result.get("reason") == "description_changed" and policy and policy.get("description_design") is True:
        result = {"status": "description_changed"}
    if delivery_denied:
        completed.add("command_blocked")
    if prior_receipt.get("delivery_checkpoint"):
        completed.update({"design_inputs_changed", "agiletc_scope_mismatch", "agiletc_binding_ambiguous"})
    if prior_receipt.get("design_only_recovery") and result.get("status") == "design_inputs_changed":
        completed.add("design_inputs_changed")
    # Paused desktop reviews must not redownload the full PRD or start a new
    # generation on every poll. An explicit confirmation requeues this row.
    if (row["intent"] == "design_cases" and policy and policy.get("design_target") == "desktop_client"
            and policy.get("manual_design_approval") is True and policy.get("design_story") == row["story"]
            and policy.get("planning_version_id") == selection.get("planning_version_id")
            and selection.get("version_case_design") is True):
        completed.update({"prd_only_design_ready", "prd_design_coverage_pending", "design_failed",
                          "command_blocked", "design_inputs_changed"})
    if (prior_receipt.get('daily_design_node') and not prior_receipt.get('delivery_checkpoint')
            and not prior_receipt.get('prd_sync_approved_revision') and not prior_receipt.get('design_gap_approval')):
        completed.update({'case_review_blocked', 'case_review_node_unverified', 'case_review_owner_unverified',
                          'prd_only_design_ready', 'prd_design_coverage_pending', 'design_failed',
                          'design_inputs_changed', 'command_blocked', 'case_sync_target_missing'})
    if prior_receipt.get('design_gap_check'):
        completed.add(result['status'])
    if result.get('design_gap_revision') or (prior_receipt.get('design_gap_approval') and
            result.get('status') in {'design_inputs_changed','prd_design_coverage_pending','command_blocked'}):
        completed.add(result['status'])
    # An approved delivery that lost its acknowledgement may still need a read-only reconciliation.
    if not delivery_denied and json.loads(row["result"]).get("delivery_checkpoint"):
        completed.discard("command_blocked")
    waiting = {"joint_api_blocked", "awaiting_figma", "awaiting_design_confirmation", "prd_only_design_synced", "prd_design_coverage_pending",
               "case_sync_target_missing", "design_waiting_node", "prd_sync_waiting_node", "prd_only_design_ready", "agiletc_creation_pending"}
    delay = 300 if result.get("lifecycle_status", result["status"]) in waiting or result["status"].startswith(("case_review_", "defect_")) else 60
    with designs._db() as db:
        db.execute("BEGIN IMMEDIATE")
        latest = db.execute("SELECT result FROM requirement_commands WHERE id=? AND due=?",
                            (row["id"], now + 600)).fetchone()
        if latest is None:
            return
        prior = json.loads(latest["result"])
        started = json.loads(row["result"])
        received = prior.get("prd_only_revision") != started.get("prd_only_revision")
        if received and result.get("confirmation_revision") == prior.get("prd_only_revision"):
            delay = 0
        sync_received = prior.get("prd_sync_approved_revision") != started.get("prd_sync_approved_revision")
        if sync_received and result.get("prd_sync_confirmation_revision") == prior.get("prd_sync_approved_revision"):
            result["status"] = "prd_only_sync_queued"
            delay = 0
        if prior.get("coverage_review") != started.get("coverage_review"):
            if result["status"] == "prd_design_coverage_pending":
                result["status"] = "prd_design_rechecking"
            delay = 0
        retry = result["status"] not in completed | {"description_changed", "design_case_link_changed"}
        if result.get('status') != 'prd_design_rechecking':
            prior.pop('design_gap_revision', None)
        if prior_receipt.get('design_gap_check'):
            prior['saved_gaps_checked'] = prior.pop('design_gap_check', None)
        if prior_receipt.get('design_gap_approval') and result['status'] in (
                'design_inputs_changed', 'prd_design_coverage_pending', 'awaiting_materials', 'awaiting_design_confirmation'):
            prior['previous_gap_approval'] = prior.pop('design_gap_approval')
        if prior.get('design_material_source') == 'feishu_title' and not prior.get('prd_only_revision'):
            prior.pop('design_material_source', None)
        # Confirmation prompts apply to the current draft only.
        for key in ("reason", "materials", "confirmation_revision", "prd_sync_confirmation_revision", "review_option",
                    "figma_candidates", "section_design_pin"):
            prior.pop(key, None)
        if result["status"] not in {"prd_only_design_synced", "design_node_pending"} and not (
                prior.get("design_node_requested") or prior.get("design_material_source") == "feishu_description"):
            prior.pop("review_gaps", None)
        if (result["status"] in {"awaiting_design_confirmation", "design_inputs_changed", "awaiting_materials"}
                and row["intent"] == "design_cases" and not prior.get("delivery_checkpoint")):
            for key in ("design", "case_count", "agiletc_url", "material_revision", "prd_only_completed"):
                prior.pop(key, None)
        if prior.get("audit_before_sync") and result["status"] not in {"prd_design_rechecking", "prd_design_coverage_pending"}:
            for key in ("audit_before_sync", "coverage_review_findings", "material_references", "review_gaps"):
                prior.pop(key, None)
        if (result.get("status") in {"design_failed", "design_inputs_changed", "design_running",
                                     "awaiting_materials", "awaiting_design_confirmation",
                                     "prd_only_design_ready", "prd_design_coverage_pending"}
                or ("design" in result and result["design"] != prior.get("design"))):
            prior.pop("manual_audit", None)
            prior.pop("design_sync_coverage", None)
            prior.pop("design_sync_audit", None)
        if result.get("design_node") == "completed" and result.get("agiletc_url"):
            prior.pop("delivery_checkpoint", None)
        if result.get("builds") and result.get("joint_api"):
            prior.pop("_joint_reservation", None)
        updated = int(time.time())
        db.execute("UPDATE requirement_commands SET result=?,due=? WHERE id=? AND due=?", (
            json.dumps({**prior, **result, "updated_at": updated}, ensure_ascii=False),
            updated + delay if retry else TERMINAL_DUE, row["id"], now + 600))
        if row["intent"] == "design_cases":
            progress.outcome(db, row["id"], result, updated, retry)
    # Project only committed receipts. Index failure must not resubmit a completed Feishu action.
    if (result.get("review_node") == "completed" or result.get("status") == "qa_completed"):
        try:
            from . import delivery_knowledge
            delivery_knowledge.capture_command(row["owner"], row["id"])
        except Exception:
            print("DELIVERY_KNOWLEDGE index_pending", flush=True)
