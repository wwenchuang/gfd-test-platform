import runpy
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/web-acceptance/nps-qa.py"


class NpsAcceptanceTest(unittest.TestCase):
    def setUp(self):
        self.ns = runpy.run_path(str(SCRIPT))

    def test_policy_block_before_claim(self):
        from unittest.mock import patch
        from task_server.api_testing.executor import HostPolicy, HostPolicyError
        with patch.object(HostPolicy, 'resolve', side_effect=HostPolicyError('blocked')) as lookup:
            self.assertFalse(self.ns['check_network']())
            lookup.assert_called_once_with(self.ns['BASE'])

    def test_scope(self):
        scope = self.ns['SCOPE']
        self.assertEqual(len(set(x[1] for x in scope)), 14)
        self.assertEqual(len(set(x[2] for x in scope)), 11)
        self.assertEqual(len(set(x[:2] for x in scope)), 21)
        self.assertNotIn(('phone', 'graffiti_edit'), [x[:2] for x in scope])
        self.assertEqual(scope[0][:3], scope[2][:3])

    def test_score(self):
        for score, expected in ((1,'negative'), (5,'negative'), (6,'neutral'), (8,'neutral'), (9,'positive'), (10,'positive')):
            self.assertEqual(self.ns['tier'](score), expected+'Tags')
        for invalid in (0,11,True):
            with self.assertRaises(ValueError):
                self.ns['tier'](invalid)

    def test_stops_on_wrong_account_before_survey(self):
        calls = []
        def request(path, *args):
            calls.append(path)
            return {'userId':1,'token':'sample','phone':'mismatch'}
        with self.assertRaises(ValueError):
            self.ns['login'](request, '12345678900','test')
        self.assertEqual(calls,['auth/phoneLogin','users/info'])

    def test_no_writes_for_unmatched_question(self):
        for result in ({'show':False}, {'show':True,'featureCode':'wrong','triggerSn':'x'}, {'show':True}):
            calls = []
            def request(path,*args):
                calls.append(path)
                return result
            with self.assertRaises(ValueError):
                self.ns['exercise'](request, self.ns['SCOPE'][0],'session','sample',{},set())
            self.assertEqual(calls,['nps/check'])

    def test_gate(self):
        self.assertTrue(self.ns['gate']([True,False,True]))
        for outcome in ([False,False,True],[True,True],[]):
            self.assertFalse(self.ns['gate'](outcome))

    def run_offline(self, receipt, missing_tags=(), failed_exposures=(), duplicate_at=None):
        import io
        from contextlib import redirect_stdout, redirect_stderr
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        calls = []
        checks = 0

        def request(path, body, *args):
            nonlocal checks
            calls.append(path)
            if path == 'nps/check':
                checks += 1
                tag = [] if checks in missing_tags else [{'code': 'test', 'name': 'Test'}]
                return dict(show=True, question='Test', featureCode=body['featureCode'],
                            triggerSn='t1' if checks == duplicate_at else f't{checks}',
                            negativeTags=tag, neutralTags=tag, positiveTags=tag)
            if path == 'nps/exposure' and checks in failed_exposures:
                raise ValueError('api_result')
            return {}

        prompt = Mock(side_effect=['12345678900', '0000'])
        main = self.ns['main']
        args = ['nps-qa.py', '--receipt', str(receipt), '--qa-samples']
        mocks = dict(check_network=lambda:True, transport=lambda events: request, login=lambda *args: 'test',
                     getpass=SimpleNamespace(getpass=prompt), time=SimpleNamespace(sleep=lambda _: None),
                     sys=SimpleNamespace(stderr=io.StringIO(), stdin=SimpleNamespace(isatty=lambda: True)))
        with patch.dict(main.__globals__, mocks), patch('sys.argv', args), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            status = main()
        return status, calls, prompt.call_count

    def test_complete_run_requires_every_submission(self):
        with tempfile.TemporaryDirectory() as folder:
            for i, faults in enumerate(({}, {'missing_tags': (2,)}, {'failed_exposures': (4,)})):
                with self.subTest(faults=faults):
                    status, calls, _ = self.run_offline(Path(folder) / str(i), **faults)
                    self.assertEqual(calls.count('nps/check'), len(self.ns['SCOPE']))
                    self.assertEqual(calls.count('nps/submit'), len(self.ns['SCOPE']) - bool(faults))
                    self.assertEqual(status, 1 if faults else 0)

    def test_duplicate_trigger_and_failed_smoke_stop_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            for checks, faults in ((3, {'missing_tags': (1, 2)}), (2, {'duplicate_at': 2})):
                status, calls, _ = self.run_offline(Path(folder) / str(checks), **faults)
                self.assertEqual(status, 2)
                self.assertEqual(calls.count('nps/submit'), 1)
                self.assertEqual(calls.count('nps/check'), checks)

    def test_existing_receipt_is_untouched_without_prompt_or_request(self):
        with tempfile.TemporaryDirectory() as folder:
            receipt = Path(folder) / 'receipt'
            receipt.write_text('prior record')
            self.assertEqual(self.run_offline(receipt), (2, [], 0))
            self.assertEqual(receipt.read_text(), 'prior record')
