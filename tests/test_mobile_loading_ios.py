import unittest

import mobile_loading_ios as probe


class IosLoadingTiming(unittest.TestCase):
    def test_title_and_blank_screen_are_not_ready(self):
        self.assertFalse(probe.ready('打印记录', ['打印记录', 'vConsole']))
        self.assertFalse(probe.ready('印章', []))

    def test_record_requires_real_rows_or_explicit_empty(self):
        self.assertTrue(probe.ready('打印记录', ['打印记录', '筛选', '重新编辑', '取消模型处理']))
        self.assertFalse(probe.ready('打印记录', ['打印记录', '筛选']))

    def test_conservative_click_and_capture_brackets(self):
        self.assertEqual(probe.interval(120, 260, 690), [140, 690])
        self.assertEqual(probe.interval(400, None, 520), [0, 520])

    def test_ios_never_falls_back_to_another_device(self):
        with self.assertRaises(ValueError):
            probe.measure('another-phone', '首页', '/tmp/not-a-capture')

    def test_explicit_empty_business_state_and_generation_scope(self):
        self.assertTrue(probe.ready('我的设备',['我的设备','您还没有添加打印机','添加设备']))
        self.assertFalse(probe.ready('打印记录',['我的设备','您还没有添加打印机']))
        self.assertFalse(probe.ready('印章生成3D预览图',['你的印章已生成','制作完成','去打印']))

    def test_missing_frames_leave_animation_unknown(self):
        self.assertEqual(probe.classify_animation([(0,False),(601,False)],601,True),'unknown')
        self.assertEqual(probe.classify_animation([(100,True)],601,False),'seen')
        self.assertEqual(probe.classify_animation([(20,False),(160,False)],140,True),'not_seen')
