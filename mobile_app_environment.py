"""Verify the native environment controls without logging their private fields."""
import hashlib
import io
import os
import stat
import json
from pathlib import Path
import re
import subprocess
import time
import urllib.request
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

from mobile_environment_guard import login_focused, preflight_device, qa_ios_guard, qa_observe_guard

LABEL = {'production':'正式','qa':'测试','h5_pre':'网页预发布'}
IOS_SETTINGS = {'qa':'测试环境','h5_pre':'预发版环境'}
OPTIONS = ('production','qa','h5_pre')


class EnvironmentBlocked(RuntimeError):
    pass


class IOSNavigationUnavailable(EnvironmentBlocked):
    """The app is foregrounded but has no recognized route to its native settings."""


def bounds(n):
    a = n.attrib
    if 'bounds' in a:
        v = list(map(int,re.findall(r'-?\d+',a['bounds'])))
        if len(v)==4:
            return tuple(v)
    if all(k in a for k in ('x','y','width','height')):
        x,y,w,h = [int(float(a[k])) for k in ('x','y','width','height')]
        return x,y,x+w,y+h
    return 0,0,0,0


def names(n):
    return [n.get(k,'').strip() for k in ('text','label','content-desc','name','resource-id')]


def matches(root,text):
    return [n for n in root.iter() if text in names(n) and n.get('visible')!='false' and bounds(n)[2]>bounds(n)[0]]


def center(n):
    l,t,r,b = bounds(n)
    return (l+r)//2,(t+b)//2


def control(root,label):
    nodes = matches(root,label)
    if len(nodes)==1:
        return nodes[0]


def env_panel(root, platform):
    return bool((matches(root,'接口与网页环境') or (matches(root,'应用接口环境') and matches(root,'网页环境'))) if platform=='android' else
                matches(root,'测试环境') and matches(root,'预发版环境'))


def environment_hosts(root):
    return {urlparse(url).hostname for n in root.iter() for text in names(n)
             for url in re.findall(r'https://[a-zA-Z0-9.-]+', text)}


def split_android_sections(root):
    sections = {}
    for key, title in [('api', '应用接口环境'), ('web', '网页环境')]:
        heading = control(root, title)
        if heading is None:
            raise EnvironmentBlocked('无法唯一定位'+title)
        top = center(heading)[1]
        addresses = [(center(n)[1], urlparse(value).hostname) for n in root.iter()
                     for value in names(n) if value.startswith('https://') and center(n)[1] > top]
        if not addresses:
            raise EnvironmentBlocked(title+'缺少可核对的地址')
        bottom, host = min(addresses)
        buttons = {}
        for label in ('正式', '测试', '预发布'):
            items = [n for n in matches(root, label) if top < center(n)[1] < bottom]
            if len(items) != 1:
                raise EnvironmentBlocked(title+'无法唯一定位'+label)
            buttons[label] = items[0]
        sections[key] = host, buttons
    return sections


SPLIT_TARGETS = {
    'qa': (('qa-print', '测试'), ('qa-threejsview', '测试')),
    'production': (('print', '正式'), ('mobile3dh5', '正式')),
    'h5_pre': (('print', '正式'), ('pre-threejsview', '预发布')),
}


def _android_hd_environment(root):
    # The checked property belongs to the parent radio, not the text node.
    # Ignore separate analytics and logging rows in the same developer panel.
    sections = [n for n in root.iter() if any('接口与网页环境' in names(child) for child in n)]
    if len(sections) != 1:
        raise EnvironmentBlocked('平板环境设置中未找到唯一的接口与网页分组')
    section, = sections
    choices = {k: control(section, label) for k, label in LABEL.items()}
    selected = [k for k, item in choices.items() if item is not None and any(
        parent.get('checked') == 'true' and item in list(parent) for parent in section.iter())]
    expected = {'qa-print.wisebeginner3d.com','qa-threejsview-hd.wisebeginner3d.com'}
    if (any(item is None for item in choices.values()) or selected != ['qa']
            or environment_hosts(section) != expected):
        raise EnvironmentBlocked('平板应用或网页未处于 QA，或面板选项与地址不符，未变更环境')
    return 'qa', choices


def read_environment(root, platform):
    if not env_panel(root,platform):
        raise EnvironmentBlocked('未打开 App 环境设置')
    if platform=='ios':
        values={}
        for code,label in IOS_SETTINGS.items():
            node=control(root,label)
            if node is None:
                raise EnvironmentBlocked('无法唯一定位环境开关')
            _,cy=center(node)
            switches=[n for n in root.iter() if n.get('type')=='XCUIElementTypeSwitch'
                      and abs(center(n)[1]-cy)<10 and n.get('visible')!='false']
            if len(switches)!=1 or switches[0].get('value') not in ('0','1'):
                raise EnvironmentBlocked('无法读取环境开关状态')
            values[code]=(switches[0],switches[0].get('value')=='1')
        if values['h5_pre'][1]:
            mode = 'h5_pre'
        elif values['qa'][1]:
            mode = 'qa'
        else:
            mode = 'production'
        return mode, {key: pair[0] for key, pair in values.items()}
    if root.get('package') == 'com.kfb.model.hd':
        return _android_hd_environment(root)
    if matches(root, '应用接口环境'):
        sections = split_android_sections(root)
        for mode, pair in SPLIT_TARGETS.items():
            if all(sections[key][0] == prefix+'.wisebeginner3d.com'
                   for key, (prefix, _) in zip(('api', 'web'), pair)):
                return mode, sections
        return 'mixed', sections
    # Android repeats 正式/测试 in other groups. Restrict to the environment row.
    pre=control(root,'网页预发布')
    if pre is None:
        raise EnvironmentBlocked('无法定位网页预发布选项')
    controls={}
    for code,label in LABEL.items():
        candidates=[n for n in matches(root,label) if abs(center(n)[1]-center(pre)[1])<15]
        if len(candidates)!=1:
            raise EnvironmentBlocked('无法唯一定位接口与网页环境选项')
        controls[code]=candidates[0]
    selected=[k for k,n in controls.items() if n.get('selected')=='true' or n.get('checked')=='true']
    # The Android TextViews can report selected=false for the highlighted option.
    host_modes = {
        'pre-threejsview.wisebeginner3d.com': 'h5_pre',
        'qa-threejsview.wisebeginner3d.com': 'qa',
        'mobile3dh5.wisebeginner3d.com': 'production',
    }
    hosts = environment_hosts(root)
    modes = {mode for host, mode in host_modes.items() if host in hosts}
    if len(modes) > 1 or len(selected) > 1:
        raise EnvironmentBlocked('环境面板返回了多个网页环境')
    if modes:
        mode = modes.pop()
        if selected and selected[0] != mode:
            raise EnvironmentBlocked('网页地址与环境选项不一致')
        if mode != 'qa' or 'qa-print.wisebeginner3d.com' in hosts:
            return mode, controls
    if len(selected) == 1:
        return selected[0], controls
    raise EnvironmentBlocked('当前版本没有提供可核验的接口与网页环境状态')


