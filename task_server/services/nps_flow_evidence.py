"""Validate local NPS collector output. Counts are supporting evidence only."""
from collections import Counter
from datetime import datetime
import re


# Independent contract for deploy/web-acceptance/nps-qa.py, in sample order.
_SCOPE = (
    ('phone', 'stamp_home', 'stamp', 5),
    ('tablet', 'graffiti_home', 'graffiti', 6),
    ('phone', 'stamp_home', 'stamp', 9),
    ('phone', 'home', 'recommend', 10),
    ('tablet', 'home', 'recommend', 8),
    ('phone', 'ai_model_home', 'ai_model', 1),
    ('tablet', 'ai_model_home', 'ai_model', 9),
    ('tablet', 'stamp_home', 'stamp', 8),
    ('phone', 'cloisonne_home', 'cloisonne', 8),
    ('tablet', 'cloisonne_home', 'cloisonne', 7),
    ('phone', 'puzzle_home', 'puzzle', 6),
    ('tablet', 'puzzle_home', 'puzzle', 5),
    ('phone', 'sign_edit', 'sign', 7),
    ('tablet', 'sign_edit', 'sign', 10),
    ('phone', 'import_closed', 'import', 9),
    ('tablet', 'import_closed', 'import', 4),
    ('tablet', 'graffiti_edit', 'graffiti', 3),
    ('tablet', 'cad_work_home', 'cad_work', 2),
    ('tablet', 'cad_work_edit', 'cad_work', 8),
    ('tablet', 'pixel_model_edit', 'pixel_model', 9),
    ('tablet', 'sculptgl_home', 'sculptgl', 10),
    ('tablet', 'sculptgl_edit', 'sculptgl', 5),
)
_BATCH = re.compile(r'QA-NPS-[a-f0-9]{8}')
_MAX_INT = 2**53 - 1


def _require(ok):
    if not ok:
        # Never echo untrusted contents into the workbench or its logs.
        raise ValueError('invalid_nps_evidence')


def _fields(obj, names):
    _require(isinstance(obj, dict) and obj.keys() == set(names.split()))


def _number(n):
    return type(n) is int and 0 <= n <= _MAX_INT


def _events(events, paths, client, last=''):
    _require(isinstance(events, list) and len(events) == len(paths))
    for event, path in zip(events, paths):
        _fields(event, 'at path client http code')
        _require(event['path'] == path and event['client'] == client and
                 _number(event['http']) and event['http'] == 200 and event['code'] == '0')
        at = event['at']
        _require(isinstance(at, str) and len(at) == 25 and at.endswith('+08:00') and at >= last)
        try:
            last = datetime.fromisoformat(at).isoformat(timespec='seconds')
        except ValueError:
            raise ValueError('invalid_nps_evidence') from None
        _require(last == at)
    return last


def api_evidence(rows):
    """Require the identity checks and the entire successful QA matrix."""
    _require(isinstance(rows, list) and len(rows) == len(_SCOPE) + 1)
    _fields(rows[0], 'status events')
    _require(rows[0]['status'] == 'identity_matched')
    last = _events(rows[0]['events'], ('auth/phoneLogin', 'users/info'), 'phone')
    _require(isinstance(rows[1], dict) and isinstance(rows[1].get('sample'), str))
    batch = rows[1]['sample'][:-3]
    _require(_BATCH.fullmatch(batch))
    for i, (row, spec) in enumerate(zip(rows[1:], _SCOPE), 1):
        _fields(row, 'sample events client scene feature score shown version tag action exposed submitted status')
        _require(row['sample'] == f'{batch}-{i:02d}' and row['status'] == 'accepted' and
                 row['action'] == 'submit' and type(row['score']) is int and
                 (row['client'], row['scene'], row['feature'], row['score']) == spec and
                 all(row[k] is True for k in ('shown', 'exposed', 'submitted')))
        _require(isinstance(row['version'], str) and re.fullmatch(r'[0-9]{1,8}', row['version']) and
                 isinstance(row['tag'], str) and row['tag'].strip() and len(row['tag']) <= 40
                 and not re.search(r'\d{7}|[\r\n@]|https?:|Bearer ', row['tag'], re.IGNORECASE))
        last = _events(row['events'], ('nps/check', 'nps/exposure', 'nps/submit'), spec[0], last)
    return dict(batch=batch, count=len(_SCOPE), questions=len({s[2] for s in _SCOPE}),
                **Counter(s[0] for s in _SCOPE))


