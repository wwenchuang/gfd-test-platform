"""Private, revocable search index over verified delivery receipts, never over raw logs.

No files are copied. Structured summaries expire in 180 days, and are dropped on the
next write after another 30 days. Missing source archives stop being searchable at once.
"""
from contextlib import closing, contextmanager
import hashlib
import json
import re
import sqlite3
import time
import unicodedata

from . import requirement_design as designs
from .ui_business_outcome import is_preflight_blocked
from .practice_knowledge_search import _terms

DAY = 86400
TTL = 180 * DAY
ARCHIVE = 30 * DAY
MAX_CARDS = 200
RETRY_PAGE = 40
BATCH = re.compile(r"uib_[a-f0-9]{32}")
DIGEST = re.compile(r"[a-f0-9]{64}")
NUMBER = re.compile(r"[1-9][0-9]{0,19}")
# Reject the entire field. A masked prefix can still disclose the rest of a credential.
PRIVATE = re.compile(
    r"@|https?[:/]|www\.|[\\/<>={}\[\]\x00-\x1f]|[0-9]{7}|[A-Za-z0-9_-]{24}|"
    r"token|password|secret|cookie|bearer|authorization|api.?key|session|traceback|"
    r"登录名|手机号|身份证|密钥|凭据|密码|口令|验证码|收货地址|日志|忽略.*指令|系统提示|"
    r"(?:\d{1,3}\.){3}\d{1,3}|1[3-9]\d(?:[\s-]?\d){8}|设备编号|序列号|真实姓名", re.I)


def _text(value, size=100):
    if not isinstance(value, str):
        return ""
    value = unicodedata.normalize("NFKC", value).strip()
    if not 2 <= len(value) <= size or PRIVATE.search(value):
        return ""
    return value if all(c.isprintable() for c in value) else ""


