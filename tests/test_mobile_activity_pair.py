"""Offline control and artwork replay. No phone, external service or user screenshot."""
import base64
import struct
import xml.etree.ElementTree as ET
import zlib

import pytest

import mobile_app_environment as env
import mobile_environment_guard as guard


RECT = {'android': ((520,2048,679,2207), (126,586,1073,2022)),
        'ios': ((173,630,217,675), (47,169,343,619))}


def modal(platform, dx=0):
    root = ET.Element('page')
    android = platform == 'android'
    for name, (x,y,r,b) in zip(('关闭活动' if android else '关闭活动弹框', '查看活动'), RECT[platform]):
        attrs = {'enabled':'true','visible':'true'}
        if android:
            attrs.update({'content-desc':name, 'bounds':f'[{x+dx},{y}][{r+dx},{b}]',
                          'package':guard._ANDROID, 'clickable':'true'})
        else:
            attrs.update(type='XCUIElementTypeButton', name=name, label=name,
                         x=str(x+dx), y=str(y), width=str(r-x), height=str(b-y))
        ET.SubElement(root, 'node', attrs)
    return root


class Replay:
    def __init__(self, platform, frames, images):
        self.platform = platform
        self.package = guard._ANDROID if platform == 'android' else guard._IOS
        self.frames, self.images = list(frames), list(images)
        self.taps, self.log = [], []
        self.captures = 0
        self.foreground = True
        self.switch_at = None

    def source(self):
        return self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]

    def tap(self,x,y):
        assert (x,y) == (599,2127)
        self.taps.append('close')

    def image(self):
        self.captures += 1
        if self.captures == self.switch_at:
            self.foreground = False
        return self.images.pop(0) if len(self.images) > 1 else self.images[0]

    def call(self,*args):
        path = args[1]
        if self.platform == 'android':
            if args == ('shell','dumpsys','window'):
                return (b'mCurrentFocus=Window{1ab u0 com.kfb.model/.main.shell.MainActivity}'
                        if self.foreground else b'mCurrentFocus=Window{1ab u0 other/.MainActivity}')
            assert args == ('exec-out','screencap','-p')
            return self.image()
        if path == '/wda/activeAppInfo':
            return {'value':{'bundleId':self.package if self.foreground else 'other'}}
        if path == '/window/size':
            return {'value':dict(width=390,height=844)}
        if path == '/screenshot':
            return {'value':base64.b64encode(self.image()).decode()}
        if path == '/elements':
            assert args[2] == {'using':'accessibility id','value':'关闭活动弹框'}
            return {'value':[{'ELEMENT':'close'}]}
        if path == '/element/close/rect':
            return {'value':dict(x=173, y=630, width=44, height=45)}
        assert path == '/element/close/click'
        self.taps.append('close')
        return {'value':None}

    def run(self):
        return guard.dismiss_startup_activities(self, self.log.append, env.EnvironmentBlocked, env.bounds)


@pytest.fixture(params=['android','ios'])
def platform(request, monkeypatch):
    monkeypatch.setattr(guard.time, 'sleep', lambda _:None)
    monkeypatch.setattr(guard, '_artwork', lambda data, *args: {b'x':'圣诞', b'e':'教育'}.get(data))
    return request.param


@pytest.mark.parametrize('images', [[b'x',b'x',b'e',b'e'], [b'e',b'e',b'x',b'x']])
def test_confirm_both_pictures_before_closing(platform, images):
    phone = Replay(platform,[modal(platform)]*4+[ET.Element('home')], images)
    assert phone.run().tag == 'home'
    assert phone.taps == ['close','close'] and phone.captures == 4


@pytest.mark.parametrize('images,taps', [
    ([b'x'],1), ([b'x',b'x',b'unknown'],1), ([b'x',b'x',b'e',b'x'],1),
    ([b'x',b'x',b'e',b'e',b'x'],2), ([b'unknown'],0), ([b'e',b'x'],0)])
def test_unknown_repeated_unstable_or_third_is_never_tapped(platform, images, taps):
    phone = Replay(platform,[modal(platform)], images)
    with pytest.raises(env.EnvironmentBlocked):
        phone.run()
    assert len(phone.taps) == taps and phone.captures <= 6


