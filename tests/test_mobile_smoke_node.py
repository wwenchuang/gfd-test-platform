import copy
import unittest

from task_server.services.mobile_smoke_node import apply_node, date_ms, estimate, passed_window


class NodeTest(unittest.TestCase):
    def setUp(self):
        self.schedule = dict(owners=['qa'], points=0, estimate_start_date=0, estimate_end_date=0)
        self.node = dict(id='state_65', name='测试冒烟', schedules=[self.schedule])
        self.story = dict(id=71, current_nodes=[self.node], workflow_infos=dict(workflow_nodes=[self.node]))
        self.policy = dict(story_id='71', node_id='state_65')
        self.writes = []

    def write(self, operation, body):
        self.writes.append(operation)
        if operation == 'schedule':
            self.node['schedules'] = copy.deepcopy(body['schedules'])
        else:
            self.story['current_nodes'] = []
            self.node['actual_finish_time'] = 1

    def run_node(self, points=None):
        return apply_node(self.policy, (10,20), points, lambda: self.story, self.write)

    def test_dates_saved_once_even_when_points_missing(self):
        self.assertEqual(self.run_node(), 'waiting_for_estimate')
        self.assertEqual(self.run_node(), 'waiting_for_estimate')
        self.assertEqual(self.writes, ['schedule'])
        self.assertEqual(self.node['schedules'][0]['estimate_end_date'], 20)

    def test_defaults_once_and_repeat_after_completion(self):
        self.assertEqual(self.run_node(0.5), 'completed')
        self.assertEqual(self.run_node(0.5), 'completed')
        self.assertEqual(self.writes, ['schedule','confirm'])

    def test_existing_values_take_precedence(self):
        self.schedule.update(points=2, estimate_start_date=5, estimate_end_date=7)
        self.assertEqual(self.run_node(1), 'completed')
        self.assertEqual(self.writes, ['confirm'])

    def test_unrelated_or_inactive_node(self):
        self.story['current_nodes'] = []
        self.assertEqual(self.run_node(1), 'node_inactive')
        self.assertEqual(self.writes, [])

    def test_unverified_save_never_confirms(self):
        self.assertEqual(apply_node(self.policy,(10,20),1,lambda:self.story,
                                    lambda op,payload: None),'schedule_unverified')

    def test_same_day_end_normalized_by_feishu_is_verified(self):
        start = 1797004800000
        def write(operation, body):
            body = copy.deepcopy(body)
            if operation == 'schedule':
                body['schedules'][0]['estimate_end_date'] += 86_400_000 - 1
            self.write(operation, body)
        self.assertEqual(apply_node(self.policy, (start, start), 0.4, lambda: self.story, write),
                         'completed')
        self.assertEqual(self.writes, ['schedule', 'confirm'])

    def test_end_moved_to_next_day_remains_unverified(self):
        start = 1797004800000
        def write(operation, body):
            body = copy.deepcopy(body)
            if operation == 'schedule':
                body['schedules'][0]['estimate_end_date'] += 86_400_000
            self.write(operation, body)
        self.assertEqual(apply_node(self.policy, (start, start), 0.4, lambda: self.story, write),
                         'schedule_unverified')
        self.assertEqual(self.writes, ['schedule'])

    def test_estimate_uses_active_acceptance_clauses(self):
        self.assertEqual([estimate(n) for n in (1,3,4,5,6,25)],[0.3,0.3,0.4,0.4,0.5,0.5])

    def test_shanghai_midnight(self):
        self.assertEqual(date_ms(1796054400000000000), 1796054400000)
        self.assertEqual(date_ms(1796054399000000000), 1795968000000)

    def test_requires_actual_passed_qa_attempts_for_pinned_build(self):
        batch=dict(execution_settled=True,owner_user_id='qa',selection=dict(expected_build=dict(build_id='m', environment='qa')),
                   started_ns=1,finished_ns=2,case_attempts=[dict(platform='ios',device_id='d',status='passed',job_id='j')])
        self.assertEqual(passed_window(batch,'qa','ios','m','d'),(1,2))
        self.assertIsNone(passed_window(batch,'qa','ios','other','d'))
        batch['case_attempts'][0]['status']='failed'
        self.assertIsNone(passed_window(batch,'qa','ios','m','d'))
