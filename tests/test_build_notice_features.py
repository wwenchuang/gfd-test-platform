import json
import sqlite3
import unittest

from task_server.services import mobile_build_groups as groups
from test_mobile_build_groups import message


class NoticeFeatures(unittest.TestCase):
    def test_robot_replay_enriches_phone_and_keeps_ipad_out_of_phone_queue(self):
        db = sqlite3.connect(':memory:')
        groups.schema(db)
        android = message('android', '2.0.5', '524')
        raw = json.loads(android['body']['content'])
        raw['elements'][0]['text']['content'] += '\nAndroid 分支: mobile/release/2.0.5_多色模型\nFlutter 分支: feature/2.0.5_多色模型\n更新内容:\n· “多色模型”'
        android['body']['content'] = json.dumps(raw)
        ipad = message('ios', '2.0.4', '205')
        ipad['message_id'] = 'om_ipad'
        raw = json.loads(ipad['body']['content'])
        raw['text'] = raw['text'].replace('智小白3D打印手机版', '智小白3D打印iPad版') + '\n构建分支：origin/feature/2.0.5_多色模型\n内容：多色模型'
        ipad['body']['content'] = json.dumps(raw)
        for msg, platform in [(android, 'android'), (ipad, 'ios')]:
            for _ in range(2):
                groups.poll(db, platform, 1795830100, fetch=lambda _: {'items': [msg]})
        builds = {b['message_id']: b for b in groups.workflow_snapshot(db)['builds']}
        self.assertEqual(set(builds), {'om_abc', 'om_ipad'})
        self.assertEqual(builds['om_abc']['release_note'], '多色模型')
        self.assertEqual(builds['om_ipad']['release_note'], '多色模型')
        self.assertEqual(builds['om_ipad']['edition'], 'tablet')
        self.assertEqual(builds['om_abc']['branch'], 'mobile/release/2.0.5_多色模型')
        self.assertNotIn('test-private', str(builds))
        self.assertEqual(db.execute('SELECT count(*) FROM mobile_build_notices').fetchone()[0], 1)
