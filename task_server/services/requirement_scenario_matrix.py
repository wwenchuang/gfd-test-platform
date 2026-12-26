"""Advisory comparison of immutable UI attempts and replayed QA API evidence.

Never persist this view in the command, change acceptance, or submit a request.
"""
from collections import Counter
import re

from . import requirement_api_design as design, requirement_api_scenarios as scenarios
from . import requirement_qa_report as qa
from .ui_business_outcome import is_preflight_blocked

_STATES = ('passed', 'failed', 'blocked', 'not_run', 'not_applicable', 'unverified')
_MOBILE = ('android', 'ios')


def _matrix(rows):
    counts = Counter(row['status'] for row in rows)
    return dict(rows=rows, counts={key: counts[key] for key in _STATES})


def unavailable(report):
    api = (report.get('joint_api') or {}).get('status')
    status, reason = 'unverified', '本次执行缺少可核对的业务场景或材料关联。'
    if api == 'api_not_applicable' and (report.get('scope') or {}).get('api') == 'not_applicable':
        status, reason = 'not_applicable', '本版无需接口联测。'
    elif api in ('api_scope_unconfigured', 'api_coverage_blocked'):
        status, reason = 'blocked', '请核对本版接口基线、权限与执行回执。'
    return _matrix([dict(id='scope', title='联测范围', status=status, reason=reason,
                         android=dict(status='unverified'), ios=dict(status='unverified'), api=dict(status=status))])


def settlement(actual, observed, deadline):
    """Only the response observation time counts. Ageing a cached response proves nothing."""
    if type(actual) is not int or actual < 0:
        return 'unverified', '奖励数量无法核实。'
    if actual > 1:
        return 'failed', '同一订单出现多条奖励记录。'
    if actual == 1:
        return 'passed', '同一订单奖励已入账一次。'
    if not all(type(t) is int and t > 0 for t in (observed, deadline)):
        return 'unverified', '未取得入账期限或取证时间。'
    if observed < deadline:
        return 'unverified', '尚无入账期限届满后的查询记录。'
    return 'failed', '入账期限届满后，同一订单仍无奖励记录。'


def _ui(report, run, platform, owner, app, read_batch):
    scope = report['scope']
    if scope['status'] != 'confirmed' or qa.is_api_debug(run) or report.get('build_version_conflict'):
        return 'unverified', {}
    if platform not in scope['required_platforms']:
        return 'not_applicable', {}
    entries = [p for p in report['platforms'] if p['platform'] == platform]
    builds = [b for b in run['builds'] if b['platform'] == platform]
    if not builds and (not entries or len(entries) == 1 and not entries[0].get('source_conflict')
                       and not entries[0].get('build_id') and all(
                           entries[0][key].get('status') == 'not_run' for key in ('smoke', 'regression'))):
        return 'not_run', {}
    if len(entries) != 1 or len(builds) != 1 or entries[0].get('source_conflict'):
        return 'unverified', {}
    entry, build = entries[0], builds[0]
    pinned = dict(id=build['build_id'], package=build['package'], version=build['version_name'], code=build['version_code'])
    if (entry['build_id'], entry['package'], entry['version'], str(entry['version_code'])) != (
            pinned['id'], pinned['package'], pinned['version'], str(pinned['code'])):
        return 'unverified', {}
    phases = qa.command_batches(run, build)
    matches, executed = {}, False
    for label, key in (('smoke','smoke'), ('regression','remaining')):
        phase = entry[label]
        identifier = phase.get('id')
        if not identifier and not phases[key] and phase.get('status') == 'not_run':
            continue
        if not identifier or phases[key] != [identifier]:
            return 'unverified', {}
        executed = True
        batch = read_batch(identifier)
        current = qa._phase(owner, app, platform, pinned, batch, identifier)
        if (not current.get('settled') or not current.get('archived')
                or any(current.get(k) != phase.get(k) for k in ('id', 'report_revision', 'status', 'finished_ms'))):
            return 'unverified', {}
        for snap in batch.get('snapshots', ()):
            meta = snap.get('metadata') or {}
            cid = meta.get('design_case')
            if (not cid or not meta.get('generated_plan') or meta.get('source_id') != build['source_id']
                    or snap.get('case_id') != f"req-{build['source_id'][:24]}-{cid}-{platform}"):
                continue
            for attempt in batch['case_attempts']:
                if attempt.get('case_id') == snap['case_id']:
                    matches.setdefault(cid, []).append((identifier, snap, attempt))
    return 'unverified' if executed else 'not_run', matches


