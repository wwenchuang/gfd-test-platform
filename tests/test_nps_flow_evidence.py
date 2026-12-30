"""Offline receipts only. No account, browser, device or QA connection."""
from pathlib import Path
import runpy
import unittest

from task_server.services.nps_flow_evidence import api_evidence, pc_evidence

BATCH = 'QA-NPS-abcde123'
SCOPE = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'deploy/web-acceptance/nps-qa.py'))['SCOPE']


def api_rows():
    def events(client, *paths):
        return [dict(at='2026-12-30T12:00:00+08:00', path=p, client=client, http=200, code='0') for p in paths]

    rows = [dict(status='identity_matched', events=events('phone', 'auth/phoneLogin', 'users/info'))]
    for i, (client, scene, feature, score) in enumerate(SCOPE, 1):
        rows.append(dict(sample=f'{BATCH}-{i:02d}', client=client, scene=scene, feature=feature, score=score,
                         version='1', tag='本机样本', action='submit', status='accepted',
                         shown=True, exposed=True, submitted=True,
                         events=events(client, 'nps/check', 'nps/exposure', 'nps/submit')))
    return rows


def pc_receipt():
    apis = {k: dict(calls=n, success=n) for k, n in
            [('overview', 2), ('feedback/summary', 25), ('feedback/page', 40), ('rule/list', 1), ('feedback/info', 1)]}
    scores, percents = [40, 10, 10, 20], [25, 25, 50, -25]
    metrics = dict(overview_totals=[50, 50, 40], overview_submit_rate=[80],
                   top_features_count=[5, 1], top_features_fields=[5], top_features_order=[1, 5],
                   distribution_valid=[20], distribution_rates=percents[:3], distribution_nps=[-25],
                   overview_sections=[1, 1, 1], overview_feedback_totals=[50, 40],
                   detail_identity_platform_survey=[1, 1, 1], feedback_row_count=[50],
                   pagination=[5, 50], feedback_rows=[50], feedback_scores=scores, feedback_percent_nps=percents,
                   trend_daily_submissions=[2, 2, 2], overview_valid_and_closures=[20, 10], recommend_nps=[-25],
                   reset_after_paging=[1, 50, 10], empty_result=[0, 0, 1], empty_summary_unchanged=scores + [-25],
                   empty_reset=[50, 10], keyword_total=[22], keyword_matches=[22],
                   keyword_summary_unchanged=scores + [-25], date_included=[22, 10], date_control=[0, 0],
                   keyword_reset=[50, 10], rule_count=[11, 11], page_cardinality_errors=[0],
                   summary_balance_errors=[0], detail_record_score=[1], api_overview_balance=[50, 50, 40],
                   api_overview_cards=[50, 50, 40], api_sample_matches=[22])
    for name, stat in apis.items():
        metrics['api_' + name.replace('/', '_')] = [stat['calls']]
    for name in ('platform_app', 'platform_pad', 'type_recommend', 'type_feature', 'feature_stamp', 'feature_doodle'):
        metrics[name + '_total'] = [25]
        metrics[name + '_rows'] = [10, 10]
        metrics[name + '_scores'] = [20, 5, 5, 10]
        metrics[name + '_percent_nps'] = percents
        metrics[name + '_reset'] = [50, 10, 1, 1]
    for name, count in zip(('score_good', 'score_neutral', 'score_bad', 'score_closed'), (10, 10, 20, 10)):
        metrics[name + '_total'] = [count]
        metrics[name + '_rows'] = [10, 10]
        metrics[name + '_summary_unchanged'] = scores + percents
        metrics[name + '_reset'] = [50, 10, 1, 1]
    checks = [dict(key=k, actual=v[:], expected=v[:], status='passed') for k, v in metrics.items()]
    samples = [dict(sample=f'{BATCH}-{i:02d}', matched=True, mismatches=[]) for i in range(1, 23)]
    return dict(version=1, requirement_id='7227905793', at=1800000000000, finished=1800000010000,
                status='passed', counts=dict(passed=87, failed=0, blocked=0, skipped=0),
                checks=checks, samplesChecked=samples, apis=apis, denied=0)


