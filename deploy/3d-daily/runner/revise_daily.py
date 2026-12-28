"""Narrow migration of the published D41 Android and D44 pair. No DB or device writes."""
from copy import deepcopy
import hashlib
import re

SOURCES = {
    ('android','D41'): '8b3f1a89fa29b9cb8cb58defab8cad439a66598ba5a1dc06f36da26741845f6f',
    ('android','D44'): '2ff92dd50181da0899713bbb606ff7de024f2540ba30f6b830ef21f64e298b12',
    ('ios','D44'): 'b2afa69dad081e1d7450678dd79c583d29349f383eed1502633016242b7641a0',
}
DETAIL = '可爱套娃详情的打印分盘区域可见名为「套娃」的分盘，能看到预计用料和三轴尺寸'
VERIFY = ('可爱套娃详情的收藏星标为橙色实心，打印分盘共1个，分盘显示名为「套娃」，'
          '同一分盘尺寸依次为47mm、47mm、77mm，预计用料57.8g')
PREFIX = '打印记录页当前设备完整显示 EP3-9888E0094F2A，'
FIELDS = '屏幕内完整显示的各卡片都有模型名、状态、日期时间和打印编号，按时间倒序，无报错。忽略底部截断的卡片'


def revised(tasks, key):
    result = deepcopy(tasks)
    task, = result
    assert_key = task['name'].split()[0]
    if key not in ('D41', 'D44') or key!=assert_key:
        raise ValueError('wrong scenario')
    flow = task['flow']
    if key == 'D41':
        if (len(flow)!=25 or '套娃.stl' not in flow[16]['aiWaitFor']
                or '预计用料63g' not in flow[17]['aiAssert']):
            raise ValueError('unexpected model sample')
        flow[16]['aiWaitFor']=DETAIL
        flow[17]['aiAssert']=VERIFY
    else:
        if len(flow)!=26:
            raise ValueError('unexpected history flow')
        owner, = re.findall('可见记录的用户均为「([^」]+)」', flow[14]['aiAssert'])
        if not re.fullmatch('智小白用户[0-9]+',owner):
            raise ValueError('unverified owner')
        all_rows = f'至少一张完整卡片的用户名栏文字不等于「{owner}」（只比较显示文字，「昵称」也算显示文字），'
        mine = f'筛选面板收起，有记录且每张完整卡片的用户名栏均显示「{owner}」，'
        for index in (5,6,13,14,19,24,25):
            action = 'aiAssert' if index in (6,14,25) else 'aiWaitFor'
            old = flow[index][action]
            if not old.startswith(PREFIX) or owner not in old or '首条' not in old:
                raise ValueError('unexpected history assertion')
            scope = mine if index in (13,14) else ('重置后筛选面板已收起，' if index>=19 else '')+all_rows
            flow[index][action] = PREFIX+scope+FIELDS
    return result


def migrate(source, platform, key):
    if hashlib.sha256(source.encode()).hexdigest()!=SOURCES[platform,key]:
        raise ValueError('published source has changed')
    import yaml
    before = yaml.safe_load(source)['tasks']
    after = revised(before,key)
    for left,right in zip(before[0]['flow'],after[0]['flow']):
        for name,value in left.items():
            if value!=right[name]:
                source=source.replace(name+': '+value,name+': '+right[name])
    if key=='D44':
        source=re.sub(r'(?m)^(  # baseline.expected: ).*$',r'\g<1>'+after[0]['flow'][-1]['aiAssert'],source)
    if yaml.safe_load(source)['tasks']!=after:
        raise ValueError('source formatting drift')
    return source


def check_sample(tasks):
    """Reject old pinned titles or a partial rollout before any phone action."""
    task,=tasks
    key=task['name'].split()[0]
    flow=task['flow']
    if key=='D41':
        if flow[16].get('aiWaitFor')!=DETAIL or flow[17].get('aiAssert')!=VERIFY:
            raise ValueError('D41 model data requires review')
    elif key=='D44':
        for i in (5,6,13,14,19,24,25):
            prompt=flow[i].get('aiAssert') or flow[i].get('aiWaitFor','')
            if (not prompt.startswith(PREFIX) or not prompt.endswith(FIELDS)
                    or '首条' in prompt or '智小白用户8972' not in prompt):
                raise ValueError('D44 history data requires review')
    else:
        raise ValueError('unexpected sample')
    return key