def android_visual_source(data):
    from PIL import Image, ImageChops, ImageStat
    image=Image.open(io.BytesIO(data)).convert('RGB')
    w,h=image.size
    binary=Path(__file__).with_name('mobile_environment_anchors')
    if not binary.is_file():
        raise EnvironmentBlocked('设备界面忙，Runner 缺少本地界面识别组件')
    response=subprocess.run([str(binary)],input=data,capture_output=True,timeout=25,check=True)
    root=ET.Element('app',bounds=f'[0,0][{w},{h}]')
    def add(label,box):
        l,t,r,b=box
        return ET.SubElement(root,'node',text=label,bounds=f'[{l},{t}][{r},{b}]')
    for row in json.loads(response.stdout):
        l,t,r,b=row['bounds']
        if 0<=l<r<=w and 0<=t<b<=h:
            add(row['name'],(l,t,r,b))
    if matches(root,'接口与网页环境'):
        pre=control(root,'网页预发布')
        if pre is not None:
            for n in root:
                if n.get('text') not in LABEL.values() or abs(center(n)[1]-center(pre)[1])>15:
                    continue
                pixels=list(image.crop(bounds(n)).getdata())
                if sum(r-g>35 and r-b>25 for r,g,b in pixels)>len(pixels)*.035:
                    n.set('selected','true')
    elif matches(root,'我的设备') and matches(root,'打印记录'):
        # Compare the settings glyph with the one in the recorded profile header.
        template=Image.open(Path(__file__).with_name('mobile_environment_settings.png')).convert('L')
        header=image.crop((w*3//4,h//30,w,h//7)).convert('L')
        best=(1,None)
        for frac in (.052,.059,.065):
            size=max(12,round(w*frac))
            test=template.resize((size,size)).point(lambda v:255 if v<125 else 0)
            mask=header.point(lambda v:255 if v<125 else 0)
            for y in range(0,mask.height-size,max(1,size//18)):
                for x in range(0,mask.width-size,max(1,size//18)):
                    err=ImageStat.Stat(ImageChops.difference(mask.crop((x,y,x+size,y+size)),test)).mean[0]/255
                    if err<best[0]:
                        best=(err,(w*3//4+x,h//30+y,w*3//4+x+size,h//30+y+size))
        if best[0]<.16:
            add('设置',best[1])
    return root


class Android:
    platform='android'
    def __init__(self,adb,device,package):
        self.device_id = device
        self.adb=[adb,'-s',device]
        self.package=package
    def call(self,*args):
        result=subprocess.run([*self.adb,*args],capture_output=True,timeout=15)
        if result.returncode:
            raise EnvironmentBlocked('Android 设备操作失败')
        return result.stdout
    def source(self):
        data=self.call('exec-out','uiautomator','dump','/dev/tty')
        start,end=data.find(b'<?xml'),data.rfind(b'</hierarchy>')
        if start<0 or end<0:
            focused=self.call('shell','dumpsys','window').decode(errors='replace')
            if not re.search(r'mCurrentFocus=.*?\s'+re.escape(self.package)+r'/',focused):
                raise EnvironmentBlocked('当前界面不属于目标应用')
            return android_visual_source(self.call('exec-out','screencap','-p'))
        root=ET.fromstring(data[start:end+12])
        app=next((n for n in root.iter('node') if n.get('package')==self.package),None)
        if app is None:
            raise EnvironmentBlocked('当前界面不属于目标应用')
        return app
    def tap(self,x,y):
        self.call('shell','input','tap',str(x),str(y))
    def repeat_tap(self,x,y):
        # The Reno9 stayed in Settings at 14 taps and opened authorization at 15.
        command = f'cmd input tap {int(x)} {int(y)}'
        self.call('shell', '; '.join([command] * 15))
    def scroll(self,w,h):
        self.call('shell','input','swipe',str(w//2),str(h*3//4),str(w//2),str(h//3),'400')
    def back(self, root):
        self.call('shell', 'input', 'keyevent', 'KEYCODE_BACK')

    def enter_secret(self, value):
        # adb's input command has its own escaping rules. Send through stdin, never argv or logs.
        if not re.fullmatch(r'[A-Za-z0-9._-]+', value):
            raise EnvironmentBlocked('此 Android 输入方式不支持该授权值的字符')
        request = subprocess.run([*self.adb, 'shell'], input=('input text '+value+'\nexit\n').encode(),
                                 capture_output=True, timeout=6)
        if request.returncode:
            raise EnvironmentBlocked('Android 授权输入未完成')

    def dismiss_intro(self):
        from PIL import Image, ImageChops, ImageStat
        def matches_crop(screen, name, box):
            sample = Image.open(Path(__file__).with_name(name)).convert('RGB')
            diff = ImageChops.difference(screen.resize((280,622)).crop(box), sample)
            return max(ImageStat.Stat(diff).mean) < 10
        def screen():
            return Image.open(io.BytesIO(self.call('exec-out','screencap','-p'))).convert('RGB')
        image = screen()
        if not matches_crop(image,'mobile_environment_intro.png',(25,38,253,184)):
            return False
        w,h=image.size
        for _ in range(4):
            self.call('shell','input','swipe',str(w*8//10),str(h//2),str(w//6),str(h//2),'330')
            time.sleep(.45)
        if not matches_crop(screen(),'mobile_environment_intro_start.png',(35,513,244,550)):
            raise EnvironmentBlocked('引导页未显示开启按钮')
        self.tap(w//2,round(h*530/622))
        return True

    def stop(self):
        self.call('shell','am','force-stop',self.package)
    def restart(self):
        self.stop()
        if subprocess.run([*self.adb,'shell','pidof',self.package],capture_output=True,timeout=5).returncode!=1:
            raise EnvironmentBlocked('应用进程仍在运行')
        self.launch()
    def launch(self):
        power = self.call('shell','dumpsys','power').decode(errors='replace')
        if re.search(r'\bmWakefulness=(?:Asleep|Dozing|Dreaming)\b', power):
            self.call('shell','input','keyevent','KEYCODE_WAKEUP')
        policy = self.call('shell','dumpsys','window','policy').decode(errors='replace')
        guard = re.search(r'(?m)^( *)KeyguardServiceDelegate *\n((?:\1 +[^\n]+\n?)*)', policy)
        if guard and re.search(r'(?m)^ +showing=true$', guard[2]):
            if re.findall(r'(?m)^ +secure=(true|false)$', guard[2]) != ['false']:
                raise EnvironmentBlocked('Android 测试机处于系统锁屏')
            self.call('shell','wm','dismiss-keyguard')
        value=self.call('shell','cmd','package','resolve-activity','--brief',self.package).decode().splitlines()
        if not value or not value[-1].startswith(self.package+'/'):
            raise EnvironmentBlocked('无法识别启动 Activity')
        self.call('shell','am','start','-W','-n',value[-1])
        for _ in range(5):
            focused = self.call('shell','dumpsys','window').decode(errors='replace')
            if re.search(r'mCurrentFocus=.*?\s'+re.escape(self.package)+r'/', focused):
                return
            time.sleep(.5)
        raise EnvironmentBlocked('当前界面不属于目标应用')


class IOS:
    platform='ios'
    def __init__(self,port,package):
        self.base=f'http://127.0.0.1:{port}'
        self.package=package
        self.prefix=''
        r=self.call('POST','/session',{'capabilities':{'alwaysMatch':{}}})
        sid=r.get('sessionId') or (r.get('value') or {}).get('sessionId')
        if not sid or not re.fullmatch(r'[\w-]+',sid):
            raise EnvironmentBlocked('无法建立 iOS 环境核验会话')
        self.prefix='/session/'+sid
    def call(self,method,path,body=None):
        req=urllib.request.Request(self.base+self.prefix+path,method=method,headers={'Content-Type':'application/json'},
                                   data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=15) as r:
                raw=r.read(4_000_001)
            result=json.loads(raw) if len(raw)<=4_000_000 else {}
            if 'value' not in result or isinstance(result['value'],dict) and result['value'].get('error'):
                raise ValueError
            return result
        except (ValueError,OSError):
            raise EnvironmentBlocked('iOS 环境核验会话不可用') from None
    def close(self):
        self.call('DELETE','')
    def source(self):
        if self.call('GET','/wda/activeAppInfo')['value'].get('bundleId')!=self.package:
            raise EnvironmentBlocked('iPhone 前台应用不匹配')
        return ET.fromstring(self.call('GET','/source')['value'])
    def touch(self,x,y,end=None):
        steps=[dict(type='pointerMove',duration=0,x=x,y=y),dict(type='pointerDown',button=0)]
        if end:
            steps.append(dict(type='pointerMove',duration=350,x=end[0],y=end[1]))
        steps.append(dict(type='pointerUp',button=0))
        self.call('POST','/actions',{'actions':[dict(type='pointer',id='env',parameters={'pointerType':'touch'},actions=steps)]})
    def tap(self,x,y):
        self.touch(x,y)
    def click_element(self, node):
        x, y = center(node)
        items = self.call('POST','/elements',{'using':'class name','value':node.get('type')})['value']
        matches = []
        for item in items:
            uid = next(iter(item.values()))
            rect = self.call('GET','/element/'+uid+'/rect')['value']
            if abs(rect['x']+rect['width']/2-x)<3 and abs(rect['y']+rect['height']/2-y)<3:
                matches.append(uid)
        if len(matches) != 1:
            raise EnvironmentBlocked('无法唯一确认 iOS 控件')
        self.call('POST','/element/'+matches[0]+'/click',{})

    def repeat_tap(self,x,y):
        steps=[dict(type='pointerMove',duration=0,x=x,y=y)]
        for _ in range(15 if self.package == 'com.kfb.3dhd' else 8):
            steps.extend([dict(type='pointerDown',button=0),dict(type='pause',duration=40),
                          dict(type='pointerUp',button=0),dict(type='pause',duration=65)])
        self.call('POST','/actions',{'actions':[dict(type='pointer',id='env',parameters={'pointerType':'touch'},actions=steps)]})
    def viewport_height(self):
        return int(self.call('GET','/window/size')['value']['height'])
    def scroll(self,w,h):
        self.touch(w//2,h*3//4,(w//2,h//3))
    def launch(self):
        self.call('POST','/wda/apps/launch',{'bundleId':self.package})
    def back(self, root):
        for label in ('mine v2 settings back', '返回', 'Back', '关闭'):
            button = control(root, label)
            if button is not None:
                self.tap(*center(button))
                return
        size = self.call('GET', '/window/size')['value']
        y = int(size['height']) // 2
        self.touch(2, y, (int(size['width']) * 3 // 4, y))

    def enter_secret(self, value):
        self.call('POST', '/wda/keys', {'value': list(value)})

    def stop(self):
        self.call('POST','/wda/apps/terminate',{'bundleId':self.package})
    def restart(self):
        self.stop()
        if self.call('POST','/wda/apps/state',{'bundleId':self.package})['value']!=1:
            raise EnvironmentBlocked('iOS 应用未完全退出')
        self.launch()


def ios_button(root, label):
    items = [n for n in matches(root, label) if n.get('type') == 'XCUIElementTypeButton']
    return items[0] if len(items) == 1 else None


_HD_APPS = {'ios': 'com.kfb.3dhd', 'android': 'com.kfb.model.hd'}
_PHONE_APPS = {'ios': 'com.kfb.3d', 'android': 'com.kfb.model'}


def authorize_panel(device, root, *, qa_android_phone=False):
    # HD and phone share the same local environment-viewer credential on each
    # platform. Never derive a credential file name from untrusted job input.
    profile = _PHONE_APPS.get(device.platform)
    package = device.package
    if not profile or package not in (profile, _HD_APPS[device.platform]):
        raise EnvironmentBlocked('开发者授权页的应用不匹配')
    if qa_android_phone and (device.platform != 'android' or package != profile
                             or not _android_phone_dialog(root)):
        raise EnvironmentBlocked('未确认手机开发者授权页面')
    if package != profile and not _developer_dialog(root, device.platform):
        raise EnvironmentBlocked('未确认平板开发者授权页面')
    if device.platform == 'android':
        field = control(root, package + ':id/bd_develop_act_pwd')
        submit = control(root, package + ':id/bd_develop_act_ok')
    else:
        fields = [n for n in root.iter() if n.get('type') == 'XCUIElementTypeSecureTextField'
                  and n.get('visible') != 'false']
        field = fields[0] if len(fields) == 1 else None
        submit = ios_button(root, '同意免责声明并进入开发者模式')
    if field is None or submit is None:
        raise EnvironmentBlocked('无法唯一定位开发者授权输入框与确认按钮')
    file = Path.home() / 'Library/Application Support/Midscene/environment-access' / (device.platform+'-'+profile)
    try:
        with os.fdopen(os.open(file, os.O_RDONLY | os.O_NOFOLLOW)) as stream:
            metadata = os.fstat(stream.fileno())
            if (not stat.S_ISREG(metadata.st_mode) or metadata.st_uid != os.getuid()
                    or metadata.st_mode & 0o077):
                raise EnvironmentBlocked('Runner 开发者授权配置权限不正确')
            value = stream.read(256).strip()
    except OSError:
        raise EnvironmentBlocked('Runner 尚未配置此应用的开发者授权') from None
    if not value or len(value) >= 255:
        raise EnvironmentBlocked('Runner 的开发者授权配置无效')
    device.tap(*center(field))
    if qa_android_phone or package != profile or (device.platform == 'ios' and matches(root, '退出切换')):
        current = device.source()
        if not (_android_phone_dialog(current) if qa_android_phone else _developer_dialog(current, device.platform)):
            raise EnvironmentBlocked('开发者授权页已变化，未输入')
        if device.platform == 'android':
            entry = control(current, package + ':id/bd_develop_act_pwd')
            if entry.get('focused') != 'true' or entry.get('text', '') not in ('', '请输入密码', entry.get('hint')):
                raise EnvironmentBlocked('开发者授权输入框非空或未聚焦，已停止')
        else:
            entry = next(n for n in current.iter() if n.get('type') == 'XCUIElementTypeSecureTextField'
                         and n.get('visible') != 'false')
            if entry.get('value') not in (None, '', '请输入密码', entry.get('placeholderValue')):
                raise EnvironmentBlocked('开发者授权输入框非空，已停止')
    device.enter_secret(value)
    # Re-locate after the keyboard changes the layout.
    updated = device.source()
    submit = control(updated, package + ':id/bd_develop_act_ok') if device.platform == 'android' else ios_button(updated, '同意免责声明并进入开发者模式')
    if (submit is None or (package != profile and not _developer_dialog(updated, device.platform))
            or (qa_android_phone and not _android_phone_dialog(updated, filled=True))):
        raise EnvironmentBlocked('输入后无法定位开发者授权确认按钮')
    device.tap(*center(submit))


def _tablet_entry(root, platform, width, height):
    """Locate the empty setting margin using the version row and sign-out button."""
    version, logout = control(root, '魔法版本'), control(root, '退出登录')
    if version is None or logout is None or not matches(root, '设置') or not matches(root, '清理缓存空间'):
        raise EnvironmentBlocked('平板设置页未显示完整的版本和退出区域')
    rows = [n for n in root.iter() if version in list(n.iter()) and (
        n.get('type') == 'XCUIElementTypeButton' if platform == 'ios'
        else n.get('resource-id') == 'com.kfb.model.hd:id/item_version')]
    if len(rows) != 1:
        raise EnvironmentBlocked('平板设置页版本行不唯一')
    left, top, right, bottom = bounds(rows[0])
    if not (0 < left < right < width - 32 and 0 < top < bottom <= bounds(logout)[1]
            and bounds(logout)[2] <= right and bounds(logout)[3] <= height):
        raise EnvironmentBlocked('平板设置页没有可安全定位的空白区域')
    x = (width + right) // 2
    y = center(logout if platform == 'ios' else rows[0])[1]
    for n in root.iter():
        if n.get('visible') == 'false':
            continue
        l,t,r,b = bounds(n)
        if l <= x < r and t <= y < b:
            if (n.get('type') in ('XCUIElementTypeButton','XCUIElementTypeSwitch','XCUIElementTypeStaticText')
                    or n.get('text') or n.get('content-desc')
                    or (n.get('clickable') == 'true' and (l,t,r,b) != (0,0,width,height)
                        and n.get('resource-id') != 'com.kfb.model.hd:id/personal_setting_content')):
                raise EnvironmentBlocked('平板设置页空白区域被遮挡，未点击')
    return x, y


def _tablet_navigation(root, platform):
    """Only use the tablet sidebar and the profile's own gear."""
    if matches(root, '我的设备'):
        if platform == 'ios' and matches(root, '打印记录'):
            return ios_button(root, 'mine setting')
        if platform == 'android' and matches(root, 'com.kfb.model.hd:id/personal_profile'):
            return control(root, '设置')
        return None
    home, mine = control(root, '首页'), control(root, '我的')
    if home is None or mine is None or abs(center(home)[0] - center(mine)[0]) > 30:
        return None
    if platform == 'ios':
        if mine.get('type') != 'XCUIElementTypeStaticText' or not matches(root, '创作'):
            return None
    elif mine.get('checked') == 'true':
        return None
    return mine


def _android_phone_account(root):
    package = _PHONE_APPS['android']
    row = control(root, '修改手机号')
    if (root.get('package') != package or row is None or row.get('package') != package
            or row.get('resource-id') != package+':id/tv_title'
            or control(root, '账户与安全') is None):
        return None
    _, top, right, bottom = bounds(row)
    values = [n for n in root.iter() if n.get('package') == package
              and n.get('resource-id') == package+':id/tv_right_text'
              and n.get('visible') != 'false' and n.get('visible-to-user') != 'false'
              and right <= bounds(n)[0] < bounds(n)[2] and top <= center(n)[1] <= bottom]
    if len(values) == 1:
        value = re.sub(r'[ -]', '', values[0].get('text', ''))
        hit = re.fullmatch(r'(?:\+?86)?(1[3-9]\d)(?:\d{4}|\*{4})(\d{4})', value)
        if hit:
            return hit[1] + '****' + hit[2]
    return None


def _read_android_account(device, button):
    # The phone's profile card can contain unrelated numbers. Read the
    # account row without ever opening the phone-change or logout controls.
    device.tap(*center(button))
    for _ in range(2):
        time.sleep(.4)
        root = device.source()
        if device.visible and _android_phone_account(root):
            device.back(root)
            return
    raise EnvironmentBlocked('账户与安全页未显示唯一手机号，未更改账号')


def _read_ios_account(device, button):
    # Account details are one level below Settings, not on the profile card.
    device.tap(*center(button))
    for _ in range(4):
        time.sleep(.4)
        root = device.source()
        back = ios_button(root, 'nav back black')
        if back is not None and matches(root, '账户与安全') and matches(root, '修改手机号') and (device.visible or device.short):
            device.tap(*center(back))
            return
    raise EnvironmentBlocked('账户与安全页未显示指定账号，未更改账号')


def _android_phone_dialog(root, *, filled=False):
    """Only the native phone environment viewer may receive a QA authorization."""
    app = _PHONE_APPS['android']
    if root.get('package') != app:
        return False
    entry = control(root, app + ':id/bd_develop_act_pwd')
    submit = control(root, app + ':id/bd_develop_act_ok')
    cancel = control(root, '退出切换')
    fields = [n for n in root.iter() if n.get('class') == 'android.widget.EditText'
              and n.get('visible') != 'false']
    if any(n is None or n.get('package') != app or n.get('enabled') != 'true'
           or n.get('clickable') != 'true' for n in (entry, submit, cancel)):
        return False
    return (fields == [entry] and control(root, '同意免责声明并进入开发者模式') is submit
            and submit.get('text') == '同意免责声明并进入开发者模式'
            and cancel.get('text') == '退出切换'
            and (filled or entry.get('text', '') in ('', '请输入密码')))


def _developer_dialog(root, platform):
    if platform == 'android':
        app = _HD_APPS['android']
        entry = control(root, app + ':id/bd_develop_act_pwd')
        submit = control(root, app + ':id/bd_develop_act_ok')
        return (entry is not None and submit is not None and control(root, '退出切换') is not None
                and entry.get('class') == 'android.widget.EditText'
                and '同意免责声明并进入开发者模式' in names(submit)
                and all(n.get('package') == app and n.get('enabled') == 'true' for n in (entry, submit)))
    if platform != 'ios':
        return False
    fields = [n for n in root.iter() if n.get('type') == 'XCUIElementTypeSecureTextField'
              and n.get('visible') != 'false' and bounds(n)[2] > bounds(n)[0]]
    return (len(fields) == 1 and ios_button(root, '退出切换') is not None
            and ios_button(root, '同意免责声明并进入开发者模式') is not None
            and not any(n.get('type') == 'XCUIElementTypeAlert' and n.get('visible') != 'false'
                        for n in root.iter()))


def open_panel(device, *, observe=False):
    missing_navigation = 0
    repeated_entry = False
    authorization_sent = False
    tablet = observe and device.package == _HD_APPS.get(device.platform)
    qa_android_phone = observe and device.platform == 'android' and device.package == _PHONE_APPS['android']
    scrolls = 0
    for attempt in range(14 if observe else 10):
        root=device.source()
        if env_panel(root,device.platform):
            return root
        if login_page(root):
            if observe:
                raise EnvironmentBlocked('只读检查需要已登录的 QA 账号')
            confirm_signed_in_after_restart(device)
            continue
        words={s for n in root.iter() if n.get('visible') != 'false' for s in names(n) if len(s)<45}
        if (observe and {'1','5','10','非常愿意'} <= words and words & {'不愿意','非常不愿意'}):
            raise EnvironmentBlocked('评分弹窗遮挡环境核验，未关闭或提交，待确认当前环境与账号')
        if any('开发者模式' in s or '请输入密码' in s for s in words):
            if observe:
                trusted = (_android_phone_dialog(root) if qa_android_phone else
                           (tablet or device.package == _PHONE_APPS['ios']) and _developer_dialog(root, device.platform))
                if not repeated_entry or not trusted:
                    raise EnvironmentBlocked('当前应用需要开发者授权，未验证环境')
            if authorization_sent:
                raise EnvironmentBlocked('App 未确认开发者授权，请检查 Runner 此应用的授权配置')
            if qa_android_phone:
                authorize_panel(device, root, qa_android_phone=True)
            else:
                authorize_panel(device, root)
            authorization_sent = True
            time.sleep(.9)
            continue
        if tablet and matches(root, '设置') and (matches(root, '家长手机号') or matches(root, '魔法版本')):
            if repeated_entry:
                raise EnvironmentBlocked('平板设置页未打开环境设置，请核对当前安装版入口')
            width, height = bounds(root)[2:]
            if device.platform == 'ios':
                size = device.call('GET','/window/size')['value']
                width, height = size['width'], size['height']
            if (not matches(root, '魔法版本') or not matches(root, '退出登录')
                    or bounds(matches(root, '退出登录')[0])[3] > height):
                if scrolls >= 2 or width <= 0 or height <= 0:
                    raise EnvironmentBlocked('平板设置页未显示完整的版本和退出区域')
                device.scroll(width, height)
                scrolls += 1
            else:
                device.repeat_tap(*_tablet_entry(root, device.platform, width, height))
                repeated_entry = True
            time.sleep(.85)
            continue
        if qa_android_phone and isinstance(device, _ProfileCheck) and not device.visible:
            security = control(root, '账户安全')
            if (security is not None and root.get('package') == security.get('package') == device.package
                    and security.get('resource-id') == device.package+':id/tv_title'
                    and matches(root, '设置') and matches(root, '个人资料') and matches(root, '清理缓存空间')):
                _read_android_account(device, security)
                time.sleep(.45)
                continue
        if (observe and isinstance(device, _ProfileCheck) and device.package == 'com.kfb.3d'
                and not device.visible and not device.short):
            security = ios_button(root, '账户安全')
            if security is not None and matches(root, '设置') and matches(root, '个人资料'):
                _read_ios_account(device, security)
                time.sleep(.45)
                continue
        if not tablet and (matches(root,'清理缓存空间') or matches(root,'我的下载') and matches(root,'打印审核')):
            qr=next((n for n in root.iter() if any('二维码' in s or 'qrcode' in s.lower() for s in names(n)) and bounds(n)[2]>bounds(n)[0]),None)
            if qr is None:
                # The Settings QR is the single square image between version and logout.
                version,logout=control(root,'版本'),control(root,'退出登录')
                if version is not None and logout is not None:
                    candidates=[n for n in root.iter() if 'Image' in (n.get('class') or n.get('type',''))
                                and center(version)[1]<center(n)[1]<center(logout)[1]
                                and (lambda b: b[2]-b[0]>25 and abs((b[2]-b[0])-(b[3]-b[1]))<=4)(bounds(n))]
                    if len(candidates)==1:
                        qr=candidates[0]
            viewport_height = device.viewport_height() if device.platform == 'ios' else bounds(root)[3]
            if (qr is not None and bounds(qr)[1] > 0
                    and bounds(qr)[3] + 20 < viewport_height):
                x,y=center(qr)
                if device.platform=='android':
                    # The Android recording shows the blank area to the right of the QR.
                    if qa_android_phone and (root.get('package') != device.package
                                             or qr.get('package') != device.package
                                             or not matches(root, '设置') or not matches(root, '清理缓存空间')):
                        raise EnvironmentBlocked('无法确认手机设置页的环境入口')
                    _, top, right, bottom = bounds(qr)
                    width = max(bounds(n)[2] for n in root.iter())
                    x = (right + width) // 2
                    y = top + (bottom - top) * 3 // 4
                if repeated_entry:
                    raise EnvironmentBlocked('设置页已定位，连点后仍未显示环境选项')
                device.repeat_tap(x, y)
                repeated_entry = True
                time.sleep(.8)
            else:
                w=max((bounds(n)[2] for n in root.iter()),default=0)
                h=max((bounds(n)[3] for n in root.iter()),default=0)
                if device.platform=='ios':
                    h=device.viewport_height()
                if attempt>=7 or w<=0 or h<=0:
                    raise EnvironmentBlocked('设置页未提供可定位的二维码或旁侧空白区域')
                device.scroll(w,h)
        else:
            find = ios_button if device.platform == 'ios' else control
            target = _tablet_navigation(root, device.platform) if tablet else find(root, '设置')
            if target is None and not tablet:
                target=find(root,'我的')
            if target is None:
                if device.platform == 'ios':
                    # A transition after a successful tap starts its own short navigation wait.
                    missing_navigation += 1
                    if missing_navigation >= 3:
                        raise IOSNavigationUnavailable('当前 iOS 页面未显示「我的」或「设置」入口')
                elif attempt >= 2:
                    raise EnvironmentBlocked('无法在当前应用界面定位「我的 → 设置」，请检查登录状态')
                time.sleep(.55)
                continue
            missing_navigation = 0
            device.tap(*center(target))
        time.sleep(.45)
    raise EnvironmentBlocked('无法打开环境设置，请核对应用版本与开发者模式')


def login_page(root):
    return any(matches(root, text) for text in ('手机一键登录', '获取验证码', '请输入验证码', '验证码登录', '手机号登录'))


def sign_in_test_account(device, root, target):
    backend = 'qa' if target == 'qa' else 'production'
    if target not in OPTIONS:
        raise EnvironmentBlocked('尚未确认登录服务环境')
    identifier = device.device_id if device.platform == 'android' else device.call('GET','/wda/device/info')['value'].get('uuid','')
    if not re.fullmatch(r'[A-Za-z0-9_-]+',identifier):
        raise EnvironmentBlocked('无法确认设备账号配置')
    if device.platform == 'android':
        if not login_focused(device):
            raise EnvironmentBlocked('前台不是指定 App 的登录页面')
    elif device.package != 'com.kfb.3d' or device.call('GET','/wda/activeAppInfo')['value'].get('bundleId') != device.package:
        raise EnvironmentBlocked('iPhone 前台不是指定 App')
    account = Path.home()/'Library/Application Support/Midscene/account-login'/f'{backend}-{device.package}-{identifier}.json'
    try:
        with os.fdopen(os.open(account, os.O_RDONLY | os.O_NOFOLLOW)) as f:
            st = os.fstat(f.fileno())
            if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077:
                raise EnvironmentBlocked('测试账号文件权限不正确')
            pair = json.loads(f.read(512))
        phone, code = pair['phone'], pair['code']
        if not re.fullmatch(r'1[0-9]{10}', phone) or not re.fullmatch(r'[0-9]{6}', code):
            raise ValueError()
    except (OSError, TypeError, KeyError, ValueError):
        raise EnvironmentBlocked('当前设备缺少有效的专用测试账号配置') from None
    if device.platform == 'ios':
        for label, value in [('请输入手机号',phone),('请输入验证码',code)]:
            fields = [n for n in root.iter() if n.get('type')=='XCUIElementTypeTextField' and n.get('visible')=='true' and n.get('value')==label]
            if len(fields)!=1:
                raise EnvironmentBlocked('无法确认 iOS 专用账号的空白输入框')
            device.tap(*center(fields[0]))
            device.enter_secret(value)
            root=device.source()
        login = ios_button(root,'登录')
        if login is None:
            raise EnvironmentBlocked('未定位 iOS 登录按钮')
        device.tap(*center(login))
        return
    for label, value in [('请输入手机号', phone), ('请输入验证码', code)]:
        field = control(root, label)
        if field is None:
            raise EnvironmentBlocked('未定位空白手机号或验证输入框')
        device.tap(*center(field))
        if not login_focused(device):
            raise EnvironmentBlocked('输入前登录页面焦点已变化')
        device.enter_secret(value)
        root = device.source()
    if 'mInputShown=true' in device.call('shell', 'dumpsys', 'input_method').decode(errors='replace'):
        device.back(root)
        time.sleep(.5)
    def submit_login():
        button = control(device.source(), '登录')
        if button is None:
            raise EnvironmentBlocked('目标 App 未显示登录按钮')
        if not login_focused(device):
            raise EnvironmentBlocked('提交前登录页面焦点已变化')
        device.tap(*center(button))
        time.sleep(.8)
    submit_login()
    root = device.source()
    consent = control(root, '勾选协议')
    if consent is not None and matches(root, '您还未勾选协议，请勾选协议'):
        device.tap(*center(consent))
        time.sleep(.6)
        if login_page(device.source()):
            submit_login()


def confirm_signed_in_after_restart(device, target=None):
    submitted = False
    for attempt in range(16):
        root = device.source()
        find = ios_button if device.platform == 'ios' else control
        entry = next((b for label in ('去登录','使用手机验证码登录','手机一键登录') if (b := find(root,label)) is not None),None)
        if (login_page(root) and matches(root,'获取验证码')) or any(n.get('type')=='XCUIElementTypeTextField' and n.get('visible')=='true' and n.get('value')=='请输入验证码' for n in root.iter()):
            if submitted or target not in OPTIONS:
                raise EnvironmentBlocked('App 要求手机号验证，当前环境账号尚未登录')
            submitted = True
            sign_in_test_account(device,root,target)
        elif entry is not None:
            device.tap(*center(entry))
        elif device.platform == 'ios':
            if ios_button(root,'设置') is not None:
                return
            profile = ios_button(root,'我的')
            if profile is not None:
                device.tap(*center(profile))
        elif matches(root,'我的') or matches(root,'首页') or matches(root,'打印记录'):
            return
        elif device.platform == 'android' and device.dismiss_intro():
            continue
        time.sleep(.7)
    raise EnvironmentBlocked('冷启动后未能识别登录状态')


def leave_settings(device, require_login, *, observe=False):
    saw_signed_in = False
    for _ in range(6):
        root = device.source()
        if matches(root, '有未保存的修改，立即生效？'):
            if observe:
                raise EnvironmentBlocked('存在未保存的环境设置，已停止')
            apply = control(root, '立即生效')
            if apply is None:
                raise EnvironmentBlocked('无法确认环境修改')
            device.tap(*center(apply))
            time.sleep(1)
        elif login_page(root):
            if not require_login:
                return
            raise EnvironmentBlocked('重启后的 App 仍在登录页')
        elif env_panel(root, device.platform):
            if device.platform == 'ios':
                close = ios_button(root,'关闭')
                if close is None:
                    raise EnvironmentBlocked('未定位 iOS 环境面板关闭按钮')
                device.tap(*center(close))
                time.sleep(.4)
                continue
            exit_control = control(root, '退出切换')
            if exit_control is None:
                device.back(root)
            else:
                device.tap(*center(exit_control))
        elif matches(root, '清理缓存空间') or matches(root, '打印审核'):
            if matches(root, '退出登录'):
                saw_signed_in = True
            if require_login and not saw_signed_in:
                width, height = bounds(root)[2:]
                if device.platform == 'ios':
                    height = device.viewport_height()
                if width > 0 and height > 0:
                    device.scroll(width, height)
                else:
                    raise EnvironmentBlocked('无法核对重启后的 App 登录状态')
            else:
                if observe and device.package == 'com.kfb.3dhd':
                    back = ios_button(root, 'mine back')
                    if back is None:
                        raise EnvironmentBlocked('平板设置页无法确认返回按钮')
                    device.tap(*center(back))
                else:
                    device.back(root)
        elif (device.platform == 'ios' and ios_button(root,'设置') is not None) or (matches(root, '我的设备') and matches(root, '打印记录')) or matches(root, '首页'):
            if require_login and not saw_signed_in:
                settings = control(root, '设置')
                if settings is None:
                    settings = control(root, '我的')
                if settings is None:
                    raise EnvironmentBlocked('已返回 App，尚未确认登录状态')
                device.tap(*center(settings))
            else:
                return
        elif control(root, '我的') is not None:
            # The native Home tab can be icon-only. Verify the profile after navigation.
            device.tap(*center(control(root, '我的')))
        elif any(matches(root, label) for label in ('手机号登录', '验证码登录', '立即登录')):
            raise EnvironmentBlocked('App 要求重新登录，请使用该环境的已授权账号登录')
        time.sleep(.45)
    raise EnvironmentBlocked('未能核对设置退出和 App 登录状态')


# Runner jobs execute sequentially on this process. Drop the prior proof before
# starting so a failed or interrupted check cannot validate the next case.
_verified_scopes = {}


class _AndroidReadback:
    """Retry only a fresh raw observation, below any dialog handler or gesture."""
    def __init__(self, device, progress):
        self.device = device
        self.progress = progress
        self.retried = False

    def __getattr__(self, name):
        return getattr(self.device, name)

    def source(self):
        while True:
            try:
                return self.device.source()
            except EnvironmentBlocked:
                raise
            except (subprocess.SubprocessError, ET.ParseError, OSError, ValueError) as error:
                kind = type(error).__name__
                if self.retried:
                    raise EnvironmentBlocked(f'Android 环境界面读取失败（{kind}），已停止') from None
                self.retried = True
                self.progress(f'Android 环境界面读取异常（{kind}），重新获取当前画面一次')


class _ProfileCheck:
    """Match only the signed-in account field, never a display name or device ID."""
    def __init__(self, device):
        self._device = device
        self.visible = set()
        self.short = set()

    def __getattr__(self, name):
        return getattr(self._device, name)

    def source(self):
        root = self._device.source()
        if self.platform == 'android' and self.package == _PHONE_APPS['android']:
            account = _android_phone_account(root)
            if account:
                self.visible.add(account)
            return root
        if self.package == _HD_APPS.get(self.platform) or self.package == 'com.kfb.3d':
            label, heading = (('修改手机号', '账户与安全') if self.package == 'com.kfb.3d'
                              else ('家长手机号', '设置'))
            row = control(root, label)
            if row is not None and matches(root, heading):
                _, top, right, bottom = bounds(row)
                for node in root.iter():
                    if (node.get('visible') == 'false' or bounds(node)[0] < right
                            or not top <= center(node)[1] <= bottom or bounds(node)[2] <= bounds(node)[0]):
                        continue
                    for value in names(node)[:4] + [node.get('value', '')]:
                        hit = re.fullmatch(r'(?:\+?86)?(1[3-9]\d)(?:\d{4}|\*{4})(\d{4})',
                                           re.sub(r'[ -]', '', value))
                        if hit:
                            self.visible.add(hit[1] + '****' + hit[2])
                        elif self.package == 'com.kfb.3d' and re.fullmatch(r'1[3-9]\d\*{6}\d{2}', value):
                            self.short.add(value)
            return root
        if any(matches(root, key) for key in ('退出登录', '个人资料', '我的设备', '账号与安全', '编辑资料')):
            for node in root.iter():
                if node.get('visible') == 'false' or bounds(node)[2] <= bounds(node)[0]:
                    continue
                for text in names(node)[:4] + [node.get('value', '')]:
                    hit = re.fullmatch(r'(?:手机号[：:]?)?(?:\+?86)?(1[3-9]\d)(?:\d{4}|\*{4})(\d{4})',
                                       re.sub(r'[ -]', '', text))
                    if hit:
                        self.visible.add(hit[1] + '****' + hit[2])
        return root


def _confirmation_path(job):
    """A local operator may attest one otherwise ambiguous iPhone account.

    No free text, model output or job flag grants this exception. The receipt
    is bound to the device, exact read-only script, app and expected mask.
    """
    key = [job[k] for k in ('device_id', 'target_package', 'qa_account_mask', 'yaml_content')]
    fingerprint = hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()
    return Path.home()/'Library/Application Support/Midscene/account-login'/('observe-'+fingerprint)


def _consume_confirmation(job):
    if (job.get('qa_observe') is not True or job.get('runtime_environment') != 'qa'
            or job.get('ui_execution_contract') != 'ui-v1' or job.get('target_package') != 'com.kfb.3d'
            or not job.get('yaml_content') or not job.get('device_id') or not job.get('ui_batch_id')):
        return False
    path = _confirmation_path(job)
    try:
        # Unlink is the single consumption point, including concurrent claims.
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
            info = os.fstat(stream.fileno())
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077
                    or info.st_nlink != 1 or not 0 <= time.time() - info.st_mtime < 900
                    or stream.read(64) != b'confirmed-visible-3-2'):
                return False
            path.unlink()
            return True
    except OSError:
        return False


def prepare_ios_qa_home(device, progress):
    """Ready the actual business launch. Only known campaigns can be closed.

    The YAML launch activates this running process. A second termination at
    that point would reintroduce the same overlay in front of the assertion.
    """
    guard = qa_ios_guard(device, progress, EnvironmentBlocked, bounds)
    if guard is device:
        raise EnvironmentBlocked('无法确认只读启动目标')
    progress('重新打开已核验的 QA 应用，保留业务弹窗')
    guard.restart()
    for _ in range(3):
        root = guard.source()
        if login_page(root):
            raise EnvironmentBlocked('重新启动后登录状态已失效')
        if matches(root, '首页') or matches(root, '我的'):
            return
        # A business popup may obscure every tab. Its contents are evaluated
        # by the unchanged script, never by this startup helper.
        time.sleep(.45)


def verify_in_scope(device, job, progress):
    target = job['runtime_environment']
    key = (device.platform, job['device_id'], job['target_package'])
    prior = _verified_scopes.pop(key, None)
    if job.get('qa_observe') is True:
        if target != 'qa' or device.package != job['target_package']:
            raise EnvironmentBlocked('只读环境检查目标不匹配')
        # No inherited proof, login or environment changes. The local credential
        # can only unlock the target app's own environment viewer.
        account = job.get('qa_account_mask')
        app = device
        device = qa_observe_guard(device, progress, EnvironmentBlocked, bounds)
        if account:
            device = _ProfileCheck(device)
        progress('只读核对当前安装版的接口、网页环境和登录状态')
        device.restart()
        panel = open_panel(device, observe=True)
        mode, controls = read_environment(panel, device.platform)
        if not _current_target(panel, device.platform, 'qa', mode, controls):
            raise EnvironmentBlocked('当前应用或网页未处于 QA，未变更环境')
        progress('测试环境已开启，预发布已关闭' if device.platform == 'ios'
                 else '已核对测试选项和当前应用的 QA 接口、网页地址')
        leave_settings(device if account else app, require_login=True, observe=True)
        if account:
            if len(device.visible) + len(device.short) > 1:
                raise EnvironmentBlocked('读取到多个账号或不同格式的账号，无法唯一核实指定账号，未切换账号')
            if device.short:
                if device.short != {account[:3] + '******' + account[-2:]}:
                    raise EnvironmentBlocked('当前登录账号可见位与指定账号不一致，未使用登录确认')
                if not _consume_confirmation(job):
                    raise EnvironmentBlocked('指定账号仅显示前 3 后 2 位，缺少一致的本次登录确认')
                progress('iPhone 仅显示手机号前 3 后 2 位，已匹配并使用本次登录确认')
            elif not device.visible:
                raise EnvironmentBlocked('未读取到指定账号的手机号，未切换账号')
            elif device.visible != {account}:
                field = '家长手机号' if device.package == _HD_APPS.get(device.platform) else '登录账号'
                raise EnvironmentBlocked(f'当前{field}与指定账号不一致，未切换账号')
            else:
                progress('已核对指定账号显示的手机号首三位和末四位')
        progress('已只读核验 QA 接口、网页环境及登录状态')
        return
    scope = job.get('runtime_environment_scope')
    scoped = isinstance(scope, str) and re.fullmatch(r'[a-f0-9]{64}', scope)
    if (scoped and prior and prior[:2] == (scope, target) and not job.get('release_install')
            and time.monotonic() - prior[3] < 30 * 60):
        progress('沿用同一构建首次环境回执 '+prior[2]+'，目标'+LABEL[target]+'，直接执行业务用例')
        _verified_scopes[key] = (*prior[:3], time.monotonic())
        return
    if isinstance(device, Android) and device.package == 'com.kfb.model':
        device = _AndroidReadback(device, progress)
    device = preflight_device(device, progress, EnvironmentBlocked, bounds)
    verify(device, target, progress)
    if scoped:
        _verified_scopes[key] = (scope, target, job['job_id'], time.monotonic())


def _current_target(panel, platform, target, mode, controls):
    if mode != target:
        return False
    if platform == 'ios':
        return all((controls[k].get('value') == '1') == (k == target) for k in IOS_SETTINGS)
    if panel.get('package') == 'com.kfb.model.hd':
        return target == 'qa' and _android_hd_environment(panel)[0] == target
    api = ('qa-print' if target == 'qa' else 'print') + '.wisebeginner3d.com'
    web = {'production':'mobile3dh5','qa':'qa-threejsview','h5_pre':'pre-threejsview'}[target] + '.wisebeginner3d.com'
    hosts = environment_hosts(panel)
    api_hosts = {'qa-print.wisebeginner3d.com', 'print.wisebeginner3d.com'}
    h5_hosts = {n+'.wisebeginner3d.com' for n in ('mobile3dh5','pre-threejsview','qa-threejsview')}
    return hosts & api_hosts == {api} and hosts & h5_hosts == {web}


def verify(device,target,progress, *, already_verified=False):
    if target not in OPTIONS:
        raise ValueError('无效的应用环境')
    device.launch()
    try:
        panel = open_panel(device)
    except IOSNavigationUnavailable:
        progress('首次环境预检未找到 iOS 原生入口，关闭并重新启动 App 后复查')
        device.restart()
        panel = open_panel(device)
    before, controls = read_environment(panel, device.platform)
    progress('环境预检：当前'+LABEL.get(before, '接口和网页分别配置')+'，目标'+LABEL[target])
    if already_verified and _current_target(panel, device.platform, target, before, controls):
        leave_settings(device, require_login=True)
        progress('本次实时配置与同组回执一致，已返回业务页面，跳过环境冷启动')
        progress('已核验当前环境为'+LABEL[target])
        return
    if device.platform == 'ios':
        desired = {'qa': target == 'qa', 'h5_pre': target == 'h5_pre'}
        for key, enabled in desired.items():
            if (controls[key].get('value') == '1') != enabled:
                device.click_element(controls[key])
                time.sleep(.4)
                _, controls = read_environment(open_panel(device), 'ios')
                if (controls[key].get('value') == '1') != enabled:
                    raise EnvironmentBlocked('无法确认环境开关已切换')
    elif before != target and 'api' in controls:
        for key, (prefix, label) in zip(('api', 'web'), SPLIT_TARGETS[target]):
            host, buttons = split_android_sections(open_panel(device))[key]
            if host != prefix+'.wisebeginner3d.com':
                device.tap(*center(buttons[label]))
                time.sleep(.4)
        panel = open_panel(device)
        after, controls = read_environment(panel, 'android')
        if not _current_target(panel, 'android', target, after, controls):
            raise EnvironmentBlocked('保存前接口和网页地址未同时匹配目标')
    elif before != target:
        device.tap(*center(controls[target]))
        time.sleep(.4)

    if device.platform == 'android' and before != target:
        expected_api = ('qa-print' if target == 'qa' else 'print') + '.wisebeginner3d.com'
        if expected_api not in environment_hosts(open_panel(device)):
            raise EnvironmentBlocked('保存前未能核实所选接口')
    leave_settings(device, require_login=False)
    progress('已退出环境设置，返回 App 业务页面')
    device.restart()
    progress('已确认原 App 进程退出，已重新启动')
    time.sleep(.8)
    confirm_signed_in_after_restart(device, target)
    expected_api = ('qa-print' if target == 'qa' else 'print') + '.wisebeginner3d.com'
    web = {'production':'mobile3dh5','qa':'qa-threejsview','h5_pre':'pre-threejsview'}[target] + '.wisebeginner3d.com'
    for attempt in range(6):
        panel = open_panel(device)
        after, controls = read_environment(panel, device.platform)
        if _current_target(panel, device.platform, target, after, controls):
            break
        if attempt == 5:
            message = ('重启后 App 测试开关或 H5 预发开关与目标不符' if device.platform == 'ios'
                       else '重启后正式接口或测试接口与所选网页地址不符')
            raise EnvironmentBlocked(message)
        progress('冷启动后环境尚未生效，继续回读')
        time.sleep(2)
    if device.platform == 'android':
        progress('冷启动回读：App 接口 '+expected_api+'，H5 网页 '+web)
    leave_settings(device, require_login=True)
    progress('已在重启后的 App 核对登录状态并返回业务页面')
    progress('切换后已关闭并重启 App，回读环境为'+LABEL[after])