def _cell(index, cases, platform):
    state, matches = index
    if state == 'not_applicable' or state == 'not_run' and not matches:
        return dict(status=state)
    if len(cases) != 1:
        return dict(status='unverified')
    case, = cases
    rows = matches.get(case['id'], ())
    if len(rows) != 1:
        return dict(status='unverified')
    batch, snap, attempt = rows[0]
    script = (case.get('scripts') or {}).get(platform) or {}
    if (script.get('ready') is not True or not script.get('revision')
            or not all(value == script['revision'] for value in
                       (snap.get('source_hash'), snap.get('case_revision'), attempt.get('case_revision')))
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', attempt.get('attempt_id') or '')):
        return dict(status='unverified')
    status = attempt.get('status')
    if is_preflight_blocked(attempt):
        status = 'blocked'
    elif status in ('not_run','skipped'):
        status = 'not_run'
    elif not attempt.get('job_id') or status not in ('passed','failed'):
        status = 'unverified'
    return dict(status=status,batch_id=batch,attempt_id=attempt['attempt_id'])


def _conclusion(cells, api, scenario, observation):
    states = {cell['status'] for cell in cells.values()} - {'not_applicable'}
    for state, reason in (('failed','界面业务验证失败。'), ('blocked','真机预检受阻。'), ('not_run','必测端尚未执行。')):
        if state in states:
            return state, reason
    if states != {'passed'} or api['status'] not in ('passed','failed'):
        return 'unverified', '未取得唯一匹配的界面尝试和接口业务断言。'
    # Attempt result keys, stdout and YAML expectations are not independently
    # observed account/order identifiers. Do not accept a runner's self-report.
    if not scenarios.requires_same_order(scenario):
        return api['status'], '各端已按同一设计场景核对，未要求同单。'
    reason = '缺少同一账号、同一订单的跨端凭据，暂不能合并结论。'
    if (scenario['assertion_path'] == '$.data.rewardCount' and type(observation.get('expected')) is int
            and observation['expected'] == 1 and observation.get('actual') == 0):
        status, detail = settlement(observation['actual'], observation.get('observed_ms'), observation.get('deadline_ms'))
        if status == 'unverified':
            reason += detail
    return 'unverified', reason


def compare(report, run, draft, owner, app, read_batch, observations=None):
    """The caller revalidates the API receipt, policy and design before entering here."""
    evidence = report['joint_api']
    references = {}
    for case in draft['cases']:
        for item in case.get('api_scenarios', ()):
            references.setdefault(design._key(scenarios.validate_design_item(item)), []).append(case)
    indices = {p:_ui(report,run,p,owner,app,read_batch) for p in _MOBILE}
    rows = []
    for case in evidence['api_cases']:
        for item in case.get('scenarios', ()):
            cells = {p:_cell(indices[p], references.get(item['id'], ()), p) for p in _MOBILE}
            api = dict(status=item['status'].lower(), execution_id=evidence['api_execution_id'],
                       execution_case_id=case['execution_case_id'])
            actual, expected = item.get('assertion_actual'), item.get('assertion_expected')
            if scenarios.safe_comparison(item['assertion_path'], actual, expected):
                api.update(actual=actual,expected=expected)
            observation = (observations or {}).get((case['execution_case_id'],item['id']), {})
            status, reason = _conclusion(cells, api, item, observation)
            rows.append(dict(id=item['id'], title=item['title'], status=status, reason=reason, api=api,
                             **cells))
    return _matrix(rows) if rows else unavailable(report)
