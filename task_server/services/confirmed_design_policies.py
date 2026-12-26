"""Versioned owner decisions. Keep rule data separate from the workflow and prompts."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Policy:
    story: str
    version: str
    revision: str
    upload_sha256: str
    notes: tuple
    # Each assertion must be met within a single case. No evidence from source citations.
    checks: tuple
    # Context, conflicting action or expectation, exception context, rule index.
    conflicts: tuple
    offset_limit: int = 0
    unresolved: bool = False


# Keep the subject, location and outcome in the same statement. Never borrow
# a different switch from a neighbouring clause or infer it from the title.
_HOME = '(?:首页|顶部|首屏)'
_PEER = r'(?:舱门保护|断电续打)'
_QUOTE = r"""["'“”‘’]?"""
_SWITCH_LIST = (f'(?:{_QUOTE}{_PEER}{_QUOTE}、?){{0,2}}{_QUOTE}空打检测{_QUOTE}'
                f'(?:、?{_QUOTE}{_PEER}{_QUOTE}){{0,2}}(?:这|等)?(?:[两二三23]个)?开关')
_SWITCH = f'(?:空打(?:检测)?(?:功能)?的?开关|{_SWITCH_LIST})'
_ENTRY = '(?:智能守护|旧入口)'
_REMOVE = '(?:移除|去除|删除|取消)'
# Resolve the whole verb phrase. "没有移除" preserves a control, whereas
# "没有显示" hides it. A bare "没有" is never evidence of either outcome.
_NOT_REMOVED = f'(?:不再|并未|尚未|没有|未|没|不|无需|禁止)(?:被|将其)?{_REMOVE}'
_VISIBLE = '(?:保留|仍有|显示|展示|可见|可用|仍在|存在|有)'
_ABSENT = f'(?:(?:不再|没有|未|不){_VISIBLE}|不再提供|无此入口|没有此入口|隐藏)'
_PRESENT = f'(?:{_NOT_REMOVED}|{_VISIBLE})'
_LINK = '[^。；;,、!?？！不无未没禁]{0,10}'
# For verb-first statements, start at a clause boundary so a negation cannot
# be skipped by matching inside the verb phrase (e.g. "没有被移除旧入口").
_POSITIVE = f'(?:^|[。；;,、!?？！]){_LINK}'
_REMOVED = f'(?:{_ENTRY}{_LINK}(?:{_REMOVE}|{_ABSENT})|{_POSITIVE}{_REMOVE}{_LINK}{_ENTRY})'
_REMAINS = f'(?:{_NOT_REMOVED}|(?:仍然?|依旧|依然){_VISIBLE}|保留)'
_HIDDEN = f'(?:{_REMOVE}|{_ABSENT})'


def _home_outcome(outcome):
    return (f'(?:{_HOME}{_LINK}{outcome}{_LINK}{_SWITCH}|{_HOME}{_LINK}{_SWITCH}{_LINK}{outcome}'
            f'|{_SWITCH}{_LINK}{_HOME}{_LINK}{outcome}|{_POSITIVE}{outcome}{_LINK}{_HOME}{_LINK}{_SWITCH})')


BOOK = (
    Policy('7214640633', '7210393705',
           'ccfab1afbcc9e003621cfb70779dbac4b908abab9e6ea9b4857ada99d9011ddc',
           'bc4dddeb144459fafbf0c4a040b54d0a8097a216fa4cc72ce61b0b0a122d0187',
           ('Offset 历史最多共 10 行，包含固定在首行的出厂基准。有出厂值时显示最近 9 条成功调整。无出厂值不显示出厂行。',
            '成功调整 Offset 后重新进入页面核对历史，不要求即时刷新。仅执行灵敏度测试成功不能作为新增 Offset 历史的条件。',
            '灵敏度和 Offset 指令与超时按本版固件协议及配置核对，不自行假定固定超时。'),
           (),
           (('offset|历史记录', '必须即时刷新|必须立即刷新|无需重新进入.{0,5}(?:必须|立即)', '', 1),),
           offset_limit=10),
    Policy('7170099249', '7210393705',
           '39204721cf4297a8fa0d672fbda07b270b43a960183caa5d3a6ebc703cf92245',
           'f2781de8e0768dd9774763aed1887a4e58bf9582a8dd64891e3d477b94017d81',
           ('固件 ≥ 2.0.4.x 按新灯语表，故障为红色常亮。故障优先于语音，未解除时保持红色常亮。',
            '正常结束对话时先短暂显示紫色，再恢复机器最新状态对应的灯效。仍在打印时恢复青色。',
            '空打检测移除旧智能守护入口。',
            '更多设置首页保留空打检测开关。'),
           ((0, '(?:≥|>=|不低于)2[.]0[.]4|新灯语|新(?:版)?固件|2[.]0[.]4[.x]*(?:及以上|以上)', ('故障', '红色?(?:常亮|持续亮|恒亮)')),
            (1, '语音|对话', ('短暂.{0,6}紫|紫色?.{0,6}(?:短暂|短时|片刻)', '(?:恢复|切回|回到).{0,12}(?:最新|当前|实时|实际)状态')),
            (2, '空打', (_REMOVED,)),
            (3, '空打', (_home_outcome(_PRESENT),))),
           (('故障', '红色?(?:慢闪|缓慢闪烁)', '(?:旧版固件|旧灯语|(?<!不)低于2[.]0[.]4|<2[.]0[.]4)', 0),
            ('语音|对话', '结束后.{0,6}(?:直接|立即)(?:恢复|切回|回到)', '', 1),
            ('空打', f'{_ENTRY}{_LINK}{_REMAINS}|{_POSITIVE}{_REMAINS}{_LINK}{_ENTRY}', '', 2),
            ('空打', _home_outcome(_HIDDEN), '', 3))),
    Policy('7214899555', '7210393705',
           '1260c09c6efb67c4a61130cf28f9dce562fcd207f56a41529ef28ff25f6980f7',
           '0d3a4be71a392aaf6a555b8791af3540e8ad12d79664b6d03aa619f9f39bf33d',
           ('打印结束状态未确认时是否转异常、网络强度恰好为 -60 时的处理均待确认。只验其他已明确的分支。',),
           (),
           (('网络|信号|rssi', '(?:恰好|等于|为|=|≥|≤)-60(?![0-9.])', '待确认|暂不判断|不作断言', 0),
            ('打印结束状态未确认', '(?:必须|应当|自动|不再|不会|应|直接)转(?:为|入)?异常', '待确认|暂不判断|不作断言', 0)), unresolved=True),
)
