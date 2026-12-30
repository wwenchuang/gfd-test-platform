"""Environment requested by the operator, never proof of the live environment.

The Feishu build, reviewed smoke and requirement API paths are QA-only. A
production request must not be silently run against QA or expand those grants.
"""
import json
import re
import unicodedata

EXECUTION_INTENTS = frozenset(('run_tests', 'run_api_tests', 'regress_build'))
_PRODUCTION = r'(?:(?:线上|正式|生产)(?:环境)?|(?<![a-z])prod(?:uction)?(?![a-z]))'
_TEST = r'(?:测试环境|(?<![a-z])qa(?![a-z]))'
_REQUEST = re.compile(
    r'(?:(?:本次|本轮|此次))?(?:请)?(?:仅|只)?(?:需要|要求|务必)?'
    r'(?:(?:使用|采用|用|在|切到|切换到|跑|测|验证)|(?:(?:执行|目标|测试|运行)?环境[:=]))?'
    + _PRODUCTION + r'(?:进行)?(?:验证|执行|测试|回归|冒烟|跑一遍|跑|测)?')
_NEGATE = r'(?:不允许|严禁|禁止|不要|不用|不可|不在|不测|不跑|别|勿|无需|不能|不使用|不需要|不得|避免|未在)'
_EXCLUDED = re.compile(_NEGATE + r'(?:再|在|用|使用|切到|切换到|去|访问|跑|测)*' + _PRODUCTION
                       + '|' + _PRODUCTION + r'(?:强制)?(?:不生效|未生效|不测|不跑|不要测|不执行|禁止使用|无需测试)')
_UNKNOWN = 'test_environment_unconfirmed'


def is_qa_host(hostname):
    """An additional check on a trusted origin, never a substitute for its allowlist."""
    if not isinstance(hostname, str) or not re.fullmatch(r'[a-zA-Z0-9.-]+', hostname):
        return False
    labels = set(re.split('[.-]', hostname.lower()))
    return bool(labels & {'qa', 'test'}) and not labels.intersection({
        '', 'prod', 'production', 'online', 'staging', 'preview', 'preprod', 'live'})


def target(selection):
    """Absent legacy flags mean QA. Corrupt or new selectors never get a default."""
    if selection is None:
        return 'qa'
    if not isinstance(selection, dict) or selection.get('test_environment', 'qa') not in ('qa', 'production'):
        raise ValueError(_UNKNOWN)
    return selection.get('test_environment', 'qa')


def requested(note='', *, command='', title=''):
    """Recognize a standalone instruction. Do not treat a story title or PRD as one."""
    if not all(isinstance(v, str) for v in (note, command, title)):
        return None
    command = command.replace(title, '') if title else command
    text = unicodedata.normalize('NFKC', command + '\n' + note).lower()
    text = re.sub(r'[ \t]+', '', text)
    production = False
    for clause in filter(None, re.split(r'[,;。!\n]+', text)):
        if _REQUEST.fullmatch(clause):
            production = True
            continue
        # A reference to an existing production issue is not an instruction.
        rest = _EXCLUDED.sub('', clause)
        if (re.search(_NEGATE + r'(?:用|使用|在)?' + _TEST, rest)
                or re.search(r'预发(?:布)?环境|(?:目标|执行|测试|运行)?环境[:=](?!qa|测试)', rest)
                or re.search(r'(?:用|在|切到|测|跑|验证)' + _PRODUCTION, rest)
                or re.search(_PRODUCTION + r'(?:环境|上)?(?:也要|要|再|一起|都要|只|仅)?(?:测试|跑|执行|测|验证|冒烟|回归)', rest)
                or re.search(r'(?:线上|正式|生产)环境', rest)):
            return None
    if production:
        if (re.search(_TEST, re.sub(r'测试环境[:=]', '', text)) or _EXCLUDED.search(text)
                or re.search(r'如果|假如|是否|能否|比如|例如|示例|假设|[?]', text)):
            return None
        return 'production'
    return 'qa'


def qa_blocker(receipt, *, command='', note=None):
    """Validate both the current instruction and stored scope before QA-only effects."""
    plan = receipt.get('test_plan') or {}
    if not isinstance(plan, dict) or not isinstance(receipt.get('selection', {}), dict):
        return dict(status=_UNKNOWN)
    wanted = requested(plan.get('text', '') if note is None else note,
                       command=command, title=receipt.get('title', ''))
    try:
        choices = {target(obj) for obj in (receipt, receipt.get('selection', {}))
                   if 'test_environment' in obj}
    except ValueError:
        return dict(status=_UNKNOWN)
    if wanted is None or len(choices) > 1:
        return dict(status=_UNKNOWN)
    if wanted == 'production' or 'production' in choices:
        return dict(status='test_environment_mismatch', test_environment='production')
    return None


def readonly_qa_receipt(lines, metadata, attempt, build):
    # Only accept the Runner's preamble for this attempt, never the plan,
    # the selected build or fragments in the later business transcript.
    first = '只读核对当前安装版的接口、网页环境和登录状态'
    done = '已只读核验 QA 接口、网页环境及登录状态'
    # Overlay installation prefixes one receipt before the environment check.
    if lines and lines[0].startswith('WORKBENCH_OVERLAY ') and metadata.get('design_case') == 'overlay-smoke':
        try:
            receipt = json.loads(lines[0].split(' ', 1)[1])
        except (ValueError, RecursionError):
            return None
        if (not isinstance(receipt, dict) or receipt.get('verified') is not True
                or not attempt.get('device_id') or receipt.get('device') != attempt['device_id']
                or any(not build.get(k) or receipt.get(field) != build[k] for field, k in
                       [('message_id','build_id'), ('package','package'), ('version','version_name'), ('code','version_code')])):
            return None
        lines = lines[1:]
    if not lines or lines[0] != first or done not in lines:
        return None
    if not metadata.get('qa_account_mask'):
        return done
    account_checks = ('已核对指定账号显示的手机号首三位和末四位',
                      'iPhone 仅显示手机号前 3 后 2 位，已匹配并使用本次登录确认')
    matches = [line for line in lines[1:lines.index(done)] if line in account_checks]
    return done + '；' + matches[0] if len(matches) == 1 else None


def missing_readback(batch):
    """Do not certify a passing attempt with only a requested target or an earlier receipt."""
    selection = batch.get('selection') or {}
    required = selection.get('qa_environment_check_only') is True
    snapshots = {s['snapshot_id']: s.get('metadata') or {} for s in batch.get('snapshots') or [] if s.get('snapshot_id')}
    if not required and not any(meta.get('qa_observe') for meta in snapshots.values()):
        return False
    if selection.get('runtime_environment') != 'qa' or not batch.get('case_attempts'):
        return True
    for attempt in batch['case_attempts']:
        if attempt.get('status') != 'passed':
            continue
        meta = snapshots.get(attempt.get('snapshot_id'))
        if meta is None:
            return True
        lines = str((attempt.get('result') or {}).get('stdout') or '').splitlines()
        if not readonly_qa_receipt(lines, meta, attempt, selection.get('expected_build') or {}):
            return True
    return False
