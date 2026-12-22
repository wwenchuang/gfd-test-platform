import pytest
import yaml

from task_server.services.mobile_multicolor_filters import case_script


@pytest.mark.parametrize('platform', ['android','ios'])
def test_smoke_exposes_two_filter_controls_before_selecting_options(platform):
    case = case_script('C1',platform)
    script = case['scripts'][platform]
    flow = yaml.safe_load(script['yaml_content'])['tasks'][0]['flow']
    assert script['ready'] and script['revision'] == case_script('C1',platform)['scripts'][platform]['revision']
    scroll = next(i for i,step in enumerate(flow) if 'aiScroll' in step)
    taps = [(i,step['aiTap']) for i,step in enumerate(flow) if 'aiTap' in step]
    assert all(i > scroll for i,_ in taps)
    assert ['时间' in text for _,text in taps].count(True) == 2
    assert '模型类型' in taps[-1][1]
    assert all('扫码' not in text and '筛选弹窗' not in text for _,text in taps)
    assert '单色模型、多色模型' in flow[-1]['aiAssert']


@pytest.mark.parametrize('platform', ['ios','android'])
def test_category_uses_its_own_filter_panel_and_does_not_forbid_a_time_control(platform):
    case = case_script('C2', platform)
    source = case['scripts'][platform]['yaml_content']
    assert '玩具分类下方工具栏最右侧' in source and '漏斗图标' in source
    assert '没有时间' not in source
    assert case['expected'] == '玩具分类的筛选面板内，模型类型同时列出全部、单色模型、多色模型'
