"""Resolve a requirement's declared test scope without inferring it from past runs."""
from . import requirement_api_command
from .feishu_requirement_sync import _value
from .requirement_qa_report import planning_version

MOBILE = ('android', 'ios')
_LABELS = {'android': 'android', '安卓': 'android', 'ios': 'ios', 'api': 'api', '接口': 'api'}


def field_keys(schema):
    return [key for key, field in schema.items() if field.get('field_name') in {'平台', '测试平台'}
            and not field.get('is_obsoleted')]


def _platforms(raw):
    if not isinstance(raw, list):
        raw = [raw]
    selected = set()
    for option in raw:
        if isinstance(option, dict):
            option = option.get('label') or option.get('value')
        key = _LABELS.get(option.strip().casefold()) if isinstance(option, str) else None
        # Partial recognition must not silently exclude another target.
        if not key:
            return None
        selected.add(key)
    return selected or None


def _pending(reason, state='unknown', *, api=None):
    return dict(status=state, source='unconfirmed', required_platforms=['api'] if api == 'required' else [],
                reason=reason, api=api or state)


def conflicting_sources():
    return _pending('同一需求返回了不同的测试范围。', 'conflict')


def _confirmed(selected, source, api):
    if 'api' in selected:
        if api == 'not_applicable':
            return _pending('需求明确包含接口，但本版接口策略标记为不适用。', 'conflict')
        api = 'required'
    required = [platform for platform in MOBILE if platform in selected]
    if api == 'required':
        required.append('api')
    reason = {'feishu': '以当前飞书需求的平台字段为准。', 'policy': '以本版已确认的需求范围为准。',
              'feishu_policy': '飞书平台与需求配置一致。'}[source]
    if api == 'unknown':
        reason += '本版接口范围待确认。'
    return dict(status='confirmed', source=source, required_platforms=required, api=api, reason=reason)


def resolve(row, schema, policy, version):
    """Only an unambiguous current Feishu selection or a version-bound rule can exclude a side."""
    if planning_version(row) != str(version):
        return _pending('需求没有唯一匹配的规划版本。')
    policy = policy if isinstance(policy, dict) else {}
    api = requirement_api_command.joint_applicability(policy, version_id=str(version))
    keys = field_keys(schema)
    if len(keys) > 1:
        return _pending('飞书存在多个平台字段，需确认使用哪一项。', 'conflict')
    fields = row.get('fields') or []
    if keys and sum(f.get('field_key') == keys[0] for f in fields if isinstance(f, dict)) > 1:
        return _pending('同一需求返回了多组平台值。', 'conflict')
    value = _value(fields, keys[0]) if keys else None
    selected = _platforms(value)
    if value and not selected:
        return _pending('飞书平台包含尚未识别的选项。', api=api)
    pinned = policy.get('planning_version_id')
    if pinned is not None and str(pinned) != str(version):
        return _pending('需求配置属于其他版本。')
    requested = policy.get('required_platforms')
    configured = _platforms(requested) if isinstance(requested, list) else None
    if requested and not configured:
        return _pending('需求配置的平台范围尚未核实。', api=api)
    if selected and configured and selected.intersection(MOBILE) != configured.intersection(MOBILE):
        return _pending('飞书平台与需求配置不一致。', 'conflict')
    if not selected and (not configured or pinned is None):
        return _pending('未取得当前版本明确的测试平台。', api=api)
    source = 'feishu_policy' if selected and configured else 'feishu' if selected else 'policy'
    return _confirmed(selected or configured, source, api)


def for_report(row):
    """The version collector passes resolved scopes. Direct callers may pass a frozen row."""
    scope = row.get('scope')
    if isinstance(scope, dict) and scope.get('status') in {'confirmed', 'unknown', 'conflict'}:
        if scope['status'] != 'confirmed' or _platforms(scope.get('required_platforms')):
            return scope
    required = row.get('required_platforms')
    selected = _platforms(required) if isinstance(required, list) else None
    return _confirmed(selected, 'policy', 'unknown') if selected else _pending('本版测试范围待确认。')