class NpsEvidenceTests(unittest.TestCase):
    def test_complete(self):
        result = api_evidence(api_rows())
        self.assertEqual(result, dict(batch=BATCH, count=22, phone=8, tablet=14, questions=11))
        self.assertEqual(pc_evidence(pc_receipt(), result['batch']),
                         dict(status='passed', passed=87, failed=0, blocked=0, matched=22))

    def test_api_requires_ordered_scope_and_successful_events(self):
        for mutate in (
            lambda rows: rows.pop(),
            lambda rows: rows[0].update(status='blocked'),
            lambda rows: rows[0]['events'].reverse(),
            lambda rows: rows[1].update(sample='other-01'),
            lambda rows: rows[2].update(sample=rows[1]['sample']),
            lambda rows: rows[3].update(scene='home'),
            lambda rows: rows[6].update(score=True),
            lambda rows: rows[7].update(shown=1),
            lambda rows: rows[8].update(submitted=False),
            lambda rows: rows[9].update(action='close'),
            lambda rows: rows[10].update(tag=''),
            lambda rows: rows[10].update(tag='Bearer private'),
            lambda rows: rows[11]['events'][1].update(client='tablet'),
            lambda rows: rows[12]['events'][0].update(code='1'),
            lambda rows: rows[13]['events'][0].update(http=500),
            lambda rows: rows[14]['events'][0].update(at='2026-12-30T10:00:00+08:00'),
            lambda rows: rows[15].update(events=[None] * 3),
            lambda rows: rows[16].update(unexpected='private'),
        ):
            rows = api_rows()
            mutate(rows)
            with self.subTest(mutate=mutate), self.assertRaisesRegex(ValueError, '^invalid_nps_evidence$'):
                api_evidence(rows)

    def test_pc_cannot_promote_partial_or_forged_results(self):
        for mutate in (
            lambda d: d.update(version=True),
            lambda d: d.update(requirement_id='wrong'),
            lambda d: d.update(finished=0),
            lambda d: d.update(denied=1),
            lambda d: d.update(apis={}),
            lambda d: d['apis']['feedback/page'].update(success=1),
            lambda d: d['counts'].update(blocked=False),
            lambda d: d['checks'].pop(),
            lambda d: d['checks'][0].update(key='feedback_rows'),
            lambda d: d['checks'][0].update(key=[]),
            lambda d: d['checks'][0].update(actual=[True, 50, 40]),
            lambda d: d['checks'][0].update(actual=[99, 50, 40]),
            lambda d: d['checks'][0].update(actual=[], expected=[]),
            lambda d: d['checks'][1].update(actual=[float('nan')]),
            lambda d: d['checks'][1].update(actual=[float('inf')]),
            lambda d: d['samplesChecked'].pop(),
            lambda d: d['samplesChecked'][1].update(sample=d['samplesChecked'][0]['sample']),
            lambda d: d['samplesChecked'][0].update(mismatches=['missing']),
            lambda d: d['samplesChecked'][0].update(matched=1),
            lambda d: d['samplesChecked'][0].update(matched=False, mismatches=['action']),
            lambda d: d.update(unexpected='private'),
        ):
            raw = pc_receipt()
            mutate(raw)
            with self.subTest(mutate=mutate), self.assertRaisesRegex(ValueError, '^invalid_nps_evidence$'):
                pc_evidence(raw, BATCH)
        raw = pc_receipt()
        raw['checks'].pop(0)
        raw['counts']['passed'] -= 1
        with self.assertRaises(ValueError):
            pc_evidence(raw, BATCH)
        with self.assertRaises(ValueError):
            pc_evidence(pc_receipt(), 'QA-NPS-12345678')

    def test_pc_observed_sample_difference(self):
        raw = pc_receipt()
        raw['samplesChecked'][0].update(matched=False, mismatches=['location', 'label'])
        check = next(c for c in raw['checks'] if c['key'] == 'api_sample_matches')
        check.update(status='failed', actual=[21])
        raw.update(status='failed')
        raw['counts'].update(passed=86, failed=1)
        self.assertEqual(pc_evidence(raw, BATCH), dict(status='failed', passed=86, failed=1, blocked=0, matched=21))

    def test_skips_and_login_are_blocked(self):
        raw = pc_receipt()
        raw['checks'][1] = dict(key='overview_submit_rate', status='skipped', reason='no_submissions')
        raw.update(status='partial')
        raw['counts'].update(passed=86, skipped=1)
        self.assertEqual(pc_evidence(raw, BATCH),
                         dict(status='blocked', passed=86, failed=0, blocked=1, matched=22))
        raw = dict(status='blocked', counts=dict(passed=0, failed=0, blocked=1, skipped=0),
                   checks=[dict(key='pc_run', status='blocked', reason='login_or_data_required')])
        self.assertEqual(pc_evidence(raw, BATCH), dict(status='blocked', passed=0, failed=0, blocked=1, matched=0))
