import unittest
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

import mobile_app_environment as env
from task_server.services import ui_batch_dispatch, mobile_build_retest


def ios(qa,pre):
    root=ET.Element('app')
    for y,title,state in [(0,'测试环境',qa),(55,'预发版环境',pre)]:
        ET.SubElement(root,'label',label=title,x='10',y=str(y),width='90',height='30')
        ET.SubElement(root,'switch',type='XCUIElementTypeSwitch',value=state,x='250',y=str(y),
                      width='50',height='30')
    return root


class MobileEnvironment(unittest.TestCase):
    def test_ios_distinguishes_app_and_h5_switches(self):
        for q,p,want in [('0','0','production'),('1','0','qa'),('0','1','h5_pre'),('1','1','h5_pre')]:
            self.assertEqual(env.read_environment(ios(q,p),'ios')[0],want)

    def test_restart_and_readback_required_after_change(self):
        phone=Mock(platform='ios')
        with patch.object(env,'open_panel',side_effect=[ios('1','0'),ios('1','1'),ios('1','1')]), patch.object(env.time,'sleep'):
            env.verify(phone,'h5_pre',lambda msg:None)
        phone.restart.assert_called_once()
        phone.tap.assert_called_once_with(275,70)
        with patch.object(env,'open_panel',side_effect=[ios('1','0'),ios('1','1'),ios('0','1')]), patch.object(env.time,'sleep'):
            with self.assertRaisesRegex(env.EnvironmentBlocked,'App 测试开关'):
                env.verify(phone,'h5_pre',lambda msg:None)
        with patch.object(env,'open_panel',side_effect=[ios('0','0'),ios('0','1'),ios('0','0')]), patch.object(env.time,'sleep'):
            with self.assertRaisesRegex(env.EnvironmentBlocked,'重启后'):
                env.verify(phone,'h5_pre',lambda msg:None)

    def test_target_uses_explicit_h5_or_qa_build(self):
        batch={'selection':{'app_id':'com.kfb.model','runtime_environment':'h5_pre'}}
        self.assertEqual(ui_batch_dispatch._required_environment(batch),'h5_pre')
        batch['selection']['expected_build']={'environment':'qa'}
        self.assertEqual(ui_batch_dispatch._required_environment(batch),'qa')
        self.assertNotEqual(mobile_build_retest.key('om_1','qa'),mobile_build_retest.key('om_1','h5_pre'))

    def test_android_groups_with_duplicate_labels(self):
        root=ET.Element('panel')
        for label,y,selected in [('接口与网页环境',0,False),('正式',50,False),('测试',50,False),
                                 ('网页预发布',50,True),('测试',300,True)]:
            ET.SubElement(root,'node',text=label,bounds=f'[12,{y}][80,{y+30}]',selected=str(selected).lower())
        self.assertEqual(env.read_environment(root,'android')[0],'h5_pre')

    def test_web_prerelease_readback_when_android_does_not_mark_a_radio_selected(self):
        root = ET.Element('panel')
        for label in ('接口与网页环境', '正式', '测试', '网页预发布'):
            ET.SubElement(root, 'node', text=label, bounds='[0,10][100,30]')
        for host in ('print.wisebeginner3d.com', 'pre-threejsview.wisebeginner3d.com'):
            ET.SubElement(root, 'node', text='https://' + host + '/')
        self.assertEqual(env.read_environment(root, 'android')[0], 'h5_pre')
        phone = Mock(platform='android')
        progress = []
        with patch.object(env, 'open_panel', side_effect=[root, root]), patch.object(env.time, 'sleep'):
            env.verify(phone, 'h5_pre', progress.append)
        phone.restart.assert_called_once()
        phone.tap.assert_not_called()
        self.assertIn('重启', progress[-1])
