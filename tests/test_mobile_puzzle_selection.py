import pytest
import yaml

from task_server.services.mobile_puzzle_selection import make_case
from task_server.services.ui_case_compiler import compile_ui_case


@pytest.mark.parametrize('platform,package', [('android', 'com.kfb.model'), ('ios', 'com.kfb.3d')])
def test_c2_checks_each_selected_picture_on_the_target_platform(platform, package):
    case = make_case(platform)
    assert case['id'] == 'C2'
    assert case['title'] == '切换人气图案预设并验证选中态变化及下一步状态'
    script = case['scripts'][platform]
    assert script['ready'], script
    target = {
        'ok': True, 'app_id': 'com.kfb.model', 'platform': platform, 'target_package': package,
        'platform_mappings': {'android': 'com.kfb.model', 'ios': 'com.kfb.3d'},
        'capabilities': {'ui_execution_contract': 'ui-v1', 'android_baseline': True,
                         'ui_actions': ['launch', 'aiWaitFor', 'aiTap', 'aiAssert']},
    }
    compiled = compile_ui_case(script, target)
    assert compiled['ok'], compiled
    source = yaml.safe_load(compiled['yaml_content'])
    assert platform in source
    flow = source['tasks'][0]['flow']
    assert flow[0] == {'launch': package}
    taps = [step['aiTap'] for step in flow if 'aiTap' in step]
    assert taps[:3] == ['拼图', '浮雕拼图', '恐龙乐园']
    assert taps[-1] == '太空探险'
    dinosaur = flow.index({'aiTap': '恐龙乐园'})
    astronaut = flow.index({'aiTap': '太空探险'})
    assert all(t in flow[dinosaur+1]['aiWaitFor'] for t in ('恐龙', '最底部', '下一步'))
    assert '宇航员' in flow[astronaut+1]['aiWaitFor']
    assert flow[-1] == {'aiAssert': case['expected']}
    assert all(text in case['expected'] for text in ('宇航员', '恐龙', '下一步', '可用'))


def test_other_platforms_do_not_compile():
    with pytest.raises(ValueError):
        make_case('web')
