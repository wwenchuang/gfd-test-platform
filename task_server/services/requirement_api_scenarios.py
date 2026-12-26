"""Verified scenario coverage for approved, read-only requirement API baselines."""
import hashlib
import json
import re
import unicodedata
from types import SimpleNamespace


KINDS = frozenset({"normal", "boundary", "negative", "permission", "state", "consistency", "idempotency", "recovery"})
_DESIGN = {"title", "source_ref", "kind", "precondition", "steps", "expected"}
_FIELDS = _DESIGN | {"id", "baseline_id", "assertion_path"}
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_SOURCE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]*")
_PATH = re.compile(r"\$(?:\.[A-Za-z_][A-Za-z0-9_-]*|\[(?:0|[1-9]\d{0,5})\]){1,64}", re.ASCII)
_METADATA = {"$.code", "$.success", "$.msg", "$.message", "$.status", "$.status_code"}
# Descriptions are reviewed text that may travel to Feishu. They must not
# contain credentials, links, personal data, markup or invisible characters.
_SENSITIVE = re.compile(
    r"https?\s*:|://|www\.|<[^<>]*>|@|\{\{|\}\}|\bBearer\s|authorization|(?:set[-_ ]?)?cookie\s*[:=]|"
    r"(?:(?:api[-_ ]?|access[-_ ]?)?key|passwd|password|secret|token|signature|密码|口令|验证码)\s*(?:[:=]|[为是]\s*[A-Za-z0-9_-])|"
    r"(?<![0-9])1[3-9][0-9]{9}(?![0-9])|(?<![0-9])[0-9]{17}[0-9x](?![0-9])", re.I)
_PRIVATE_FIELD = re.compile(r"authorization|cookie|password|passwd|token|secret|api[-_]?key|signature", re.I)


def _require(valid):
    if not valid:
        raise ValueError("api_scenarios_unverified")


def _text(value, limit):
    _require(isinstance(value, str) and 0 < len(value) <= limit and value == value.strip()
             and any(c.isalnum() for c in value)
             and all(c.isprintable() for c in value)
             and not _SENSITIVE.search(unicodedata.normalize("NFKC", value)))


class MissingBusinessOutcome(ValueError):
    """The scenario has transport metadata but no product assertion."""


# Reject only complete status-only results. Never infer an assertion schema
# from the wording of an observable business outcome.
_STATUS_ONLY = re.compile(
    r'(?:接口|请求)?(?:返回|响应体?中?)?'
    r'(?:成功|失败|正常|异常|'
    r'(?:http(?:/\d(?:\.\d)?)?(?:状态码)?|状态码|响应码|返回码|code|status_?code|success|message|msg)'
    r'(?:为|是|[:=]{1,2})?(?:\d{1,3}|true|false|ok|success|成功|失败)(?:ok)?)', re.I)


def validate_design_item(item):
    """An authored test scenario cannot nominate a route, account or execution baseline."""
    _require(isinstance(item, dict) and set(item) == _DESIGN)
    for key, limit in (("source_ref", 128), ("title", 120), ("precondition", 300), ("expected", 300)):
        _text(item[key], limit)
    _require(_SOURCE.fullmatch(item["source_ref"]) and isinstance(item["kind"], str) and item["kind"] in KINDS)
    _require(isinstance(item["steps"], list) and item["steps"])
    for step in item["steps"]:
        _text(step, 200)
    _require(re.sub(r"[。.!！\s]", "", item["expected"]) not in
             {"符合预期", "结果符合预期", "符合需求", "符合规则", "符合要求", "同上", "待确认", "待补充"})
    expected = re.sub(r'\s+', '', unicodedata.normalize("NFKC", item["expected"]))
    parts = [part for part in re.split(r'[,、;。!]+|\.$', expected) if part]
    if parts and all(_STATUS_ONLY.fullmatch(part) for part in parts):
        raise MissingBusinessOutcome("api_business_outcome_required")
    return dict(item, steps=list(item["steps"]))