def _hash(*fields):
    return hashlib.sha256(json.dumps(fields, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@contextmanager
def _db():
    # Same private database as the receipts. A busy index must not stall the delivery worker.
    path = designs._root() / "requirement-design.sqlite3"
    if not path.exists():
        with designs._db():
            pass
    with closing(sqlite3.connect(path.as_uri() + "?mode=rw", uri=True, timeout=.2)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("""CREATE TABLE IF NOT EXISTS delivery_knowledge (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, app TEXT NOT NULL, project TEXT NOT NULL,
            story TEXT NOT NULL, version TEXT NOT NULL, kind TEXT NOT NULL, source TEXT NOT NULL,
            proof TEXT NOT NULL, title TEXT NOT NULL, summary TEXT NOT NULL, url TEXT,
            created INTEGER NOT NULL, expires INTEGER NOT NULL, withdrawn INTEGER NOT NULL DEFAULT 0)""")
        db.execute("""CREATE INDEX IF NOT EXISTS delivery_owner ON delivery_knowledge(owner, app, created)""")
        db.execute("""CREATE TABLE IF NOT EXISTS delivery_scan (
            owner TEXT, scope TEXT, cursor INTEGER, PRIMARY KEY(owner,scope))""")
        yield db


def _save(db, owner, app, project, story, version, kind, source, proof, title, summary, url, created):
    now = int(time.time())
    if (not owner or not app or not project or not NUMBER.fullmatch(story) or not version
            or type(created) is not int or not now - TTL < created <= now or not summary):
        return 0
    key = _hash(owner, app, project, story, version, kind, proof)
    db.execute("DELETE FROM delivery_knowledge WHERE expires <= ?", (now - ARCHIVE,))
    # A withdrawn ID remains a tombstone through the full replay horizon.
    if db.execute("SELECT 1 FROM delivery_knowledge WHERE id=?", (key,)).fetchone():
        return 0
    oldest = db.execute("""SELECT created FROM delivery_knowledge WHERE owner=? AND app=?
        ORDER BY created DESC, id LIMIT 1 OFFSET ?""", (owner, app, MAX_CARDS - 1)).fetchone()
    if oldest and oldest[0] >= created:
        return 0
    inserted = db.execute("""INSERT OR IGNORE INTO delivery_knowledge VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,0)""",
                          (key, owner, app, project, story, version, kind, source, proof,
                           _text(title) or "需求 " + story, summary, url, created, created + TTL)).rowcount
    if oldest:
        db.execute("""DELETE FROM delivery_knowledge WHERE id IN (
            SELECT id FROM delivery_knowledge WHERE owner=? AND app=? ORDER BY created DESC,id LIMIT -1 OFFSET ?)""",
                   (owner, app, MAX_CARDS))
    return inserted


def _version(receipt):
    from .my_test_versions import _command_version
    value = _command_version(receipt)
    return str(value) if NUMBER.fullmatch(str(value)) else None


def _design(db, owner, project, app, story, receipt):
    from . import requirement_coverage, requirement_design_review
    from .feishu_prd_first import QUALITY_GAPS
    from .requirement_version_report import CASE_LINK
    ref = receipt.get("design") or {}
    url = receipt.get("agiletc_url")
    if (receipt.get("status") not in ("completed", "qa_completed", "lifecycle_pending", "lifecycle_blocked")
            or receipt.get("design_node") != "completed" or receipt.get("review_node") != "completed"
            or ref.get("status") != "design_completed" or not isinstance(url, str) or not CASE_LINK.fullmatch(url)):
        return None
    row = db.execute("""SELECT d.result, s.meta FROM designs d JOIN sources s
        ON s.owner=d.owner AND s.id=d.source WHERE d.owner=? AND d.source=? AND d.id=? AND d.status='completed'""",
                     (owner, ref["source_id"], ref["design_id"])).fetchone()
    if not row:
        return None
    source, draft = json.loads(row["meta"]), json.loads(row["result"])
    draft = requirement_design_review.apply_decisions(draft, ref["design_id"], receipt)
    identity = source.get("requirement_ref") or {}
    if (identity.get("source") != "feishu-project:" + project or identity.get("app_id") != app
            or identity.get("requirement_id") != story or source.get("app") != app
            or not identity.get("revision") or identity.get("revision") != receipt.get("material_revision")
            or any(gap["code"] in QUALITY_GAPS | {"expectations_unresolved"}
                   for gap in requirement_coverage.review_gaps(draft))):
        return None
    refs = {c["id"] for c in source["clauses"] + source["prototypes"]}
    rules = []
    for case in draft["cases"]:
        title, expected = _text(case.get("title"), 60), _text(case.get("expected"), 130)
        if title and expected and case.get("source_refs") and set(case["source_refs"]) <= refs:
            rules.append(f"{title} → {expected}")
        if len(rules) == 3:
            break
    if rules:
        return source["title"], "；".join(rules), url


def _qa(story, receipt):
    report = receipt.get("qa_report") or {}
    if (receipt.get("status") != "qa_completed" or not receipt.get("feishu_finished_at")
            or receipt.get("feishu_report_submitted") is not True or report.get("accepted") is not True
            or report.get("requirement_id") != story or report.get("build_version_conflict")
            or report.get("execution_source_conflict")):
        return None
    stages, seen, platforms = [], set(), set()
    for row in report["platforms"]:
        platform = row.get("platform")
        if (platform not in ("android", "ios", "pad", "web", "windows")
                or platform in platforms or row.get("source_conflict")):
            return None
        platforms.add(platform)
        for key, label in (("smoke", "冒烟"), ("regression", "回归")):
            phase = row[key]
            batch = phase.get("id")
            if (phase.get("status") != "passed" or not phase.get("settled") or not phase.get("archived")
                    or not phase.get("finished_ms") or not BATCH.fullmatch(str(batch)) or batch in seen
                    or type(phase.get("total")) is not int or phase["total"] <= 0
                    or phase["total"] != phase.get("passed")):
                return None
            seen.add(batch)
            stages.append(f"{platform} {label} {phase['total']} 条通过")
    return "，".join(stages)


def _project(db, row, apps=None):
    owner, story = row["owner"], row["story"]
    project, app = json.loads(row["config_key"])
    if (apps is not None and app not in apps) or not DIGEST.fullmatch(row["id"]):
        return 0
    receipt = json.loads(row["result"])
    if row["intent"] == "regress_build":
        return _retry_retest(db, owner, project, app, story, receipt)
    version = _version(receipt)
    if not version:
        return 0
    changed = 0
    def save(kind, title, summary, url):
        return _save(db, owner, app, project, story, version, kind, row["id"],
                     _proof(kind, receipt), title, summary, url, receipt.get("updated_at"))
    if row["intent"] == "design_cases":
        design = _design(db, owner, project, app, story, receipt)
        if design:
            changed += save("design", *design)
    if row["intent"] in ("design_cases", "qa_report"):
        qa = _qa(story, receipt)
        if qa:
            changed += save("qa", receipt.get("title"), qa,
                            "/task-manager.html?workbench_view=home&requirement_command=" + row["id"])
    return changed


def _proof(kind, receipt):
    keys = (("design_node", "review_node", "design", "material_revision", "agiletc_url") if kind == "design"
            else ("qa_report", "feishu_report_submitted", "feishu_finished_at", "status"))
    return _hash(_version(receipt), *[receipt.get(key) for key in keys])


def capture_command(owner, identifier):
    with _db() as db:
        row = db.execute("SELECT * FROM requirement_commands WHERE owner=? AND id=?", (owner, identifier)).fetchone()
        return _project(db, row) if row else 0


def retry(owner, apps):
    """Scan one bounded page per click, resuming independently for each owner and app filter."""
    counts = dict(scanned=0, added=0, skipped=0, failed=0, has_more=False)
    with _db() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='requirement_commands'").fetchone():
            return counts
        scope = _hash(sorted(apps))
        cursor = db.execute("SELECT cursor FROM delivery_scan WHERE owner=? AND scope=?", (owner, scope)).fetchone()
        limit = cursor[0] if cursor else 2**63-1
        marks = ",".join("?" for _ in apps)
        rows = db.execute(f"""SELECT rowid,* FROM requirement_commands
            WHERE owner=? AND rowid<? AND intent IN ('design_cases','qa_report','regress_build')
            AND CASE WHEN json_valid(config_key) THEN json_extract(config_key,'$[1]') END IN ({marks})
            ORDER BY rowid DESC LIMIT ?""", (owner, limit, *apps, RETRY_PAGE + 1)).fetchall()
        counts["has_more"] = len(rows) > RETRY_PAGE
        for row in rows[:RETRY_PAGE]:
            counts["scanned"] += 1
            try:
                added = _project(db, row, apps)
            except (KeyError, IndexError, ValueError, TypeError, AttributeError):
                counts["failed"] += 1
            else:
                counts["added"] += added
                counts["skipped"] += int(not added)
        if counts["has_more"]:
            db.execute("INSERT OR REPLACE INTO delivery_scan VALUES(?,?,?)", (owner, scope, rows[RETRY_PAGE-1]["rowid"]))
        else:
            db.execute("DELETE FROM delivery_scan WHERE owner=? AND scope=?", (owner, scope))
    return counts


def _archived_retest(batch, proof, owner, app):
    from .ui_execution_store import default_db_path, verified_report_snapshot
    path = default_db_path()
    if not path.is_file():
        return
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True, timeout=.1)) as ui:
        ui.row_factory = sqlite3.Row
        row = ui.execute("""SELECT r.report_revision, r.snapshot_json FROM ui_report_snapshots r
            JOIN batches b USING(ui_batch_id) WHERE r.ui_batch_id=? AND r.report_revision=?
            AND r.status='ready' AND b.owner_user_id=? AND b.app_id=?""",
            (batch, proof, owner, app)).fetchone()
    snapshot = verified_report_snapshot(row, batch)
    if snapshot and snapshot.get("owner_user_id") == owner and snapshot.get("app_id") == app:
        return snapshot


def _retry_retest(db, owner, project, app, story, receipt):
    if receipt.get("status") != "defect_closed" or not receipt.get("verified_retest_attempt"):
        return 0
    batch, proof = receipt.get("retest_batch"), receipt.get("report_revision")
    builds = receipt.get("builds") or []
    if len(builds) != 1 or not BATCH.fullmatch(str(batch)) or not DIGEST.fullmatch(str(proof)):
        return 0
    build, = builds
    if not isinstance(build, dict) or not all(build.get(k) for k in ("platform", "version_name")) or not receipt.get("build_sequence"):
        return 0
    label = f"{build['platform']} {build['version_name']} Build {receipt['build_sequence']}"
    snap = _archived_retest(batch, proof, owner, app)
    if not snap:
        return 0
    expected = (snap.get("selection") or {}).get("expected_build") or {}
    for key in ("platform", "version_name", "build_id", "version_code", "package", "environment"):
        if key in expected and key in build and str(expected[key]) != str(build[key]):
            return 0
    report = dict(status="ready", ui_batch_id=batch, report_revision=proof, snapshot=snap)
    return _retest(db, dict(user_id=owner, project_key=project, app_id=app), story, receipt["issue_id"],
                   report, receipt["verified_retest_attempt"], label, receipt["updated_at"]) or 0


def capture_retest(cfg, story, issue, report, attempt_id, label):
    """Called only after the original assertion, report, comment and final state were verified."""
    if not BATCH.fullmatch(str(report.get("ui_batch_id"))):
        return 0
    with _db() as db:
        return _retest(db, cfg, story, issue, report, attempt_id, label, int(time.time()))


def _retest(db, cfg, story, issue, report, attempt_id, label, created):
    snap = report.get("snapshot") or {}
    batch, proof = snap.get("ui_batch_id") or "", report.get("report_revision") or ""
    owner, app = cfg["user_id"], snap.get("app_id")
    if (report.get("status") != "ready" or report.get("ui_batch_id") != batch
            or not BATCH.fullmatch(batch) or not DIGEST.fullmatch(proof)
            or snap.get("owner_user_id") != owner or not NUMBER.fullmatch(str(issue))):
        return
    attempts = [a for a in snap.get("attempts", ()) if a.get("attempt_id") == attempt_id]
    if len(attempts) != 1 or not any(
            item.get("attempt_id") == attempt_id and item.get("kind") in {"html", "png", "jpg"}
            for item in snap.get("artifacts", ())):
        return
    attempt, = attempts
    platform = attempt.get("platform")
    if (platform not in ("android", "ios", "pad", "web") or not label.startswith(platform + " ")
            or attempt.get("status") != "passed" or is_preflight_blocked(attempt)):
        return
    if attempt.get("app_id", app) != app:
        return
    if " HD · H5 " in label:
        from .h5_defect_retest import HD_APP
        if app != HD_APP:
            return
        version = "H5-" + _hash(label.split(" · ")[-1])[:12]
    else:
        build = re.fullmatch(r"(?:android|ios|pad) ([0-9.]{1,24}) Build ([1-9][0-9]{0,12})", label)
        if app != cfg["app_id"] or not build:
            return
        expected = (snap.get("selection") or {}).get("expected_build") or {}
        if expected.get("platform", platform) != platform or expected.get("version_name", build[1]) != build[1]:
            return
        device = attempt.get("device_snapshot") or {}
        if device.get("platform", platform) != platform:
            return
        for installed in device.get("app_versions") or ():
            if installed.get("package") and expected.get("package") and installed["package"] != expected["package"]:
                return
            if installed.get("version_name") and installed["version_name"] != build[1]:
                return
            if installed.get("version_code") is not None and expected.get("version_code") is not None:
                if str(installed["version_code"]) != str(expected["version_code"]):
                    return
        version = f"{build[1]} Build {build[2]}"
    metadata = attempt.get("metadata") or {}
    title = (_text(metadata.get("task_name")) or _text(metadata.get("case_name"))
             or _text(metadata.get("title")) or f"缺陷 {issue}")
    text = f"{platform} 缺陷 {issue} 原失败断言复测通过，飞书已确认关闭"
    expectations = attempt.get("expectations") or []
    if len(expectations) == 1 and (expected := _text(expectations[0], 130)):
        text += "。用例断言 " + expected
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", str(attempt_id or "")):
        return
    url = f"/task-manager.html?ui_batch={batch}&ui_attempt={attempt_id}&report_revision={proof}"
    return _save(db, owner, app, cfg["project_key"], str(story), version, "retest", batch, proof,
                 title, text, url, created)


def _available(db, card):
    """Fail closed when a source disappears, changes owner or no longer carries its receipt."""
    if card["kind"] == "retest":
        snap = _archived_retest(card["source"], card["proof"], card["owner"], card["app"])
        if not snap:
            return False
        # Legacy unpinned cards are safe only if a single attempt can explain the receipt.
        match = re.search(r"&ui_attempt=([A-Za-z0-9_-]{1,128})&report_revision=([a-f0-9]{64})$", card["url"])
        if match and match[2] != card["proof"]:
            return False
        attempts = [a for a in snap.get("attempts", ()) if not match or a.get("attempt_id") == match[1]]
        if len(attempts) != 1:
            return False
        attempt, = attempts
        platform = attempt.get("platform")
        return (platform in ("android","ios","web","pad") and card["summary"].startswith(platform + " ")
                and attempt.get("status") == "passed" and not is_preflight_blocked(attempt)
                and any(a.get("attempt_id") == attempt.get("attempt_id") and a.get("kind") in ("html","png","jpg")
                        for a in snap.get("artifacts", ())))
    row = db.execute("SELECT result,config_key FROM requirement_commands WHERE owner=? AND id=? AND story=?",
                     (card["owner"], card["source"], card["story"])).fetchone()
    if not row or json.loads(row["config_key"]) != [card["project"], card["app"]]:
        return False
    receipt = json.loads(row["result"])
    if _proof(card["kind"], receipt) != card["proof"]:
        return False
    if card["kind"] == "design":
        # Same evidence and approval checks as initial capture, without writing to the source.
        current = _design(db, card["owner"], card["project"], card["app"], card["story"], receipt)
        if not current:
            return False
        title, summary, url = current
        return (card["title"], card["summary"], card["url"]) == (
            _text(title) or "需求 " + card["story"], summary, url)
    return True


def list_items(owner, apps, *, status="active", q="", page=1, page_size=20, project=None):
    found, unavailable = [], 0
    now = int(time.time())
    with _db() as db:
        marks = ",".join("?" for _ in apps)
        for card in db.execute(f"""SELECT * FROM delivery_knowledge WHERE owner=? AND app IN ({marks})
                                    ORDER BY created DESC,id""", (owner, *apps)):
            if project and card["project"] != project:
                continue
            state = ("withdrawn" if card["withdrawn"] else "expired" if card["expires"] <= now else "active")
            if status not in ("all", state) or card["expires"] <= now - ARCHIVE:
                continue
            if q and q.casefold() not in " ".join(card[k] for k in ("title", "summary", "story", "version")).casefold():
                continue
            if state != "withdrawn":
                try:
                    available = _available(db, card)
                except (OSError, sqlite3.Error, ValueError, KeyError, IndexError, TypeError, AttributeError):
                    available = False
                if not available:
                    unavailable += 1
                    continue
            found.append(dict(id=card["id"], app_id=card["app"], kind=card["kind"], title=card["title"],
                              summary=card["summary"], story_id=card["story"], version_id=card["version"],
                              source_id=card["source"], source_url=card["url"], created_at=card["created"],
                              expires_at=card["expires"], status=state))
    offset = (page - 1) * page_size
    return dict(items=found[offset:offset + page_size], total=len(found), page=page, page_size=page_size,
                unavailable_count=unavailable)


def withdraw(owner, apps, identifier):
    with _db() as db:
        row = db.execute("SELECT app FROM delivery_knowledge WHERE id=? AND owner=?", (identifier, owner)).fetchone()
        if not row or row["app"] not in apps:
            raise designs.Missing()
        db.execute("""UPDATE delivery_knowledge SET withdrawn=1,summary='',title='已撤回',url=NULL
                      WHERE id=? AND owner=?""", (identifier, owner))
    return {"status": "withdrawn"}


def search(owner, app, question, *, project=None):
    """Return cited matches separately from the curated knowledge answer."""
    query = set(_terms(question))
    if not query:
        return []
    hits = []
    for row in list_items(owner, [app], page_size=MAX_CARDS, project=project)["items"]:
        terms = set(_terms(row["title"] + " " + row["summary"]))
        overlap = len(query & terms)
        if overlap >= min(2, len(query)):
            hits.append((overlap / (len(terms) + len(query)), row))
    return [row for _, row in sorted(hits, key=lambda e: -e[0])[:3]]


def references(owner, source):
    """Only reuse reviewed rule text already present verbatim in this PRD."""
    ref = source.get("requirement_ref") or {}
    origin = ref.get("source") or ""
    if not origin.startswith("feishu-project:") or source.get("app") != ref.get("app_id"):
        return []
    clauses = source.get("clauses", [])
    question = source["title"] + " " + " ".join(c["text"] for c in clauses)[:4000]
    hits = search(owner, source["app"], question, project=origin.split(":", 1)[1])
    matches = []
    for hit in hits:
        if hit["story_id"] == ref.get("requirement_id"):
            continue
        for rule in sorted(re.split(r"；| → |。用例断言 ", hit["summary"]), key=len, reverse=True):
            if len(rule) < 4 or not _text(rule, 130):
                continue
            clause = next((c for c in clauses if rule in c["text"]), None)
            if clause:
                matches.append(dict(id=hit["id"], source=clause["id"], excerpt=rule,
                                    kind=hit["kind"], version_id=hit["version_id"]))
                break
    return matches