_APIS = ('overview', 'feedback/summary', 'feedback/page', 'rule/list', 'feedback/info')
_FLAGS = {'missing', 'unique', 'sameAccount', 'platform', 'action', 'question', 'location',
          'score', 'label', 'tag', 'version', 'whitelist'}
# Version 1 of nps.cjs + nps-page.cjs with the QA batch keyword. The number
# of checks alone is insufficient, since a repeated filter can hide a gap.
_FILTERS = ('platform_app', 'platform_pad', 'type_recommend', 'type_feature', 'feature_stamp', 'feature_doodle')
_SCORES = ('score_good', 'score_neutral', 'score_bad', 'score_closed')
_WIDTHS = {
    'overview_totals': 3, 'overview_submit_rate': 1,
    'top_features_count': 2, 'top_features_fields': 1, 'top_features_order': 2,
    'distribution_valid': 1, 'distribution_rates': 3, 'distribution_nps': 1, 'overview_sections': 3,
    'overview_feedback_totals': 2, 'detail_identity_platform_survey': 3,
    'feedback_row_count': 1, 'pagination': 2, 'feedback_rows': 1,
    'feedback_scores': 4, 'feedback_percent_nps': 4, 'trend_daily_submissions': 3,
    'overview_valid_and_closures': 2, 'recommend_nps': 1, 'reset_after_paging': 3,
    'empty_result': 3, 'empty_summary_unchanged': 5, 'empty_reset': 2,
    'keyword_total': 1, 'keyword_matches': 1, 'keyword_summary_unchanged': 5,
    'keyword_reset': 2, 'date_included': 2, 'date_control': 2,
    'rule_count': 2, 'page_cardinality_errors': 1, 'summary_balance_errors': 1,
    'detail_record_score': 1, 'api_overview_balance': 3, 'api_overview_cards': 3,
    'api_sample_matches': 1,
    **{'api_' + api.replace('/', '_'): 1 for api in _APIS},
    **{key + suffix: width for key in _FILTERS + _SCORES
       for suffix, width in (('_total', 1), ('_rows', 2), ('_reset', 4))},
    **{key + suffix: 4 for key in _FILTERS for suffix in ('_scores', '_percent_nps')},
    **{key + '_summary_unchanged': 8 for key in _SCORES},
}
_NOTES = {'pc_run', 'request_guard', 'origin', 'overview', 'top_features', 'overview_distribution',
          'feedback_navigation', 'feedback_cards', 'detail', 'trend', 'reset', 'empty', 'keyword',
          'dates', *_FILTERS, *_SCORES}


def _metrics(key, values):
    _require(key in _WIDTHS and isinstance(values, list) and len(values) == _WIDTHS[key])
    for i, value in enumerate(values):
        if key in ('overview_submit_rate', 'distribution_rates') or key.endswith('_nps') or (
                key.endswith('_summary_unchanged') and i >= 4):
            nps = i == len(values) - 1 and key not in ('overview_submit_rate', 'distribution_rates')
            _require(type(value) in (float, int) and (-100 if nps else 0) <= value <= 100)
        else:
            _require(_number(value))


def _checks(raw):
    checks = {}
    counts = dict(passed=0, failed=0, blocked=0, skipped=0)
    _require(isinstance(raw['checks'], list) and 0 < len(raw['checks']) <= len(_WIDTHS) + len(_NOTES))
    for item in raw['checks']:
        _require(isinstance(item, dict))
        key, status = item.get('key'), item.get('status')
        _require(isinstance(key, str) and key not in checks and isinstance(status, str) and status in counts)
        if status in ('blocked', 'skipped'):
            _fields(item, 'key status reason')
            _require((key in _NOTES or key in _WIDTHS) and isinstance(item['reason'], str)
                     and re.fullmatch(r'[a-z_]{1,64}', item['reason']))
        else:
            _fields(item, 'key status actual expected')
            _metrics(key, item['actual'])
            _metrics(key, item['expected'])
            equal = all(abs(a - b) < 1e-6 for a, b in zip(item['actual'], item['expected']))
            _require(equal == (status == 'passed'))
        counts[status] += 1
        checks[key] = item
    _fields(raw['counts'], 'passed failed blocked skipped')
    _require(all(_number(n) for n in raw['counts'].values()) and counts == raw['counts'])
    expected = ('failed' if counts['failed'] else 'blocked' if counts['blocked']
                else 'partial' if counts['skipped'] else 'passed')
    _require(raw['status'] == expected)
    return checks, counts


