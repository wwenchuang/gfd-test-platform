"""Real local HTTP routes, stores, UI and Chromium. No QA services or device calls."""
import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from task_server import auth, access_control, identity, requirement_design_http
from task_server.response import ResponseMixin
from task_server.services import business_line_service, delivery_knowledge as knowledge
from task_server.services import operation_attribution as actors, web_acceptance_worker as worker
from test_delivery_knowledge import receipt
from test_visual_regression import env as mobile, picture
from test_web_acceptance import lab, site

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(os.getenv('WEB_ACCEPTANCE_BROWSER_TEST') != '1', reason='Requires local Chromium')
def test_platform_journey(tmp_path, monkeypatch, receipt, mobile):
    user = dict(username='tester', display_name='测试人员', user_id='me', status='active',
                permissions=['ui.view', 'ui.execute', 'ui.edit', 'platform.configure'], scope={'ui_apps':'*'})
    monkeypatch.setattr(identity,'get_access_profile',lambda name: user if name == 'tester' else None)
    monkeypatch.setattr(identity,'default_db_path',lambda: tmp_path/'identity.sqlite')
    monkeypatch.setattr(auth,'verify_session_token',lambda t: {'user':'tester'} if t == 'local-session' else None)
    monkeypatch.setattr(business_line_service,'configured_test_applications',
                        lambda:[dict(package='demo.app',name='演示应用')])
    monkeypatch.setattr(access_control,'application_catalog',lambda:[])
    monkeypatch.setattr(access_control,'_audit_operation',lambda *args: None)
    mobile.add(1, picture(), owner='me', app='demo.app')
    mobile.add(2, picture((35,45,55,95)), owner='me', app='demo.app')
    knowledge.capture_command('me','a'*64)
    assert knowledge.list_items('me',['demo.app'])['total'] == 1
    get, post = {}, {}
    requirement_design_http.register_routes(lambda path:lambda fn:get.setdefault(path,fn),
                                            lambda path:lambda fn:post.setdefault(path,fn))

    class Handler(ResponseMixin, BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            qs,path=self._qs()
            assert path.startswith(('/api/platform/requirement-design/knowledge/deliveries',
                                    '/api/platform/web-acceptance','/api/visual-regression'))
            with actors.actor_context(actors.actor_from_trusted_username('tester')):
                if not access_control.prepare_request_access(self,self.command,path,qs):
                    (get if self.command=='GET' else post)[path](self,qs)

        do_POST = do_GET

    with lab() as (origin, data, calls, port), ThreadingHTTPServer(('127.0.0.1',0), Handler) as server:
        config=tmp_path/'web.json'
        active=dict(site(origin),app_id='demo.app')
        config.write_text(json.dumps(dict(origins=[origin],sites=[active])))
        monkeypatch.setenv('MIDSCENE_WEB_ACCEPTANCE_CONFIG',str(config))
        data['state']='failure'
        assert not worker.tick()
        stop=threading.Event()
        completed=[]

        def execute():
            while not stop.wait(0.15):
                if worker.tick():
                    completed.append(data['state'])
                    data['state']='good'

        consumer=threading.Thread(target=execute,daemon=True)
        consumer.start()
        threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            subprocess.run(['node','tests/workbench_delivery_journey.cjs',str(server.server_port)],
                           cwd=ROOT,check=True,timeout=80)
        finally:
            stop.set()
            consumer.join(timeout=10)
            server.shutdown()
        assert not consumer.is_alive()
        assert completed==['failure','good']
        assert not knowledge.list_items('me',['demo.app'])['items']
        assert calls and all(address == port and method == 'GET' for address, _, method in calls)
