import json
import sqlite3
import unittest

from task_server.services import mobile_build_groups as groups


def message(platform, version, number='62', *, hd=False):
    group = groups.CHATS[platform]
    if platform == 'android':
        title = '智小白3D HD 又有新包了' if hd else '智小白3D 又有新包了'
        body = {'header': {'title': {'content': title}}, 'elements': [
            {'text': {'content': f'APP版本：{version}\n版本号：62\n构建编号：{number}'}},
            {'actions': [{'behaviors': [{'default_url': 'https://www.pgyer.com/abc'}]}]}]}
    else:
        app = '智小白3D打印HD' if hd else '智小白3D打印手机版'
        body = {'text': f'（手机）上传蒲公英成功\n应用名称：{app}\n应用版本：{version} (82)\n蒲公英Build号：{number}\n下载地址：https://www.pgyer.com/def\n安装密码：test-private'}
    return {'message_id': 'om_abc', 'chat_id': group, 'create_time': '1795830000123',
            'sender': {'id': groups.PUBLISHER, 'sender_type': 'app'},
            'msg_type': 'interactive' if platform == 'android' else 'text', 'body': {'content': json.dumps(body)}}


class BuildGroups(unittest.TestCase):
    def test_installed_retest_is_same_readonly_flow_for_each_native_target(self):
        from task_server.services.mobile_build_retest import make_plan
        from task_server.services.ui_execution_service import _normalize_request
        for platform, package, code in [('android','com.kfb.model','59'),('ios','com.kfb.3d','79')]:
            rev, plan = make_plan(platform,'om_release','2.0.5',code)
            request = _normalize_request({**plan['smoke'],'expected_build':plan['build']})
            self.assertEqual(request['expected_build']['environment'],'installed')
            self.assertEqual(request['expected_build']['package'],package)
            self.assertEqual(request['targets'][0]['platform'],platform)
            self.assertFalse(plan['remaining'])
            self.assertEqual(next(iter(plan['assets'].values()))['generated_plan'],rev)
            self.assertIn('华容道',next(iter(plan['assets'].values()))['yaml_content'])

    def test_mobile_only_and_no_password_in_receipt(self):
        for p in groups.CHATS:
            m = message(p, '2.0.6')
            build = groups.parse(p, m)
            self.assertEqual(build['version'], '2.0.6')
            self.assertNotIn('test-private', str(build))
            if p == 'android':
                self.assertEqual(groups.parse(p, message(p,'2.0.6',hd=True))['edition'], 'tablet')
            else:
                self.assertIsNone(groups.parse(p, message(p,'2.0.6',hd=True)))
            self.assertIsNone(groups.parse(p,{**m,'chat_id':'another'}))
            self.assertIsNone(groups.parse(p,{**m,'sender':{'id':'untrusted','sender_type':'app'}}))

    def test_replay_does_not_reset_progress(self):
        db = sqlite3.connect(':memory:')
        groups.schema(db)
        b = groups.parse('ios', message('ios','2.0.6'))
        self.assertTrue(groups.store(db, b))
        db.execute("UPDATE mobile_build_notices SET status='smoke_running'")
        self.assertFalse(groups.store(db, b))
        self.assertEqual(db.execute('SELECT status FROM mobile_build_notices').fetchone()[0],'smoke_running')
        other = {**b, 'build': '999'}
        with self.assertRaises(ValueError):
            groups.store(db, other)

    def test_wrong_version_will_not_enter_queue(self):
        db=sqlite3.connect(':memory:')
        groups.schema(db)
        groups.store(db, groups.parse('android', message('android','2.0.5')))
        self.assertEqual(db.execute('SELECT status FROM mobile_build_notices').fetchone()[0],'observed')

    def test_poll_pages_after_restart_and_accepts_device_switched_qa(self):
        db = sqlite3.connect(':memory:')
        groups.schema(db)
        first = message('ios','2.0.6')
        second = {**message('ios','2.0.6','235'),'message_id':'om_def'}
        def history(params):
            self.assertEqual(params['container_id'], groups.CHATS['ios'])
            if 'page_token' not in params:
                return {'items':[first],'has_more':True,'page_token':'page2'}
            return {'items':[second],'has_more':False}
        with db:
            self.assertEqual(groups.poll(db,'ios',1795830100,fetch=history),2)
        with db:
            self.assertEqual(groups.poll(db,'ios',1795830160,fetch=history),0)
        self.assertEqual(db.execute("SELECT count(*) FROM mobile_build_notices WHERE status='awaiting_qa_environment'").fetchone()[0],2)

    def test_missing_url_does_not_drop_later_valid_build(self):
        db=sqlite3.connect(':memory:')
        groups.schema(db)
        good=message('android','2.0.6')
        raw=json.loads(good['body']['content'])
        raw['elements'].pop()
        bad={**good,'message_id':'om_123','body':{'content':json.dumps(raw)}}
        with db:
            added=groups.poll(db,'android',1795830100,fetch=lambda _: {'items':[bad,good]})
        self.assertEqual(added,1)
        self.assertEqual(db.execute('SELECT message_id FROM mobile_build_rejections').fetchone()[0],'om_123')

    def test_workbench_links_evidence_only_to_its_notification(self):
        db = sqlite3.connect(':memory:')
        groups.schema(db)
        old = groups.parse('ios', message('ios', '2.0.5'))
        groups.store(db, old)
        groups.store(db, {**old, 'message_id':'om_new','version':'2.0.6','build':'235','created':old['created']+1000})
        db.execute('INSERT INTO mobile_build_evidence VALUES (?,?,?,?,?,?,?)',
                   ('om_abc','iPhone 13','manual','covered','passed',21666,'/reports/ios-234.html'))
        data = groups.workflow_snapshot(db)
        new, previous = data['builds']
        self.assertEqual(new['status'],'awaiting_qa_environment')
        self.assertIsNone(new['evidence'])
        self.assertEqual(previous['evidence']['report'],'/reports/ios-234.html')
        self.assertEqual(len(data['channels']),2)
        self.assertNotIn('sender',str(data))
