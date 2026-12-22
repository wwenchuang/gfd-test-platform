"""Join reviewed scenario definitions to the exact requirement material before dispatch."""
import hashlib
import json
import re

from .requirement_api_scenarios import validate_design_item, validate_scenarios


def _key(item):
    raw = json.dumps(item, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return 'API-' + hashlib.sha256(raw.encode()).hexdigest()[:20]


def _items(draft):
    points = {p['id']: p for p in draft.get('points', [])}
    seen = set()
    for case in draft.get('cases', []):
        inputs = case.get('api_scenarios', [])
        if not inputs and (case.get('plan') or {}).get('kind') == 'api':
            refs = case.get('source_refs') or [ref for pid in case['point_ids'] for ref in points[pid]['refs']]
            # A legacy API case still has to be reviewed, even if a newer model did not tag it.
            inputs = [dict(kind='normal', source_ref=next((r for r in refs if r.startswith('P')), ''),
                           **{k: case[k] for k in ('title', 'precondition', 'steps', 'expected')})]
        for raw in inputs:
            item = validate_design_item(raw)
            identifier = _key(item)
            if identifier not in seen:
                seen.add(identifier)
                yield dict(item, id=identifier, status='unmapped')


def review(source, draft, rule):
    """Describe design vs mapping. A mapping alone is never an execution result."""
    source_id = source.get('id')
    view = dict(source_id=source_id, items=[], gaps=[], reason='')

    def gap(message, reason='api_scenarios_mismatch'):
        view['gaps'].append(message)
        view['reason'] = reason
        return view

    try:
        view['items'] = list(_items(draft))
    except (KeyError, TypeError, ValueError, AttributeError):
        return gap('请核对接口用例的前置、操作、业务预期和正文依据。')
    if not isinstance(rule, dict):
        rule = {}
    if rule.get('applicable') is False:
        if view['items'] or rule.get('scenarios') or rule.get('baseline_ids') or not str(rule.get('reason') or '').strip():
            return gap('设计包含接口核对项或缺少豁免依据，请复核本版接口范围。')
        return view
    if not rule.get('scenarios'):
        return gap('请把本版接口场景关联到已评审的 QA 基线和业务断言。', 'api_scenarios_required')
    if not re.fullmatch('[a-f0-9]{64}', source_id or '') or rule.get('material_source_id') != source_id:
        return gap('需求材料已变化或尚未绑定，请按当前材料重新核对接口用例。')
    try:
        approved = validate_scenarios(rule)
    except ValueError:
        return gap('请核对每个场景与基线、断言的对应关系，避免漏项和重复。')
    refs = {c['id'] for c in source.get('clauses') or [] if isinstance(c, dict) and isinstance(c.get('id'), str)}
    if any(s['source_ref'] not in refs for s in approved):
        return gap('有接口用例无法追溯到本次需求正文。')
    by_id = {s['id']: s for s in approved}
    for item in view['items']:
        mapped = by_id.pop(item['id'], {})
        if all(mapped.get(k) == v for k, v in item.items() if k != 'status'):
            item.update(status='mapped', baseline_id=mapped['baseline_id'], assertion_path=mapped['assertion_path'])
    # Reviewed additional checks may cover risks the model did not identify.
    for row in by_id.values():
        view['items'].append(dict(row, status='mapped'))
    missing = sum(row['status'] != 'mapped' for row in view['items'])
    if missing:
        return gap(f'还有 {missing} 个接口场景没有匹配本版已评审的断言。')
    return view
