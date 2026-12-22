"""Keep the presence check in the evidence while binding the business outcome."""
import json
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from task_server.api_testing.executor import HttpExecutor, HttpResponseData
from task_server.services import requirement_api_scenarios as scenarios
from test_requirement_api_joint import RULE, _case, work
from test_requirement_api_scenarios import _plan, rule, scenario


def check(operator, enabled=True):
    return NS(type="json_path", path="$.data", operator=operator,
              expected=-1 if operator == "greater_than" else None, enabled=enabled)


TOTAL = scenario(assertion_path="$.data", title="积分总数", expected="积分总数大于负一")


@pytest.mark.parametrize("operators", [
    ["exists"], ["exists", "exists"], ["not_exists", "greater_than"],
    ["greater_than", "not_exists"], ["greater_than", "exists", "greater_than"],
])
def test_presence_alone_contradiction_and_multiple_values_stay_blocked(operators):
    with pytest.raises(ValueError, match="api_scenarios_unverified"):
        scenarios.freeze([check(op) for op in operators] + [check("greater_than", False)], [TOTAL])


@pytest.mark.parametrize("presence_first", [True, False])
@pytest.mark.parametrize("payload,expected", [({"data": 0}, "PASSED"), ({"data": -1}, "FAILED"), ({}, "UNVERIFIED")])
def test_total_points_presence_is_a_guard_and_only_the_value_can_open_a_ticket(work, presence_first, payload, expected):
    case = _case()
    checks = [check("exists"), check("greater_than")]
    if not presence_first:
        checks.reverse()
    case.assertions[-1:] = checks
    plan = _plan(case, TOTAL)
    work.plan[:] = [plan]
    assert scenarios.assertion_indices(plan["assertion_specs"], [TOTAL]) == {"$.data": 3 if presence_first else 2}
    runtime = NS(secrets={}, headers={}, base_url_for=lambda _: RULE["base_url"], render=lambda value: value)
    executor = HttpExecutor(NS(get_version=lambda _: case), NS(resolve_runtime=lambda *a, **kw: runtime))
    body = {"code": 0, **payload}
    executor._request = Mock(return_value=HttpResponseData(200, {}, {}, json.dumps(body), body, 1,
                                                          RULE["base_url"] + "/balance"))
    result = executor.execute_case("v1", "env-qa", {}, joint_read_only=True)
    work.evidence.clear()
    work.evidence.update(result.to_dict())
    work.case.update(status=result.status, failure_category=result.failure_category)
    pending = work.call(rule=rule(TOTAL))
    work.done()
    receipt = work.call(pending, rule=rule(TOTAL))
    assert receipt["status"] == ("api_passed" if expected == "PASSED" else "api_failed")
    row, = receipt["api_cases"]
    assert row["assertions_checked"] == 4
    assert row["scenarios"][0]["status"] == expected
    assert row["defect_eligible"] is (expected == "FAILED")
    if expected == "FAILED":
        assert row["scenarios"][0]["assertion_operator"] == "greater_than"
    work.evidence["assertions"].pop(2 if presence_first else 3)
    assert not work.call(pending, rule=rule(TOTAL))["api_evidence_verified"]