def validate_scenarios(rule):
    """Validate the whole approved mapping, with no implicit targets or case quota."""
    _require(isinstance(rule, dict))
    ids, rows = rule.get("baseline_ids"), rule.get("scenarios")
    _require(isinstance(ids, list) and ids and isinstance(rows, list) and rows)
    _require(all(isinstance(key, str) and len(key) <= 128 and _IDENTIFIER.fullmatch(key) for key in ids)
             and len(set(ids)) == len(ids))
    seen, checks = set(), set()
    approved = []
    for row in rows:
        _require(isinstance(row, dict) and (set(row) == _FIELDS or
                 (set(row) == _FIELDS | {"requires_same_order"} and row["requires_same_order"] is True)))
        validate_design_item({k: row[k] for k in _DESIGN})
        for key, limit in (("id", 64), ("baseline_id", 128), ("assertion_path", 200)):
            _text(row[key], limit)
        path = row["assertion_path"]
        _require(_IDENTIFIER.fullmatch(row["id"]) and _PATH.fullmatch(path)
                 and path.lower() not in _METADATA and not _PRIVATE_FIELD.search(path))
        key = (row["baseline_id"], path)
        _require(row["id"] not in seen and key not in checks)
        seen.add(row["id"])
        checks.add(key)
        approved.append(dict(row, steps=list(row["steps"])))
    _require({baseline for baseline, _ in checks} == set(ids))
    return approved


def _digest(value):
    # Compare strict JSON values. Python's True == 1 must not validate a changed assertion.
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def freeze(assertions, rows):
    """Freeze enabled checks in executor order, without persisting raw assertion values."""
    specs = []
    for check in assertions:
        if not check.enabled:
            continue
        path = getattr(check, "path", None)
        name = getattr(check, "name", None)
        # A dynamic operand cannot be compared with its reviewed value after rendering.
        _require("{{" not in json.dumps([path, check.expected]) and "***" not in json.dumps(check.expected))
        specs.append(dict(type=check.type, operator=check.operator, path=path, name=name,
                          expected_sha256=_digest(check.expected)))
    assertion_indices(specs, rows)
    return specs


def assertion_indices(specs, rows):
    """Bind each required outcome to exactly one enabled value check."""
    paths = {row["assertion_path"] for row in rows}
    result = {}
    for i, spec in enumerate(specs):
        path = spec["path"]
        if spec["type"] != "json_path" or path not in paths:
            continue
        # Presence is a prerequisite. Keep it in the frozen plan and replay,
        # but only the unique value check can identify a product failure.
        if spec["operator"] == "exists":
            continue
        _require(path not in result and spec["operator"] != "not_exists")
        result[path] = i
    _require(result.keys() == paths)
    return result


def _replay(specs, data):
    """The executor omits JSONPath from results. Recompute from its redacted response."""
    from task_server.api_testing.assertions import evaluate_assertions, evaluate_business_response

    recorded = data["assertions"]
    _require(len(recorded) >= len(specs))
    checks = []
    for spec, row in zip(specs, recorded):
        _require(row["type"] == spec["type"] and row["operator"] == spec["operator"]
                 and row.get("path", spec["path"]) == spec["path"]
                 and _digest(row["expected"]) == spec["expected_sha256"])
        checks.append(SimpleNamespace(**spec, enabled=True, expected=row["expected"]))
    response = data["response"]
    body = response["body"]
    parsed = json.loads(body) if isinstance(body, str) else body
    _require(isinstance(parsed, (dict, list)))
    if isinstance(parsed, dict) and parsed.get("success") is False:
        # Negative flows can intentionally receive this envelope. It must be explicit.
        _require(any(c.type == "json_path" and c.path == "$.success" and c.operator == "equals"
                     and c.expected is False for c in checks))
    view = SimpleNamespace(status_code=response["status_code"], duration_ms=response.get("duration_ms"),
                           headers=response.get("headers", {}), json_body=parsed)
    actual = list(evaluate_assertions(checks, view))
    extra = evaluate_business_response(checks, view)
    if extra is not None:
        actual.append(extra)
    _require(len(recorded) == len(actual))
    for row, test in zip(recorded, actual):
        _require(row["type"] == test.type and row["operator"] == test.operator and test.passed is row["passed"]
                 and _digest(row["expected"]) == _digest(test.expected) and _digest(row["actual"]) == _digest(test.actual))
    for step in data.get("trace", []):
        phase = step.get("phase")
        if phase in ("request", "response"):
            _require(_digest(step[phase]) == _digest(data[phase]))
        if phase == "assertion":
            _require(step.get("count") == len(recorded) and _digest(step.get("results")) == _digest(recorded))
    return actual


_PRIVATE_VALUE = re.compile(
    r"(?:account|member|address|mobile|phone|contact|user|owner|email|identity|passport|number|serial|device|"
    r"card|credential|(?:^|[._])(?:key|id|ip|uid|sn|pin|otp|code)(?:[._\[]|$)|(?-i:Id|ID)(?:$|[.\[]))", re.I)


