"""Compare local PC observations. Never turn user-supplied pairs into a trusted execution."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import re

from . import web_acceptance as web
from .ui_execution_contract import require_ui_actor

APP = 'com.kfb.model'
SCOPE = dict(project='67a45d4c1b9ba3fa23a3ca0a', requirement_id='7203799106', version_id='7203800088')
BUILD = 'b4f709e4b035d73d1576fabb635b5b822c22675c3925318c08815555577a9f13'
GROUPS = ('BUSINESS', 'MODEL', 'CHANNEL', 'USER', 'STEP')
SCHEMA = {
    'home': ('今日页面与接口 · 操作、调用、成本、预计智豆', 4),
    'week': ('近七日页面与接口 · 操作、调用、成本、预计智豆', 4),
    'balance': ('上游调用 = 成功 + 失败 + 进行中', 1),
    **{k: (v+'分组 · 调用、成功、失败、进行中、成本、智豆、待核算、匹配行及总行', 9)
       for k,v in zip(GROUPS, ('业务功能','模型','渠道','用户','调用步骤'))},
    'pages': ('分页 · 明细条数、唯一调用号、时间与金额匹配行', 3),
    'operations': ('操作号去重与按操作分组', 2),
    'tasks': ('原始调用入口与任务号联合去重', 1),
    'states': ('逐笔清点 · 成功、失败、进行中', 3),
    'cost': ('逐笔第三方成本与待核算笔数', 2),
    'credits': ('逐笔预计智豆与待核算笔数', 2),
    'tokens': ('输入、输出、未拆分 Token 及未拆分调用数', 4),
    'images': ('图片张数合计', 1),
    'daily': ('按日汇总 · 调用、成功、失败、进行中、成本、智豆、待核算', 7),
    'trend_calls': ('七日调用趋势', 7),
    'trend_officialCost': ('七日成本趋势', 7),
    'trend_estimatedCredits': ('七日预计智豆趋势', 7),
    'trend_rate': ('七日成功率 · 千分数，1001 表示无已结束调用', 7),
    'failed': ('失败钻取 · 失败数、总数、匹配明细、去重操作', 4),
    'pending': ('成本待核算明细与汇总', 2),
    'anonymous': ('匿名用户筛选', 4),
    'empty': ('无匹配结果与空卡片', 6),
    'reset': ('恢复今日、默认分组并清空条件', 5),
    'hours': ('北京时间 · 小时数与调用总和', 2),
    'month': ('近三十天 · 天数、操作、调用、成本、智豆', 5),
    'month_balance': ('近三十天分状态合计', 1),
    'historic': ('无操作号记录独立提示', 1),
    'month_pending': ('近三十天待核算钻取', 3),
    'unpriced_success': ('成功且成本待核算组合筛选', 3),
    'multi': ('同一操作多次调用去重', 4),
    'taskfilter': ('任务号筛选对应操作及成本', 4),
    'refresh': ('刷新标记与页面读数', 5),
}
OPTIONAL = {'multi','failed','taskfilter','historic','pending','month_pending','unpriced_success'}


def _valid(ok):
    if not ok:
        raise ValueError('本机回执不完整或版本不一致')


def compare(payload, now):
    _valid(isinstance(payload, dict) and set(payload)=={'version','build','at','end','checks','finished'})
    start, finish, checks = payload['at'], payload['finished'], payload['checks']
    _valid(type(payload['version']) is int and payload['version']==1 and payload['build']==BUILD)
    _valid(type(start) is int and type(finish) is int and now-30*web.DAY<start<=finish<=now+300000
           and finish-start<=1800000)
    _valid(isinstance(payload['end'],str) and date.fromisoformat(payload['end']).isoformat()==payload['end']
           and payload['end']==datetime.fromtimestamp(start/1000,timezone(timedelta(hours=8))).date().isoformat())
    _valid(isinstance(checks,dict) and checks.keys()<=SCHEMA.keys() and {'home','week','balance'}<=checks.keys())
    rows=[]
    for k,(title,n) in SCHEMA.items():
        if k not in checks:
            continue
        pair=checks[k]
        _valid(type(pair) is list and len(pair)==2 and all(type(a) is list and len(a)==n for a in pair))
        _valid(all(type(v) is str and re.fullmatch(r'(?:0|[1-9][0-9]{0,14})(?:\.[0-9]{1,12})?',v)
                   for a in pair for v in a))
        rows.append(dict(title=title, values=pair, match=list(map(Decimal,pair[0]))==list(map(Decimal,pair[1]))))
    if sum(r['match'] for r in rows[:3])<2:
        _valid(len(rows)==3)
    else:
        _valid(SCHEMA.keys()-OPTIONAL<=checks.keys())
        def left(key):
            return list(map(Decimal,checks[key][0]))
        week=left('week')
        _valid(week[1]>0)
        calls=week[1]
        _valid(calls==calls.to_integral())
        states=left('states')
        if states[1]:
            _valid('failed' in checks)
        if left('cost')[1]:
            _valid('pending' in checks)
        targets=[calls,*states,week[2],week[3]]
        cross=[
            (sum(states),calls), (left('balance')[0],calls),
            (left('operations')[0],week[0]), (left('cost')[0],week[2]), (left('credits')[0],week[3]),
            (left('month')[2],left('month_balance')[0]), (left('hours')[1],left('home')[1]),
            (left('trend_calls')[-1],left('home')[1]),
            *[(v,calls) for v in left('pages')],
            *[(sum(left(k)),target) for k,target in zip(('trend_calls','trend_officialCost','trend_estimatedCredits'),(calls,*week[2:]))],
            *[(v,t) for k in (*GROUPS,'daily') for v,t in zip(left(k),targets)]
        ]
        rows.append(dict(title='平台复算 · 汇总、明细、分组与逐日合计交叉核对',
                         match=all(a==b for a,b in cross),values=[[str(a),str(b)] for a,b in cross if a!=b][:4]))
    return dict(at=start, finished=finish, end=payload['end'], build=BUILD, rows=rows,
                missing=[SCHEMA[k][0] for k in SCHEMA if k not in checks],
                digest=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest())


def save(body):
    owner=require_ui_actor(permission='ui.view',app_id=APP)['user_id']
    require_ui_actor(permission='ui.execute',app_id=APP)
    result=compare(body,web.now_ms())
    with web._db() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('INSERT OR IGNORE INTO local_pc_usage(owner,digest,created,record) VALUES(?,?,?,?)',
                   (owner,result['digest'],web.now_ms(),json.dumps(result,ensure_ascii=False)))
        db.execute('DELETE FROM local_pc_usage WHERE created<? OR (owner=? AND rowid NOT IN '
                   '(SELECT rowid FROM local_pc_usage WHERE owner=? ORDER BY rowid DESC LIMIT 30))',
                   (web.now_ms()-30*web.DAY,owner,owner))
    return dict(digest=result['digest'])


def catalog(profile, scope, db):
    if not web._allowed(profile,APP) or (scope and scope!=SCOPE):
        return {}
    rows=db.execute('SELECT record FROM local_pc_usage WHERE owner=? AND created>=? ORDER BY rowid DESC LIMIT 5',
                    (profile['user_id'],web.now_ms()-web.DAY*30))
    return dict(**SCOPE,build=BUILD,keys=list(SCHEMA),history=[json.loads(r[0]) for r in rows])