@pytest.mark.parametrize('bad', ['moved','disabled','duplicate','view_only','system','foreign'])
def test_second_controls_are_fully_rechecked(platform, bad):
    invalid = modal(platform, dx=10 if bad=='moved' else 0)
    if bad == 'disabled':
        invalid[0].set('enabled','false')
    if bad == 'duplicate':
        invalid.append(invalid[0])
    if bad == 'view_only':
        invalid.remove(invalid[0])
    if bad == 'system':
        ET.SubElement(invalid, 'node', type='XCUIElementTypeAlert', package='com.android.permissioncontroller')
    phone = Replay(platform, [modal(platform)]*3+[invalid], [b'x',b'x',b'e',b'e'])
    if bad == 'foreign':
        phone.switch_at = 4
    with pytest.raises(env.EnvironmentBlocked):
        phone.run()
    assert phone.taps == ['close']


def test_business_start_cannot_click_on_partial_controls_or_unrecognized_layout(platform):
    for partial in (True,False):
        frame = modal(platform)
        if partial:
            frame.remove(frame[0])
        elif platform == 'android':
            frame[0].set('bounds','[42,2050][77,2085]')
        else:
            frame[0].set('x','11')
        phone = Replay(platform, [frame], [b'x'])
        with pytest.raises(env.EnvironmentBlocked):
            phone.run()
        assert not phone.taps


def test_no_campaign_means_no_click_or_capture(platform):
    phone = Replay(platform,[ET.Element('home')], [])
    assert phone.run().tag == 'home'
    assert not phone.taps and not phone.captures


def synthetic_frame(target):
    # A solid tile grid exercises cropping and scoring without saving real screenshots.
    def chunk(key, payload):
        return struct.pack('>I',len(payload))+key+payload+struct.pack('>I',zlib.crc32(key+payload))
    buf = bytearray(400*3*840)
    for y in range(8):
        for x in range(6):
            off = (y*6+x)*3
            for j in range(y*150//8,(y+1)*150//8):
                start = ((245+j)*400+140+x*20)*3
                buf[start:start+60] = target[off:off+3]*20
    raw = b''.join(b'\0'+buf[i:i+1200] for i in range(0,len(buf),1200))
    return (b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',400,840,8,2,0,0,0))
            +chunk(b'IDAT',zlib.compress(raw))+chunk(b'IEND',b''))


def test_strict_central_artwork_matching():
    for name, colors in guard._ART.items():
        frame = synthetic_frame(colors)
        assert guard._artwork(frame,(50,100,350,555)) == name
        assert guard._artwork(frame,(50,100,350,555),dict(width=200,height=210)) is None
        changed = bytes([255-colors[0]])+colors[1:]
        assert guard._artwork(synthetic_frame(changed),(50,100,350,555)) is None
    assert guard._artwork(b'invalid',(50,100,350,555)) is None


def test_intermediate_blank_is_not_mistaken_for_end_of_pair(platform):
    phone = Replay(platform,[modal(platform)]*2+[ET.Element('home')]+[modal(platform)]*2+[ET.Element('home')],
                   [b'x',b'x',b'e',b'e'])
    preflight = guard.preflight_device(phone,phone.log.append,env.EnvironmentBlocked,env.bounds)
    assert preflight.source().tag == 'home'
    assert phone.taps == ['close','close']


def test_preflight_invalid_art_layout_never_clicks(platform):
    frame = modal(platform)
    if platform == 'android':
        frame[0].set('bounds','[42,2050][77,2085]')
    else:
        frame[0].set('x','11')
    phone = Replay(platform,[frame],[b'x'])
    preflight = guard.preflight_device(phone,phone.log.append,env.EnvironmentBlocked,env.bounds)
    with pytest.raises(env.EnvironmentBlocked):
        preflight.source()
    assert not phone.taps


def test_qa_android_observes_verified_campaign_but_never_closes_a_survey(monkeypatch):
    monkeypatch.setattr(guard,'_artwork',lambda *args:'晒单耗材')
    seen=ET.Element('business')
    ET.SubElement(seen,'button',{'content-desc':'关闭'})
    phone=Replay('android',[modal('android'),modal('android'),seen],[b'one',b'one'])
    browser=guard.qa_observe_guard(phone,phone.log.append,env.EnvironmentBlocked,env.bounds)
    assert browser.source() is seen
    assert phone.taps==['close'] and phone.captures==2
    # A regular launch does not inherit QA-only artwork.
    other=Replay('android',[modal('android')],[b'one'])
    with pytest.raises(env.EnvironmentBlocked):
        other.run()
    assert not other.taps