def _samples(samples, batch):
    _require(isinstance(samples, list) and len(samples) == len(_SCOPE))
    matched = 0
    for i, sample in enumerate(samples, 1):
        _fields(sample, 'sample matched mismatches')
        flags = sample['mismatches']
        _require(sample['sample'] == f'{batch}-{i:02d}' and isinstance(flags, list)
                 and len(flags) <= len(_FLAGS) and all(isinstance(s, str) and s in _FLAGS for s in flags)
                 and len(set(flags)) == len(flags) and ('missing' not in flags or flags == ['missing'])
                 and sample['matched'] is (not flags))
        matched += sample['matched']
    return matched


def _api_checks(raw, checks):
    apis = raw['apis']
    _require(isinstance(apis, dict) and apis.keys() == set(_APIS))
    for api, stat in apis.items():
        _fields(stat, 'calls success')
        calls, success = stat['calls'], stat['success']
        _require(_number(calls) and _number(success) and success <= calls)
        check = checks.get('api_' + api.replace('/', '_'), {})
        if calls:
            _require(check.get('actual') == [success] and check.get('expected') == [calls])
        else:
            _require(check.get('status') == 'blocked' and check.get('reason') == 'not_observed')
    _require(_number(raw['denied']) and bool(raw['denied']) == ('request_guard' in checks))
    if raw['denied']:
        _require(checks['request_guard']['status'] == 'blocked')


def pc_evidence(raw, batch):
    """Reconcile a PC receipt against an already validated, single QA batch."""
    _require(isinstance(batch, str) and _BATCH.fullmatch(batch) and isinstance(raw, dict))
    # nps.cjs returns this small receipt before it can attach the page listener.
    if raw.keys() == {'status', 'checks', 'counts'}:
        checks, counts = _checks(raw)
        _require(checks.keys() == {'pc_run'} and counts['blocked'] == 1
                 and checks['pc_run']['reason'] in ('login_or_data_required', 'already_running'))
        return dict(status='blocked', passed=0, failed=0, blocked=1, matched=0)
    _fields(raw, 'version requirement_id at finished status counts checks apis denied samplesChecked')
    _require(type(raw['version']) is int and raw['version'] == 1 and raw['requirement_id'] == '7227905793'
             and _number(raw['at']) and _number(raw['finished']) and 0 < raw['at'] <= raw['finished'])
    checks, counts = _checks(raw)
    _api_checks(raw, checks)
    matched = _samples(raw['samplesChecked'], batch)
    match = checks.get('api_sample_matches', {})
    _require(match.get('actual') == [matched] and match.get('expected') == [len(_SCOPE)])
    if raw['status'] == 'passed':
        _require(checks.keys() == _WIDTHS.keys())
        totals = checks['overview_totals']['actual']
        _require(totals[0] >= totals[1] >= totals[2] >= len(_SCOPE))
        for key, values in {
            'api_overview_balance': totals, 'api_overview_cards': totals,
            'overview_feedback_totals': totals[1:], 'feedback_row_count': [totals[1]],
            'feedback_rows': [totals[1]], 'keyword_total': [len(_SCOPE)],
            'rule_count': [11, 11], 'page_cardinality_errors': [0], 'summary_balance_errors': [0],
            'detail_record_score': [raw['apis']['feedback/info']['success']],
            'empty_result': [0, 0, 1], 'overview_sections': [1, 1, 1],
            'detail_identity_platform_survey': [1, 1, 1],
        }.items():
            _require(checks[key]['actual'] == values)
    return dict(status='blocked' if raw['status'] == 'partial' else raw['status'],
                passed=counts['passed'], failed=counts['failed'],
                blocked=counts['blocked'] + counts['skipped'], matched=matched)
