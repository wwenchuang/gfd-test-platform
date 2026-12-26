"""Risk-based design for short Feishu inputs. Never issue a formal PRD audit."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import re
import time

from . import requirement_design_model as engine
from .requirement_api_scenarios import validate_design_item
from .requirement_coverage import placeholder_expected
from .requirement_design_progress import note
from .short_design_context import TITLE, DESCRIPTION

VERSION = 'short-design.v2'
MAX_CALLS = 12
PLAN = """独立分析材料，不生成用例。平台已有 core 列表，补充还遗漏的实质风险，不重复。拆解对象和动作，识别要复用的历史方法。extra 仅列可用现有材料判定的风险。不要引入新设备、新功能、未明确的技术解释或策略，请将这些列入 questions。
只返回 JSON {"objects":["对象与动作"],"extra":[{"source":"P1","goal":"可检验风险"}],"questions":["需澄清的产品事实"]}。没有新增风险返回空 extra。"""
DRAFT = """逐个遍历本批 goals。为每个编号提供针对该目标的可执行步骤和可独立验证的结果，不能省略，不为未确认能力编造结果。不同场景分开，同一动作和结果去重。明确比较基准、前后变化和检查对象。
只返回 JSON {"items":[{"goal":"G1","title":"场景名称","precondition":"适用条件及对照数据","steps":["操作","核对动作"],"expected":"具体且可观察的结果"}],"questions":["需产品确认的决策"]}。
用给出的完整 G 编号，不要自行编号，不要返回平台、接口、用例计划及任何额外字段。对无法判断的具体表现只问问题，不要写入预期。"""
REVIEW = """你是独立审核人，只审核本次 cases，不参考生成者的自评。case 字段必须逐字复制用例的 id，保留 B 和 R 前缀，不能使用目标编号。逐个核对 goals 中每个编号且恰好一次。必须从同一条用例看到操作和明确结果，核对实际对象，不能凭标题、触发成功或资料引用判已覆盖。只读接口目标必须有 api 用例。风险假设可以作为明确的条件测试，不能强行要求未承诺的字段、控件、具体失败策略或参数。检查全部用例，所有明显杜撰、重复、矛盾、空泛的用例列为 objections。
只返回 JSON {"checks":[{"goal":"G1","case":"C1","quote":"从该用例expected逐字摘取有区分力的连续片段","gap":""}],"objections":[{"case":"C3","reason":"异议"}]}。
不要跨目标重复使用同一条用例的同一段引文。未覆盖时 case、quote 填空字符串，gap 填原因。没有异议返回空数组。"""


def inventory(source):
    goals = []
    for clause in source['clauses']:
        text = clause['text'].removeprefix(TITLE).removeprefix(DESCRIPTION)
        parts = list(dict.fromkeys(p.strip() for p in re.split(r'[+＋、；\n]', text) if p.strip())) or [text]
        def add(label, kind='risk'):
            goals.append(dict(source=clause['id'], goal=label, kind=kind))
        for part in parts:
            add(part + ' · 正向验证，依据独立样本核对结果', 'objective')
        if len(parts) > 1:
            add('组合使用时逐一核对对象与结果的对应关系')
        if re.search(r'识别|适配|绑定|切换|读取|匹配|配对',text):
            for item in ('更换对象后旧结果失效并能切回', '已有兼容对象的原流程回归',
                         '重复操作的一致性', '快速切换或延迟响应不覆盖当前状态',
                         '重连或退出重进后的状态核对', '不同对象或设备之间的结果隔离'):
                add(item)
        if re.search(r'rfid|标签|读卡|扫码|条码|二维码', text, re.I):
            if len(parts)>1:
                add('若两者有关联，样品与标识信息不一致时不能悄悄错配')
            for item in ('缺少识别介质', '介质损坏无法读取', '可读取但无对应映射', '读取失败后恢复有效样品'):
                add(item)
        if re.search(r'接口|服务端|同步|上报|绑定|识别|rfid|耗材|订单', text, re.I):
            add('若依赖服务端，核对当前业务对象与客户端结果一致性', 'api')
            add('若依赖服务端，核对异常或旧数据不能被当作本次成功', 'api')
    return goals


def _parse_plan(response, core):
    allowed = {g['source'] for g in core}
    rows = list(core)
    for g in engine._array(response, 'extra', None):
        text = engine._string(g,'goal',240)
        if g.get('source') not in allowed:
            raise ValueError('invalid_source')
        if not any(r['source']==g['source'] and r['goal']==text for r in rows):
            rows.append(dict(source=g['source'], goal=text, kind='risk'))
    objects = engine._strings(response, 'objects', None)
    if not objects:
        raise ValueError('missing_objects')
    return objects, [dict(g,id=f'G{i}') for i,g in enumerate(rows,1)], engine._strings(response,'questions',None)


def _draft(response, source, manifest, rows, prefix=''):
    if any(set(c).intersection(('api_scenarios','scripts','navigation')) for c in response['cases']):
        raise ValueError('invalid_short_plan')
    value = engine._validated_draft(response, manifest, normalize_duplicates=True)
    if not value['cases'] or value['checks']['cases_without_plan'] or value['checks']['uncovered_point_ids']:
        raise ValueError('incomplete_draft')
    refs = {}
    for p in value['points']:
        p['id'] = prefix + p['id']
        refs[p['id']] = p['refs']
    for c in value['cases']:
        c['id'] = prefix + c['id']
        c['point_ids'] = [prefix + key for key in c['point_ids']]
        if c['plan']['kind']=='api':
            c['plan']['platforms'] = ['service']
            scenario = {k:c[k] for k in ('title','precondition','steps','expected')}
            c['api_scenarios'] = [validate_design_item(dict(scenario, source_ref=refs[c['point_ids'][0]][0],
                kind='negative' if re.search('失败|异常|超时|失效|无效|旧数据', c['title']) else 'consistency'))]
    return {key:value[key] for key in ('points','cases','questions')}


def _compose(reply, goals, source, manifest, rows, prefix, issues):
    """Only authored content comes from the model. Bind plans and references here."""
    by_goal = {g['id']:g for g in goals}
    out = dict(points=[], cases=[], questions=engine._strings(reply,'questions',None))
    for index, row in enumerate(engine._array(reply,'items',None),1):
        gid = row.get('goal') if isinstance(row,dict) else None
        if not isinstance(gid,str) or gid not in by_goal:
            issues.append(dict(item=index, reason='invalid_goal'))
            continue
        goal = by_goal[gid]
        try:
            fields = engine._case_content(row)
            api = goal['kind']=='api'
            plan = dict(kind='api' if api else 'manual', platforms=['service' if api else 'unknown'],
                        evidence='只读记录与本次样本的对照' if api else '操作前后记录与独立对照样本',
                        prerequisites=['确认存在对应服务端交互并取得只读权限'] if api else ['确认适用设备及客户端范围'])
            item = dict(points=[dict(id='T'+str(index),title=goal['goal'],expected=fields['expected'],
                                     refs=[goal['source']])], questions=[],
                        cases=[dict(fields,id='C'+str(index),point_ids=['T'+str(index)],plan=plan)])
            checked = _draft(item,source,manifest,rows,prefix)
        except (ValueError, TypeError, KeyError) as exc:
            code = str(exc)
            issues.append(dict(item=index,goal=gid,reason=code if re.fullmatch('[a-z_]{1,60}',code) else 'invalid_item'))
            continue
        out['points'].extend(checked['points'])
        out['cases'].extend(checked['cases'])
    if not out['cases']:
        raise ValueError('empty_batch')
    return out


def _check_case(case, text):
    """Check a proposed action separately from unconfirmed assertions."""
    steps = ' '.join(case['steps'])
    expected = case['expected']
    proof = steps + ' ' + expected
    for step in case['steps']:
        for action in re.finditer(r'(?:发起|开始|执行|启动|提交|下发|点击|尝试|确认|立即|进行|实际|触发|直接|继续)[“「\s]*(?:打印|支付|付款|删除|写卡|解绑)|(?:^|[，。；])\s*(?:打印|写卡|解绑|付款|删除)',step):
            if not re.search(r'(?:禁止|不可|不要|不得|不能|不|未|避免|无需|仅查看|不允许)\s*$',step[:action.start()]):
                return '含可能实际执行的操作，限只读核对，不要执行该步骤'
    for term in ('视觉识别','光学传感器','扫描波点','自动调整','写入标签','库存扣减'):
        if term in proof and term not in text:
            return '材料没有说明该实现方式或行为 · '+term
    for term in ('剩余量','剩余重量','剩余克数','卡槽','芯片ID','批次号','颜色自动匹配','状态更新为'):
        if term.lower() in expected.lower() and term.lower() not in text.lower():
            return '预期引入未经材料确认的字段或行为 · '+term
    for bound in re.findall(r'\d+(?:\.\d+)?\s*(?:毫秒|秒|分钟|小时|ms\b|s\b)',expected):
        if bound not in text:
            return '缺少时限依据 · '+bound
    if '切回' in case.get('_goal','') and not re.search(r'切回|换回|装回|重新装入|再次装入|重新放入|再次放入|恢复原|切换回|再换成|再插入|回到原|→\s*[AaＡ]',steps):
        return '只验证了更换，缺少切回原对象的动作和结果'
    return ''


def safety_notes(source, result):
    """Read-only findings against archived drafts. Never rewrite past scores or cases."""
    text = ' '.join(c['text'] for c in source['clauses'])
    points = {p['id']:p['title'] for p in result['points']}
    findings = {}
    for c in result['cases']:
        goal = ' '.join(points.get(k,'') for k in c['point_ids'])
        problem = _check_case(dict(c,_goal=goal),text)
        if problem:
            findings[c['id']] = problem
    return findings


def _review(reply, goals, result, source):
    cases = {c['id']:c for c in result['cases']}
    objections = {}
    for obj in engine._array(reply,'objections',None):
        cid = engine._string(obj,'case')
        if cid not in cases:
            raise ValueError('invalid_review_case')
        objections[cid] = engine._string(obj,'reason')
    seen = set()
    for key, c in cases.items():
        proof = re.sub(r'\s+','',' '.join(c['steps']) + c['expected'])
        if proof in seen or placeholder_expected(c) or re.fullmatch('(?:显示|识别|读取|操作|请求)?(?:正常|成功|正确)[。！]?',c['expected']):
            objections[key] = '重复操作与结果或缺少可区分的断言'
        seen.add(proof)
    objections.update(safety_notes(source,result))
    by_id = {}
    for row in engine._array(reply,'checks',None):
        key = engine._string(row,'goal')
        if key in by_id:
            raise ValueError('duplicate_goal')
        by_id[key] = row
    if set(by_id) != {g['id'] for g in goals}:
        raise ValueError('incomplete_review')
    checks = []
    used = set()
    for goal in goals:
        r = by_id[goal['id']]
        cid, quote = r.get('case') or '', r.get('quote') or ''
        gap = r.get('gap') or ''
        if not isinstance(gap,str) or not isinstance(cid,str) or not isinstance(quote,str):
            cid, quote, gap = '', '', '无效审核回执'
        case = cases.get(cid)
        if cid and (not case or goal['source'] not in case['source_refs'] or len(quote.strip())<2
                    or quote not in case['expected'] or
                    (goal['kind']=='api') != bool(case.get('api_scenarios'))):
            gap = '用例编号、原文、预期引用或接口类型不匹配'
        if cid and not gap and (cid,quote.strip()) in used:
            gap = '请为该场景提供独立的预期依据'
        if cid and not gap:
            used.add((cid,quote.strip()))
        if cid in objections:
            gap = objections[cid]
        if not cid and not gap.strip():
            gap = '未提供可核对的用例'
        checks.append(dict(goal, case=cid if not gap else '', quote=quote if not gap else '', gap=gap))
    return dict(checks=checks, objections=objections, covered=sum(bool(r['case']) for r in checks), total=len(goals))


def _merge(base, extra, remove):
    remaining = [c for c in base['cases'] if c['id'] not in remove]
    keep = {pid for c in remaining for pid in c['point_ids']}
    return dict(cases=remaining + extra['cases'], points=[p for p in base['points'] if p['id'] in keep]+extra['points'],
                questions=list(dict.fromkeys(base['questions'] + extra['questions'])))


def generate(source, manifest, rows, model, input_hash, start, started_at):
    from .ai_skill_service import load_ai_skill_prompt
    skill = load_ai_skill_prompt('workbench_short_design')
    if not skill.strip():
        raise ValueError('short_skill_unavailable')
    context = source.get('_short_context', {})
    hints = context.get('hints', [])
    catalog = context.get('catalog', {'status':'unavailable','items':[]})
    info = dict(title=source['title'], clauses=source['clauses'],
                methods=[h['method'] for h in hints])
    issues = []
    calls, repairs = [], []
    def ask(stage, prompt, data, parse):
        payload = dict(info, **data)
        for attempt in range(2):
            log = dict(stage=stage)
            budget = engine._RUN_BUDGET.get()
            if budget and budget['limit'] is not None and budget['used'] >= budget['limit']:
                raise ValueError('model_call_budget')
            calls.append(log)
            try:
                response, receipt, request = engine._request_model(model,
                    [dict(type='text', text=engine._json(payload))], system_prompt=skill+'\n'+prompt)
                log.update(request_id=engine._metadata_string(request or receipt.get('request_id')),
                           usage=receipt.get('usage') or {})
                return parse(response)
            except (ValueError, TypeError, KeyError, AttributeError) as exc:
                code = str(exc) if re.fullmatch('[a-z_]{1,60}',str(exc)) else 'invalid_response'
                log['error'] = code
                if attempt or code.startswith(('model_http','model_call_budget','missing_key')):
                    raise
                payload['format_correction'] = code + ' 请按要求返回完整 JSON，逐字核对编号与引用。'
    core = inventory(source)
    objects, goals, questions = ask('plan', PLAN, dict(core=core), lambda obj:_parse_plan(obj,core))
    def write_batches(targets, iteration=0, prior=None, bad=None):
        answer = dict(points=[], cases=[], questions=[])
        stage = 'repairing' if iteration else 'draft'
        for offset in range(0,len(targets),8):
            batch = targets[offset:offset+8]
            prefix = (f'R{iteration}_' if iteration else '') + (f'B{offset}_' if offset else '')
            payload = dict(goals=batch,objects=objects)
            budget = engine._RUN_BUDGET.get()
            if answer['cases'] and budget and budget['limit'] is not None and budget['used']+1>=budget['limit']:
                issues.extend(dict(goal=g['id'], reason='budget_reserved_for_review') for g in targets[offset:])
                break
            if prior:
                rejected_goals = {g['goal'] for g in batch}
                relevant = {p['id'] for p in prior['points'] if p['title'] in rejected_goals}
                rejected = [c for c in prior['cases'] if c['id'] in bad and relevant.intersection(c['point_ids'])]
                payload['objections'] = {c['id']:bad[c['id']] for c in rejected}
                payload['rejected'] = rejected
                payload['previous_titles'] = [c['title'] for c in prior['cases'] if c['id'] not in bad]
            try:
                prompt = DRAFT
                if prior:
                    prompt += '本批仅修复 goals 列出的缺口，逐一按原目标设计，避免复述其他目标。修正异议，不复用有问题的步骤和预期。'
                piece = ask(stage,prompt, payload, lambda obj:_compose(obj,batch,source,manifest,rows,prefix,issues))
            except ValueError as exc:
                if str(exc).startswith(('model_call_budget','model_http','missing_key')):
                    if answer['cases']:
                        issues.extend(dict(goal=g['id'],reason='batch_unavailable') for g in targets[offset:])
                        break
                    raise
                issues.extend(dict(goal=g['id'],reason='batch_unavailable') for g in batch)
                continue
            answer = _merge(answer,piece,{})
        if targets and not answer['cases']:
            raise ValueError('empty_batch')
        return answer
    draft = write_batches(goals)
    draft['questions'] = list(dict.fromkeys(questions + draft['questions']))
    original = deepcopy(draft)
    result = engine._compile_design(draft,source,manifest,rows)
    audit, rounds = None, []
    def review(value, stage):
        note(stage)
        evidence = [{k:c[k] for k in ('id','title','precondition','steps','expected','plan','source_refs')}
                    for c in value['cases']]
        return ask(stage, REVIEW, dict(goals=goals,cases=evidence),lambda obj:_review(obj,goals,value,source))
    try:
        audit = review(result,'checking')
        rounds.append(audit)
        for i in range(2):
            missing = [g for g in audit['checks'] if not g['case']]
            if not missing and not audit['objections']:
                break
            note('repairing')
            bad = audit['objections']
            budget = engine._RUN_BUDGET.get()
            if missing and budget and budget['limit'] is not None and budget['used']+2>budget['limit']:
                issues.append(dict(reason='insufficient_recheck_budget'))
                break
            extra = write_batches(missing,i+1,draft,bad)
            combined = _merge(draft, extra, bad)
            candidate = engine._compile_design(combined,source,manifest,rows)
            if not candidate['cases']:
                raise ValueError('empty_revision')
            checked = review(candidate,'rechecking')
            rounds.append(checked)
            old = {r['id'] for r in audit['checks'] if r['case']}
            new = {r['id'] for r in checked['checks'] if r['case']}
            kept = {c['id'] for c in draft['cases']} - set(bad)
            accept = (new >= old and not kept.intersection(checked['objections']) and
                      (new != old or len(checked['objections']) < len(bad)))
            repairs.append(dict(reason='场景补写后全量复核', accepted=accept, audit_completed=True,
                                resolved=len(new-old), introduced=len(old-new)))
            if accept:
                audit, result, draft = checked, candidate, combined
    except (ValueError, TypeError, KeyError, AttributeError, RuntimeError, TimeoutError, OSError):
        repairs.append(dict(reason='场景复核回执无效，保留上一份草稿',accepted=False,audit_completed=False))
    complete = bool(audit and not audit['objections'] and audit['covered']==audit['total'] and
                    (not repairs or repairs[-1]['accepted']))
    if not complete:
        result['checks'].update(partial=True, draft_complete=False)
        result['questions'].append('场景审核尚有缺口或回执无效，请先核对原稿和审核记录。')
    result['questions'].append('标题或短描述只能用于设计。风险推导和接口候选需逐项核对适用性，未执行业务测试。')
    result['evidence'] = dict(requested_model=model,model=model,request_id=calls[0].get('request_id'),
        started_at=started_at,completed_at=datetime.now(timezone.utc).isoformat(),elapsed_ms=round((time.monotonic()-start)*1000),
        input_sha256=input_hash,source_manifest=manifest,prototype_sha256={},prompt_version=VERSION,repairs=repairs,
        usage={k:sum(log.get('usage',{}).get(k,0) for log in calls if type(log.get('usage',{}).get(k)) is int)
               for k in ('total_tokens','prompt_tokens','completion_tokens')},
        scenario_review=dict(objects=objects,validation_issues=issues,skill_sha256=hashlib.sha256(skill.encode()).hexdigest(),calls=calls,
            history=[{k:h[k] for k in ('kind','title','ref') if k in h} for h in hints],
            unavailable=context.get('unavailable',[]),catalog=catalog,rounds=rounds,final=audit,
            initial=original,complete=complete))
    return result
