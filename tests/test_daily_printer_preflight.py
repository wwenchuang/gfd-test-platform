from pathlib import Path
import runpy

import pytest

mod = runpy.run_path(str(Path(__file__).parents[1]/'deploy/3d-daily/runner/printer_preflight.py'))
target = 'EP3-9888E0094F2A'
choose = mod['choice']
base = [('我的设备', .5, .07), ('添加设备', .5, .93),
        (target, .34, .48), ('空闲', .3, .52), ('换这台', .87, .50)]


def test_unique_bound_idle_target_only():
    assert choose(base) == ('select', .87, .50)
    assert choose(base[:-1]+[('当前设备', .87, .5)]) == ('current', .87, .5)
    for label in ('EP3-9888E0094F2…', 'EP3-9888E0094F2B', 'EPONE-9888E0094F2A', 'EP3-9888E0094F2A-新'):
        assert choose([*base[:2], (label, .34, .48), *base[3:]]) is None


@pytest.mark.parametrize('rows', [base[1:],base[:-1],base+[base[2]],base+[base[-1]],
    base+[('解绑', .9,.5)],base[:-2]+[('离线', .3,.52),base[-1]],
    base[:-1]+[('换这台',.87,.68)],base+[('当前设备',.87,.5)]])
def test_ambiguous_unsafe_or_other_row_must_not_be_selected(rows):
    assert choose(rows) is None


def test_selection_requires_consent_stable_readback_and_fresh_frame():
    actions = []
    select = mod['select_verified']
    def tap(*args):
        actions.append(args)
    assert select(lambda:base, tap, lambda:0) == 'needs_selection'
    current = [*base[:-1], ('当前设备',.87,.459)]
    assert select(lambda:current, tap, lambda:0, allow_selection=True) == 'current'
    frames = iter([base, [*base[:-1], ('换这台',.9,.5)]])
    assert select(lambda:next(frames), tap, lambda:0, allow_selection=True) == 'unverified'
    clock = iter([4,9])
    assert select(lambda:base, tap, lambda:next(clock), allow_selection=True) == 'unverified'
    assert not actions
    assert select(lambda:base, tap, lambda:0, allow_selection=True) == 'pending_readback'
    assert actions == [(.87,.5)]


def test_seek_only_uses_recognized_lists_and_stops_when_stuck():
    initial = [*base[:2], ('EP3-111111111111',.4,.23), ('EP3-222222222222',.4,.35),
               ('自定义名-测试样本',.4,.47), ('EP3-333333333333',.4,.59)]
    actions = []
    def seek(seq):
        return mod['seek'](lambda:next(seq),lambda *a:actions.append(a),lambda _:None)
    assert seek(iter([initial,initial])) is None and len(actions)==1
    assert seek(iter([initial,base])) == ('select',.87,.5) and len(actions)==2
    assert seek(iter([initial[1:]])) is None and len(actions)==2
