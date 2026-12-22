"""Chromium checks against the shared loopback lab. No external site or persistent state."""
from http.server import ThreadingHTTPServer
import os
import time

import pytest

import test_web_acceptance as web_lab


@pytest.mark.skipif(os.getenv('WEB_ACCEPTANCE_BROWSER_TEST') != '1', reason='Requires local Chromium and loopback')
@pytest.mark.parametrize(('response', 'assertion', 'expected'), [
    ('result.textContent="查询失败"', 'assert_text', 'failed'),
    ('result.hidden=true', 'assert_visible', 'failed'),
    ('result.textContent="找到样例模型"', 'assert_text', 'passed'),
])
def test_final_state_is_rechecked_without_repeating_interactions(monkeypatch, response, assertion, expected):
    lookups = []

    def server(address, handler):
        class DelayedResponse(handler):
            def do_GET(self):
                if self.path == '/ui.js':
                    first = '正在查询' if expected == 'passed' else '找到样例模型'
                    script = """
                    const [search, button, result] = document.querySelectorAll('input,button,output');
                    button.onclick = () => {
                        result.textContent = '%s';
                        fetch('/lookup').then(() => setTimeout(() => { %s }, 80));
                    }
                    """ % (first, response)
                    body, mime = script.encode(), 'application/javascript'
                elif self.path == '/lookup':
                    lookups.append(self.path)
                    time.sleep(.28)
                    body, mime = b'{}', 'application/json'
                else:
                    return super().do_GET()
                self.send_response(200)
                self.send_header('Content-Type', mime + '; charset=utf-8')
                self.end_headers()
                self.wfile.write(body)
        return ThreadingHTTPServer(address, DelayedResponse)

    monkeypatch.setattr(web_lab, 'ThreadingHTTPServer', server)
    with web_lab.lab() as (origin, _, _, _):
        selected = web_lab.site(origin)
        selected['paths'].append('/lookup')
        case = selected['cases'][1]
        if assertion == 'assert_visible':
            case['steps'][-1] = dict(action=assertion, target='result')
        before = time.monotonic()
        outcome = web_lab.worker.execute_case(selected, case)
        assert time.monotonic() - before < 15
        assert lookups == ['/lookup']
        assert outcome['status'] == expected
        if expected == 'failed':
            assert outcome['reason'] == 'assertion' and outcome['failed_step'] == 3
        else:
            assert outcome['verified_steps'] == 3