def _small_number(value):
    return (type(value) is bool or (type(value) in (int, float)
            and abs(value) < 1_000_000_000 and len(str(value).replace("-", "").replace(".", "")) <= 9))


def safe_comparison(path, actual, expected):
    """Only a bounded non-personal scalar pair can leave execution details."""
    return bool(isinstance(path, str) and _PATH.fullmatch(path) and not _PRIVATE_VALUE.search(path)
                and not _PRIVATE_FIELD.search(path) and _small_number(actual) and _small_number(expected))


def results(plan, data):
    """Quarantine failed preconditions. Only a mapped product assertion may become a ticket."""
    specs = plan["assertion_specs"]
    actual = _replay(specs, data)
    indices = assertion_indices(specs, plan["scenarios"])
    failed = {i for i, check in enumerate(actual) if not check.passed}
    eligible = (data["status"] == "FAILED" and data["failure_category"] == "product_assertion" and bool(failed)
                and failed.issubset(indices.values()) and 200 <= data["response"]["status_code"] < 300
                and not any(s.get("phase") in ("setup", "cleanup") or s.get("status") in ("FAILED", "BROKEN")
                            for s in data.get("trace", [])))
    cases, failed_ids = [], []
    for item in plan["scenarios"]:
        path = item["assertion_path"]
        test = actual[indices[path]]
        _require("***" not in json.dumps(test.actual))
        row = dict(item, status="UNVERIFIED")
        if data["status"] == "PASSED" or eligible:
            row["status"] = "PASSED" if test.passed else "FAILED"
            if not test.passed:
                failed_ids.append(item["id"])
                row["assertion_operator"] = test.operator
                if safe_comparison(path, test.actual, test.expected):
                    row.update(assertion_actual=test.actual, assertion_expected=test.expected)
        cases.append(row)
    return dict(scenarios=cases, defect_eligible=eligible, failed_scenario_ids=failed_ids)


def business_observations(plan, data):
    """Read only reviewed JSONPath checks from the replayed, sanitized evidence.

    No account/order values or digests are persisted in the report. Unreviewed
    response fields, transport status and current wall time are never evidence.
    """
    specs = plan.get("assertion_specs") or []
    rows = plan.get("scenarios") or []
    if not rows:
        return {}
    keys = {"$.data.observedAtMs": "observed_ms",
            "$.data.settlementDeadlineMs": "deadline_ms"}
    fields = {}
    for spec, record in zip(specs, data["assertions"]):
        key = keys.get(spec["path"])
        if not key or spec["type"] != "json_path" or record["passed"] is not True:
            continue
        # Time is dynamic. A replayed numeric bound also verifies its presence.
        if ((spec["operator"] == "equals" and _digest(record["actual"]) == spec["expected_sha256"])
                or (key.endswith("_ms") and spec["operator"] in ("greater_than", "less_than")
                    and type(record["actual"]) is int and record["actual"] > 0)):
            fields[key] = record["actual"]
    indices = assertion_indices(specs, rows)
    results = {}
    for row in rows:
        index = indices[row["assertion_path"]]
        record = data["assertions"][index]
        if specs[index]["operator"] == "equals" and safe_comparison(
                row["assertion_path"], record["actual"], record["expected"]):
            results[row["id"]] = dict(fields, actual=record["actual"], expected=record["expected"])
    return results


def requires_same_order(row):
    """Only reviewed, explicit order linkage adds a cross-channel prerequisite."""
    if not isinstance(row, dict):
        return False
    if row.get("requires_same_order") is True:
        return True
    steps = row.get("steps")
    texts = [row.get(k) for k in ("title", "precondition", "expected")]
    if isinstance(steps, list):
        texts.extend(steps)
    return any(isinstance(t, str) and re.search(r"(?<![不合])同(?:单(?!位|元)|(?:一[个笔张]?)?订单)|\bsame\s+order\b", t, re.I)
               for t in texts)


def order_pending(result):
    """Neither the current mobile runner nor its archive provides verified order identity."""
    if not isinstance(result, dict):
        return False
    cases = result.get("api_cases")
    return result.get("same_order_unverified") is True or (
        isinstance(cases, list) and any(requires_same_order(row) for case in cases
                                       if isinstance(case, dict) and isinstance(case.get("scenarios"), list)
                                       for row in case["scenarios"]))
