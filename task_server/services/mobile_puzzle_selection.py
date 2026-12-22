"""Mobile 2.0.5 regression for switching relief-puzzle presets (requirement 7082224050)."""
from . import requirement_scripts


def make_case(platform):
    if platform not in ('android', 'ios'):
        raise ValueError('拼图选图用例仅支持 Android 和 iOS 手机版')

    picker = '上传照片页的人气图案中同时显示恐龙乐园和太空探险两张预设图'
    expected = (
        '浮雕拼图当前用于编辑的大图显示“太空探险”的白色宇航员、橙色星球和火箭。'
        '此前的绿色恐龙已被替换。形状选项可见，屏幕最底部的“下一步”按钮呈启用的蓝色，可用。'
    )
    case = {
        'id': 'C2',
        'title': '切换人气图案预设并验证选中态变化及下一步状态',
        'plan': {'kind': 'ui', 'platforms': [platform]},
        'steps': ['点击“拼图”', '点击“浮雕拼图”', '点击“恐龙乐园”并核对当前图片',
                  '点击“左上角返回”回到选图页', '点击“太空探险”并核对替换后的图片及编辑工具'],
        'expected': expected,
        'navigation': {platform: [
            {'label': '拼图', 'visible': '拼图专区内同时可见浮雕拼图和华容道两个入口'},
            {'label': '浮雕拼图', 'visible': picker},
            {'label': '恐龙乐园', 'visible': '浮雕拼图当前用于编辑的大图显示绿色小恐龙和橙色太阳，屏幕最底部的“下一步”按钮呈启用的蓝色'},
            {'label': '左上角返回', 'visible': picker},
            {'label': '太空探险', 'visible': '浮雕拼图当前用于编辑的大图显示白色宇航员和橙色星球'},
        ]},
    }
    case['scripts'] = {platform: requirement_scripts.prepare(case, 'com.kfb.model', platform)}
    return case
