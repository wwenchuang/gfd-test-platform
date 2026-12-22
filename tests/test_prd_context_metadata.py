"""Only verified non-rule metadata can be kept as context, never whole mixed clauses."""
import pytest

from task_server.services import requirement_coverage as coverage


def row(text, section='七、需求详情', index=1):
    return f'【PRD 文档表格 · {section} 第 {index} 行】{text}'


@pytest.mark.parametrize('text', [
    row('模块 | 需求详情 | 图示'),
    row('版本 ｜ 日期 ｜ 修改人 ｜ 修改内容', '版本管理'),
    row('范围|说明', '二、需求范围'),
    '【飞书需求文档】'+row('模块｜需求内容｜页面').replace('文档表格', '内嵌电子表格'),
])
def test_standalone_column_names_have_a_context_reason(text):
    assert '表头' in coverage.prd_context_note(text)
    assert coverage.table_row(text)


@pytest.mark.parametrize('section', ['版本管理','一、版本管理','1. 版本管理'])
def test_pure_initial_version_entry(section):
    entry = row('V1.0 ｜ 2026.11.24 ｜  ｜ 初版', section, 2)
    assert '版本' in coverage.prd_context_note(entry)


@pytest.mark.parametrize('text', [
    '', None, 123, '模块 | 需求详情 | 图示', '版本管理 第 2 行】V1.0 | 2026.11.24 | | 初版',
    row('模块 | 需求详情 | 图示',index=2), row('模块 | 待补充 | 图示'),
    row('模块 | 需求详情 | 图示？'), row('模块 | 需求详情 | 图示 | '),
    row('范围|说明','开放问题'), row('范围|说明','支付失败需要提示吗？'),
    row('范围|说明')+'\n'+row('App | 全端支持',index=2),
    row('范围|说明')+'\r\n'+row('模块|需求内容|页面'),
    row('模块|需求内容|页面')+'\n点击下载链接', row('模块|需求\n内容|页面'),
    row('V1.0 | 2026.11.24 | | 初版', '发布规则', 2),
    row('V1.0 | 2026.11.24 | | 初版，新增活动入口', '版本管理', 2),
    row('V1.0 | 2026.11.24 | | 待确认', '版本管理', 2),
    row('V1.0 | 2026.11.24 | 入口可见 | 初版', '版本管理', 2),
    row('V1.0 | 2026.02.29 | | 初版', '版本管理', 2),
    row('V1.0 | 2026.11.24 | | 初版', '版本管理', 2)+'\n'+row('范围|说明'),
    row('V1.0 | 2026.11.24 | | 初版', '版本管理', 2)+'数据过期不可兑换',
])
def test_never_skip_a_business_condition_or_unrecognized_material(text):
    assert coverage.prd_context_note(text) == ''
