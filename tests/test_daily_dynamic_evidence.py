import runpy
from pathlib import Path

import pytest
from task_server.services.ui_business_outcome import daily_diagnosis

BASE = Path(__file__).resolve().parents[1] / 'deploy/3d-daily/runner'
verify = runpy.run_path(str(BASE / 'daily_evidence.py'))


def card(owner='本人', number=1, model='随时更新的标题', time='2026-12-22 01:03:02', top=.2):
    return [dict(text=text, x=x, y=top+dy) for text,x,dy in [
        (time,.21,0), (owner,.25,.06), ('处理完成',.8,.06),
        (model,.4,.11), (f'打印编号：{number:019d} 复制',.56,.17)]]


def frame(*cards):
    return [dict(text='EP3-9888E0094F2A~',x=.32,y=.15), *sum(cards,[])]


def test_titles_and_status_are_not_a_fixture():
    all_rows = frame(card('其他账号',2), card(top=.48))
    assert verify['compare']([all_rows,frame(card()),all_rows],'本人')['passed']


@pytest.mark.parametrize('change,code', [
    ('same_id','membership'), ('mixed','membership'), ('missing','sample'),
    ('other_device','device'), ('reset','reset'), ('order','order'),
    ('missing_time','unreadable'), ('duplicate','duplicate'), ('unreadable','unreadable')])
def test_no_false_pass(change,code):
    before = frame(card('另一个人',2))
    after = frame(card('另一个人',2))
    mine = frame(card())
    if change=='same_id': mine=frame(card(number=2))
    if change=='mixed': mine=frame(card(),card('其他人',4,top=.48))
    if change=='missing': before=frame(card())
    if change=='reset': after=frame(card('另一个人',4))
    if change=='other_device': after[0]['text']='EP3-UNKNOWN'
    if change=='order': mine+=card(number=5,top=.48,time='2026-12-23 08:31:00')
    if change=='missing_time': mine.pop(1)
    if change=='duplicate': mine+=card(top=.48)
    if change=='unreadable': mine.pop()
    result=verify['compare']([before,mine,after],'本人')
    assert not result['passed'] and result['reason']==code


def test_classification_never_changes_terminal_state():
    a=dict(status='failed',result={'stderr':'ZXB_EVIDENCE D44 reset'})
    assert '重置' in daily_diagnosis(a)
    assert daily_diagnosis(dict(a,status='passed'))==''
    assert daily_diagnosis(dict(a,result={'stderr':'API timeout ZXB_EVIDENCE D44 reset'}))==''


@pytest.mark.parametrize('key,step,text,expected', [
    ('D41', 17, 'waitFor timeout: 套娃.stl', '模型版本'),
    ('D44', 14, 'waitFor timeout: 首条未显示关节龙', '旧基线'),
    ('D44', 7, 'Assertion failed: 昵称', '账号身份'),
    ('D44', 15, 'Assertion failed: 未出现指定记录', '只看本人'),
    ('D44', 14, 'Model service timeout: 首条关节龙', ''),
])
def test_known_failure_signatures(key, step, text, expected):
    log = f'  ✘ {key} 样例 (task {step}/26)\n  error:\n    {text}'
    row = dict(status='failed', result={'stdout': log})
    hint = daily_diagnosis(row)
    assert expected in hint if expected else not hint
    assert not daily_diagnosis(dict(row, block_code='fixture_preflight'))
    assert not daily_diagnosis(dict(row, result={'stdout': log+'\n'+log}))


def test_d41_changes_only_the_two_detail_checks():
    revision = runpy.run_path(str(BASE / 'revise_daily.py'))
    original = [{'name': 'D41 收藏', 'flow': [{'aiTap': '保留'} for _ in range(25)]}]
    flow = original[0]['flow']
    flow[16] = {'aiWaitFor': '套娃.stl', 'timeout': 12000}
    flow[17] = {'aiAssert': '预计用料63g'}
    new = revision['revised'](original, 'D41')
    assert revision['check_sample'](new) == 'D41'
    assert [i for i,(a,b) in enumerate(zip(flow,new[0]['flow'])) if a!=b] == [16,17]
    assert new[0]['flow'][16]['timeout'] == 12000
    assert all(s in new[0]['flow'][17]['aiAssert'] for s in ('47mm、47mm、77mm','57.8g','橙色实心','共1个'))
    with pytest.raises(ValueError):
        revision['migrate']('drift', 'android', 'D41')


def test_d44_migration_keeps_filter_actions_and_refuses_a_stale_sample():
    revision = runpy.run_path(str(BASE / 'revise_daily.py'))
    original = [{'name': 'D44 打印记录', 'flow': [{'aiTap': '保留'} for _ in range(26)]}]
    flow = original[0]['flow']
    for i in (5,6,13,14,19,24,25):
        key = 'aiAssert' if i in (6,14,25) else 'aiWaitFor'
        flow[i] = {key:revision['PREFIX']+'可见记录的用户均为「智小白用户8972」，首条为关节龙'}
    new = revision['revised'](original, 'D44')
    assert revision['check_sample'](new) == 'D44'
    assert all(a==b for a,b in zip(flow,new[0]['flow']) if 'aiTap' in a)
    assert '关节龙' not in str(new)
    assert '昵称' in new[0]['flow'][6]['aiAssert']
    new[0]['flow'][14] = flow[14]
    with pytest.raises(ValueError):
        revision['check_sample'](new)


def test_same_number_seen_on_all_three_frames_is_not_three_distinct_proofs(tmp_path):
    import json
    task = dict(subType='Assert',recorder=[dict(type='screenshot',screenshot=dict(id='single'))])
    group = dict(executions=[dict(name='打印编号',tasks=[task])]*3)
    report = tmp_path / 'test.html'
    report.write_text('<script type="midscene_web_dump" id="dump">'+json.dumps(group)+'</script>')
    (tmp_path/'screenshots').mkdir()
    (tmp_path/'screenshots'/'single.jpg').touch()
    with pytest.raises(verify['Inconclusive']):
        verify['check_report'](report, 'unused', '本人')


def test_only_exact_device_header_with_disclosure_glyph_is_evidence():
    rows = frame(card())
    rows[0]['text'] = verify['DEVICE'] + 'v'
    assert verify['records'](rows)
    for suffix in ('V', 'vv', 'x', '0', 'v~'):
        rows[0]['text'] = verify['DEVICE'] + suffix
        with pytest.raises(verify['Inconclusive'], match='device'):
            verify['records'](rows)
