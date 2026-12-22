"""Make sure the central dispatch grants exactly the same access as the services."""
import unittest
from task_server.access_control import MainAccess, AccessDenied
from task_server.response import request_body_limit

WEB = '/api/platform/web-acceptance'
VISUAL = '/api/visual-regression'
KNOWLEDGE = '/api/platform/requirement-design/knowledge/deliveries'


def access(*permissions, scope=None):
    return MainAccess({'permissions': list(permissions), 'scope': {'ui_apps': scope or ['demo']}}, catalog=[])


class DeliveryAccess(unittest.TestCase):
    def test_read(self):
        for path in [WEB, WEB+'/runs', WEB+'/screenshot', VISUAL, VISUAL+'/image']:
            with self.subTest(path=path):
                access('ui.view').check('GET', path)
                with self.assertRaises(AccessDenied):
                    access('platform.configure').check('GET', path)
        data = {'runs': [{'app_id':'demo','id':'1'}]}
        self.assertEqual(access('ui.view').filter(WEB, data), data)

    def test_edit_and_execution_are_distinct(self):
        for path, permission in [(WEB+'/runs','ui.execute')] + [(VISUAL+p, 'ui.edit') for p in ['/approve','/check','/revoke']]:
            with self.subTest(path=path):
                access('ui.view', permission).check('POST', path)
                for actor in [access(permission), access('ui.view'), access('platform.configure')]:
                    with self.assertRaises(AccessDenied):
                        actor.check('POST',path)
                self.assertLessEqual(request_body_limit(path),8192)

    def test_experience_restricted_and_unknown_routes_not_granted(self):
        for method, path in [('GET',KNOWLEDGE),('POST',KNOWLEDGE+'/withdraw'),('POST',KNOWLEDGE+'/retry')]:
            access('ui.view','platform.configure',scope='*').check(method,path)
            for actor in [access('ui.view'),access('ui.view','platform.configure'),access('platform.configure',scope='*')]:
                with self.assertRaises(AccessDenied):
                    actor.check(method,path)
        for method, path in [('POST', VISUAL+'/image'),('GET', WEB+'/other')]:
            with self.assertRaises(AccessDenied):
                access('ui.view','ui.execute','ui.edit').check(method,path)

    def test_registered(self):
        from task_server.requirement_design_http import register_routes
        get, post = {}, {}
        def collect(target):
            def route(key):
                def add(fn):
                    self.assertNotIn(key,target)
                    target[key]=fn
                    return fn
                return add
            return route
        register_routes(collect(get),collect(post))
        self.assertTrue({WEB,WEB+'/runs',WEB+'/screenshot',VISUAL,VISUAL+'/image', KNOWLEDGE} <= set(get))
        self.assertTrue({WEB+'/runs',VISUAL+'/approve',VISUAL+'/revoke',VISUAL+'/check', KNOWLEDGE+'/withdraw',KNOWLEDGE+'/retry'} <= set(post))
