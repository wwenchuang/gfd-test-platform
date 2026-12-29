from pathlib import Path
import json
import runpy
import subprocess
from unittest.mock import patch

import pytest

ROOT = Path(__file__).parents[1] / 'deploy/3d-daily/runner'
device = runpy.run_path(str(ROOT / 'device_recommendation.py'))
read_frame = runpy.run_path(str(ROOT / 'recommendation.py'))['read_frame']


def row(text, y, x=.2):
    return dict(text=text, x=x, y=y)


def test_d09_retries_only_one_timeout_on_same_image():
    timeout = subprocess.TimeoutExpired('ocr', 15)
    with patch.object(subprocess, 'check_output', side_effect=[timeout, b'[]']) as run:
        assert read_frame('ocr', 'frame') == []
        assert run.call_count == 2 and run.call_args_list[0] == run.call_args_list[1]
    for error, count in [(timeout, 2), (OSError(), 1)]:
        with patch.object(subprocess, 'check_output', side_effect=error) as run:
            with pytest.raises(type(error)):
                read_frame('ocr', 'frame')
            assert run.call_count == count


@pytest.mark.parametrize('label', ['模型亥件', '模型文件', '打印分盘'])
def test_d62_ties_loaded_detail_to_first_card_and_return(label):
    name = '食品包装封口夹'
    home = [row('今天想打印点什么', .46), row(name, .67), row('最近打印', .73)]
    detail = [row(name, .467), row(label, .556), row(name, .619, .45)]
    compare = device['compare_cards']
    assert compare(home, detail, home)['passed']
    assert not device['compare'](home, detail, home)['passed']
    for missing in [[], detail[:2], detail[1:], detail+[row('加载失败', .72)],
                    [row('错误的模型', .467), *detail[1:]], detail[:2]+[row('其他推荐', .619)]]:
        assert not compare(home, missing, home)['passed']
    assert not compare(home, detail, [])['passed']
    assert not compare(home, detail, [home[0], row('不同模型', .67), home[2]])['passed']


def test_d62_checks_assertion_order_and_unique_screenshots(tmp_path):
    folder = tmp_path / 'screenshots'
    folder.mkdir()
    report = tmp_path / 'test.html'
    prompts = ['EP3-9888E0094F2A', '空闲', '「今天想打印点什么」下方第一张卡片',
               device['CARD_ASSERT'], '已返回当前设备，第一张卡片']
    tasks = []
    for i, text in enumerate(prompts):
        tasks.append(dict(subType='Assert', status='finished', output=True,
                          param=dict(dataDemand=text), recorder=[dict(type='screenshot', screenshot=dict(id=str(i)))]))
        (folder / f'{i}.png').write_bytes(b'frame')

    def run():
        report.write_text('<script type="midscene_web_dump" data-x>' +
                          json.dumps(dict(executions=[dict(tasks=tasks)])) + '</script>')
        home = [row('今天想打印点什么', .46), row('花盆', .67), row('最近打印', .73)]
        detail = [row('花盆', .467), row('模型文件', .556), row('花盆', .619)]
        with patch.object(subprocess, 'check_output', side_effect=map(json.dumps, [home, detail, home])):
            return device['check_report'](report, 'ocr')

    assert run()['passed']
    tasks[0], tasks[1] = tasks[1], tasks[0]
    with pytest.raises(ValueError, match='order'):
        run()
    tasks[4]['recorder'] = tasks[2]['recorder']
    with pytest.raises(ValueError, match='expected device'):
        run()


def test_android_d62_requires_two_native_frames_before_all_four_assertions(tmp_path):
    folder = tmp_path / 'screenshots'
    folder.mkdir()
    report = tmp_path / 'test.html'
    content = '当前设备标记同行完整显示 EP3-9888E0094F2A，已返回设备详情'

    def shot(index, label=''):
        (folder / f'{index}.png').write_bytes(b'frame')
        return dict(type='screenshot', screenshot=dict(id=str(index)), description=label)

    log = dict(type='Log', subType='Screenshot', status='finished', param=dict(content=content),
               recorder=[shot(0, '当前设备选中行'), shot(1, '返回后设备详情')])
    native = dict(name='Log - 指定设备完整编号核对', description=content, tasks=[log])
    prompts = ['空闲', '「今天想打印点什么」下方第一张卡片', device['CARD_ASSERT'], '已返回当前设备，第一张卡片']
    tasks = [dict(subType='Assert', status='finished', output=True,
                  param=dict(dataDemand=text), recorder=[shot(i)])
             for i, text in enumerate(prompts, start=2)]
    assertions = dict(tasks=tasks)

    def run(*steps):
        report.write_text('<script type="midscene_web_dump" data-x>' +
                          json.dumps(dict(executions=steps)) + '</script>')
        home = [row('今天想打印点什么', .46), row('花盆', .67), row('最近打印', .73)]
        detail = [row('花盆', .467), row('模型文件', .556), row('花盆', .619)]
        with patch.object(subprocess, 'check_output', side_effect=map(json.dumps, [home, detail, home])):
            return device['check_report'](report, 'ocr')

    result = run(native, assertions)
    assert result['passed'] and result['device_frames'] == ['0.png', '1.png']
    for i in range(6):
        path = folder / f'{i}.png'
        path.unlink()
        with pytest.raises(ValueError):
            run(native, assertions)
        path.write_bytes(b'frame')
    for steps in [(assertions,), (native, native, assertions), (assertions, native),
                  (dict(native, description='错误设备'), assertions)]:
        with pytest.raises(ValueError):
            run(*steps)
    for field, value in [('status', 'failed'), ('param', dict(content='EP3')),
                         ('recorder', log['recorder'][:1]),
                         ('recorder', list(reversed(log['recorder']))),
                         ('recorder', [log['recorder'][0], shot(0, '返回后设备详情')])]:
        with pytest.raises(ValueError):
            run(dict(native, tasks=[dict(log, **{field: value})]), assertions)
    tasks[2]['param']['dataDemand'] = '历史用例仍须核实文件后缀和克重'
    with pytest.raises(ValueError):
        run(native, assertions)


def test_recommendation_rejects_a_changed_machine_state_on_return():
    home = [row('今天想打印点什么', .46), row('花盆', .67), row('最近打印', .73)]
    detail = [row('花盆', .467), row('打印分盘', .556), row('花盆', .619)]
    idle = home + [row('• 空闲', .178)]
    assert device['compare_cards'](idle, detail, idle)['passed']
    for state in ('• 离线', '工作中', '打印中'):
        away = home + [row(state, .178)]
        observed = device['compare_cards'](idle, detail, away)
        assert not observed['passed']
        assert observed['reason'] == 'device_state'
    assert device['compare_cards'](idle, detail, idle + [row('离线', .93)])['passed']
