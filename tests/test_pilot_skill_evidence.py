"""Offline coverage contracts. Every provider response in this test file is simulated."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys

import pytest

from task_server.services import requirement_coverage, requirement_design, requirement_design_model as model


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'scripts/check-pilot-skill-evidence.py'


def checker():
    assert SCRIPT.is_file(), "missing offline evidence checker"
    return runpy.run_path(str(SCRIPT))['evaluate']


@pytest.fixture
def sample(tmp_path):
    src = dict(title='PRIVATE-TITLE', app='app', version='rev', prototypes=[],
               clauses=[dict(id='P1', text='选择短信后展示短信预览'), dict(id='P10', text='关闭后返回列表')])
    src['id'] = requirement_design._source_id(src)
    _, manifest, digest = model._input(src, tmp_path)
    forms = [dict(precondition='已打开详情页', steps=['选择短信'], expected='短信预览可见'),
             dict(precondition='短信预览可见', steps=['关闭预览'], expected='回到列表')]
    rules = dict(approved=True, source_id=src['id'], prompt_version=model.PROMPT_VERSION,
                 model='mock', rules=[dict(refs=[ref], examples=[f]) for ref, f in zip(manifest, forms)])
    points = [dict(id=f'T{i}', title='显示', expected=f['expected'], refs=[ref])
              for i, (ref, f) in enumerate(zip(manifest, forms))]
    cases = [dict(id=f'C{i}', title='短信预览', point_ids=[f'T{i}'], **f) for i, f in enumerate(forms)]
    runs = []
    for n in range(3):
        result = model._validated_draft(deepcopy(dict(points=points, cases=cases, questions=[])), manifest)
        requirement_coverage.attach(result, src, requirement_coverage.inventory(src))
        result['evidence'] = dict(input_sha256=digest, source_manifest=deepcopy(manifest), prototype_sha256={},
                                  prompt_version=model.PROMPT_VERSION, model='mock', requested_model='mock',
                                  request_id=f'PRIVATE-req-{n}', response_id=f'PRIVATE-response-{n}')
        runs.append(dict(id=f'{n:032x}', status='completed', result=result))
    return dict(ok=True, source=src, runs=runs), rules


def test_independent_receipts_and_exact_reviewed_alternative(sample):
    snapshot, rules = sample
    case = snapshot['runs'][0]['result']['cases'][0]
    case['steps'] = ['打开短信预览']
    rules['rules'][0]['examples'].append(dict(rules['rules'][0]['examples'][0], steps=case['steps']))
    report = checker()(snapshot, rules)
    assert report['status'] == 'matched'
    assert report['independent'] == 3 and report['stable_rules'] == 2
    assert report['rule_hits'] == [3, 3] and report['runs'][0]['case_rows'] == [[1], [2]]
    assert 'PRIVATE' not in json.dumps(report)


@pytest.mark.parametrize('change', [
    dict(title='短信预览可见', expected='短信预览不可见'), dict(expected='短信预览可见，但没有出现'),
    dict(precondition='尚未打开详情页'), dict(steps=['选择邮件']), dict(steps=['选择短信', '关闭']),
    dict(source_refs=['P10']), dict(point_ids=['T1']), dict(review_note='待确认'),
    dict(rule_instance=True), dict(prior_navigation_batches={'android':'old'}),
])
def test_no_credit_for_keywords_wrong_source_or_reused_cases(sample, change):
    snapshot, rules = sample
    result = snapshot['runs'][1]['result']
    result['cases'][0].update(change)
    # An affirmative model self-review cannot replace independent evidence.
    assert result['coverage']['requirements'][0]['case_ids'] == ['C0']
    report = checker()(snapshot, rules)
    assert report['status'] == 'gaps' and report['rule_hits'] == [2, 3]
    assert report['stable_rules'] == 1 and report['runs'][1]['case_rows'] == [[], [2]]


@pytest.mark.parametrize('field', ['request_id', 'response_id', 'id'])
def test_copied_runs_and_receipts_never_count_twice(sample, field):
    snapshot, rules = sample
    rows = snapshot['runs'] if field == 'id' else [r['result']['evidence'] for r in snapshot['runs']]
    rows[1][field] = rows[0][field]
    report = checker()(snapshot, rules)
    assert report['status'] == 'blocked' and report['independent'] < 3


@pytest.mark.parametrize('change', [
    dict(prompt_version='older'), dict(input_sha256='0' * 64), dict(model='other'),
    dict(requested_model='other'), dict(source_manifest={}), dict(response_id=None),
    dict(prototype_sha256={'V1':'a'*64}), dict(delivery_references=[{'id':'different'}]),
    dict(embedded_prd_audit=dict(completed=False)),
])
def test_mixed_inputs_and_invalid_receipts_block_the_series(sample, change):
    snapshot, rules = sample
    snapshot['runs'][0]['result']['evidence'].update(change)
    assert checker()(snapshot, rules)['status'] == 'blocked'


def test_all_trials_count_and_pending_reviews_remain_visible(sample):
    snapshot, rules = sample
    snapshot['runs'].append(dict(id='a'*32, status='failed', error='PRIVATE'))
    report = checker()(snapshot, rules)
    assert report['status'] == 'blocked' and report['independent'] == 3
    assert report['runs'][-1]['status'] == 'not_completed' and 'PRIVATE' not in str(report)
    snapshot['runs'].pop()
    snapshot['runs'][1]['result']['questions'] = ['PRIVATE']
    assert checker()(snapshot, rules)['status'] == 'gaps'
    snapshot['runs'].pop()
    assert checker()(snapshot, rules)['status'] == 'blocked'


@pytest.mark.parametrize('problem', ['false', 'empty', 'duplicate', 'placeholder', 'source', 'stale', 'typo'])
def test_malformed_or_unapproved_rules_are_not_denominators(sample, problem):
    snapshot, rules = sample
    if problem == 'false':
        rules['approved'] = 'true'
    elif problem == 'empty':
        rules['rules'] = []
    elif problem == 'duplicate':
        rules['rules'].append(deepcopy(rules['rules'][0]))
    elif problem == 'placeholder':
        rules['rules'][0]['examples'][0]['expected'] = '符合预期'
    elif problem == 'source':
        rules['source_id'] = '1'*64
    elif problem == 'stale':
        snapshot['source']['clauses'][0]['text'] += 'changed'
    else:
        rules['rules'][0]['platform'] = 'ios'
    with pytest.raises(ValueError):
        checker()(snapshot, rules)


def test_native_images_and_embedded_review(sample, tmp_path):
    snapshot, rules = sample
    src = snapshot['source']
    src.pop('id')
    data = b'\x89PNG\r\n\x1a\nsimulated-header'
    image = dict(id='V1', file='a.png', kind='prd_image', sha256=hashlib.sha256(data).hexdigest())
    (tmp_path / 'a.png').write_bytes(data)
    src['prototypes'] = [image]
    src['id'] = rules['source_id'] = requirement_design._source_id(src)
    rules['rules'][0]['refs'].append('V1')
    _, manifest, digest = model._input(src, tmp_path)
    for n, run in enumerate(snapshot['runs']):
        result = run['result']
        result['points'][0]['refs'].append('V1')
        result['cases'][0]['source_refs'].append('V1')
        result['coverage']['requirements'].append(dict(source='V1', audit_rule='V1-1', case_ids=['C0']))
        result['evidence'].update(source_manifest=manifest, input_sha256=digest, prototype_sha256={'V1':image['sha256']},
            embedded_prd_audit=dict(completed=True, request_id=f'audit-{n}', rule_count=1,
                                    source_review=dict(completed=True, checked=0, links={}, added=[], pending=[]),
                                    skill_revision=model.EMBEDDED_PRD_SKILL_REVISION))
        from task_server.services import requirement_coverage
        result['evidence']['audit_sha256'] = requirement_coverage.audit_fingerprint(result)
    assert checker()(snapshot, rules)['status'] == 'matched'
    audit = snapshot['runs'][0]['result']['evidence']['embedded_prd_audit']
    review = audit.pop('source_review')
    assert checker()(snapshot, rules)['status'] == 'blocked'
    audit['source_review'] = dict(review, checked=1, links={'P1.1':'context'})
    assert checker()(snapshot, rules)['status'] == 'blocked'
    audit['source_review'] = review
    audit['completed'] = False
    assert checker()(snapshot, rules)['status'] == 'blocked'


def test_archived_prd_excerpts_without_generated_cases_are_inventory_only():
    """Real authorized archive excerpts, zero generation or review claims."""
    for name in ('kit-prd', 'cancel-prd', 'ep7-prd'):
        archive = json.loads((ROOT / 'task_server/knowledge_sources' / (name + '.json')).read_bytes())
        src = dict(title=archive['title'], app=archive['app_id'], version=archive['version'], prototypes=[],
                   clauses=[dict(id=f'P{i}', text=row['excerpt']) for i, row in enumerate(archive['paragraphs'], 1)])
        src['id'] = requirement_design._source_id(src)
        report = checker()(dict(source=src, runs=[]), None)
        assert report['status'] == 'inventory' and report['independent'] == 0
        assert report['clauses'] == len(src['clauses']) and not report['rule_hits']


def test_cli_redaction_and_duplicate_json_keys(tmp_path, sample):
    snapshot, rules = sample
    a, b = tmp_path / 'PRIVATE-a', tmp_path / 'PRIVATE-b'
    a.write_text(json.dumps(snapshot))
    b.write_text(json.dumps(rules))

    def call(*args):
        result = subprocess.run([sys.executable, '-B', str(SCRIPT), '--snapshot', str(a), *args],
                                capture_output=True, text=True)
        assert not result.stderr and 'PRIVATE' not in result.stdout
        return result.returncode, json.loads(result.stdout)

    code, report = call('--rules', str(b))
    assert code == 1 and report['origin'] == 'unverified' and report['status'] == 'matched'
    assert call('--rules', str(b), '--origin', 'simulation')[0] == 1
    assert call('--minimum', '1')[0] == 2
    assert call('--minimum', '3', '--minimum', '2')[0] == 2
    assert call('--origin', 'simulation', '--origin', 'unverified')[0] == 2
    assert call('--PRIVATE')[0] == 2
    a.write_text('{"ok":false,' + json.dumps(snapshot)[1:])
    assert call('--rules', str(b))[0] == 2


def test_semantic_duplicates_differing_only_in_reference_are_rejected(sample):
    snapshot, rules = sample
    rules['rules'][1]['examples'] = deepcopy(rules['rules'][0]['examples'])
    with pytest.raises(ValueError):
        checker()(snapshot, rules)


def test_optional_platforms_and_kind_are_verified_in_one_case(sample):
    snapshot, rules = sample
    rules['rules'][0].update(kind='ui', platforms=['android', 'ios'])
    for item, platforms in zip(snapshot['runs'], [['android'], ['ios'], ['ios', 'android']]):
        item['result']['cases'][0]['plan'] = dict(kind='ui', platforms=platforms)
    assert checker()(snapshot, rules)['rule_hits'] == [1, 3]
    snapshot['runs'][-1]['result']['cases'][0]['plan']['kind'] = 'manual'
    assert checker()(snapshot, rules)['rule_hits'] == [0, 3]


def test_incomplete_or_contradictory_design_cannot_clear_review(sample):
    snapshot, rules = sample
    result = snapshot['runs'][1]['result']
    result['checks']['partial'] = True
    assert checker()(snapshot, rules)['status'] == 'gaps'
    result['checks']['partial'] = False
    result['coverage']['requirements'].append(dict(source='P1', audit_rule='P1-1', case_ids=['C0']))
    audit = dict(completed=True, request_id='review', rule_count=1, skill_revision='revision')
    for n, run in enumerate(snapshot['runs']):
        run['result']['coverage'] = deepcopy(result['coverage'])
        run['result']['evidence']['embedded_prd_audit'] = dict(audit, request_id=f'audit-{n}')
    assert checker()(snapshot, rules)['status'] == 'matched'
    review = result['evidence']['embedded_prd_audit']
    review['request_id'] = snapshot['runs'][0]['result']['evidence']['request_id']
    assert checker()(snapshot, rules)['status'] == 'blocked'
    review.update(request_id='audit-1', unsupported_cases={'C0': ['UNSUPPORTED']})
    assert checker()(snapshot, rules)['status'] != 'matched'


def test_inventory_does_not_infer_rules_from_positive_model_coverage(sample):
    snapshot, _ = sample
    report = checker()(snapshot, None)
    assert report['status'] == 'inventory' and report['independent'] == 3
    assert report['stable_rules'] == 0 and not report['rule_hits']
