"""Verify the native environment controls without logging their private fields."""
import io
import json
from pathlib import Path
import re
import subprocess
import time
import urllib.request
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

LABEL = {'production':'正式','qa':'测试','h5_pre':'网页预发布'}
IOS_SETTINGS = {'qa':'测试环境','h5_pre':'预发版环境'}
OPTIONS = ('production','qa','h5_pre')


class EnvironmentBlocked(RuntimeError):
    pass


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
    return bool(matches(root,'接口与网页环境') if platform=='android' else
                matches(root,'测试环境') and matches(root,'预发版环境'))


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
        'threejsview.wisebeginner3d.com': 'production',
    }
    hosts = {urlparse(url).hostname for n in root.iter() for text in names(n)
             for url in re.findall(r'https://[a-zA-Z0-9.-]+', text)}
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
        self.call('shell', 'for n in 1 2 3 4 5 6 7 8 9 10; do ' +
                  f'input tap {int(x)} {int(y)}; sleep 0.10; done')
    def scroll(self,w,h):
        self.call('shell','input','swipe',str(w//2),str(h*3//4),str(w//2),str(h//3),'400')
    def stop(self):
        self.call('shell','am','force-stop',self.package)
    def restart(self):
        self.stop()
        if subprocess.run([*self.adb,'shell','pidof',self.package],capture_output=True,timeout=5).returncode!=1:
            raise EnvironmentBlocked('应用进程仍在运行')
        self.launch()
    def launch(self):
        value=self.call('shell','cmd','package','resolve-activity','--brief',self.package).decode().splitlines()
        if not value or not value[-1].startswith(self.package+'/'):
            raise EnvironmentBlocked('无法识别启动 Activity')
        self.call('shell','am','start','-W','-n',value[-1])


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
    def repeat_tap(self,x,y):
        steps=[dict(type='pointerMove',duration=0,x=x,y=y)]
        for _ in range(10):
            steps.extend([dict(type='pointerDown',button=0),dict(type='pause',duration=55),
                          dict(type='pointerUp',button=0),dict(type='pause',duration=70)])
        self.call('POST','/actions',{'actions':[dict(type='pointer',id='env',parameters={'pointerType':'touch'},actions=steps)]})
    def viewport_height(self):
        return int(self.call('GET','/window/size')['value']['height'])
    def scroll(self,w,h):
        self.touch(w//2,h*3//4,(w//2,h//3))
    def launch(self):
        self.call('POST','/wda/apps/launch',{'bundleId':self.package})
    def stop(self):
        self.call('POST','/wda/apps/terminate',{'bundleId':self.package})
    def restart(self):
        self.stop()
        if self.call('POST','/wda/apps/state',{'bundleId':self.package})['value']!=1:
            raise EnvironmentBlocked('iOS 应用未完全退出')
        self.launch()


def open_panel(device):
    last_entry=None
    repeated_entry = False
    for attempt in range(10):
        root=device.source()
        if env_panel(root,device.platform):
            return root
        words={s for n in root.iter() for s in names(n) if len(s)<45}
        if any('开发者模式' in s or '请输入密码' in s for s in words):
            raise EnvironmentBlocked('请先在该设备完成开发者模式授权，再复验')
        if matches(root,'清理缓存空间') or matches(root,'我的下载') and matches(root,'打印审核'):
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
                    _, top, right, bottom = bounds(qr)
                    width = max(bounds(n)[2] for n in root.iter())
                    x = (right + width) // 2
                    y = top + (bottom - top) * 3 // 4
                if last_entry == (x, y):
                    if repeated_entry:
                        raise EnvironmentBlocked('设置页已定位，操作录屏所示入口后仍未显示环境选项')
                    device.repeat_tap(x,y)
                    repeated_entry = True
                    time.sleep(.8)
                else:
                    device.tap(x,y)
                last_entry=(x,y)
            else:
                w=max((bounds(n)[2] for n in root.iter()),default=0)
                h=max((bounds(n)[3] for n in root.iter()),default=0)
                if device.platform=='ios':
                    h=device.viewport_height()
                if attempt>=7 or w<=0 or h<=0:
                    raise EnvironmentBlocked('设置页未提供可定位的二维码或旁侧空白区域')
                device.scroll(w,h)
        else:
            target=control(root,'设置')
            if target is None:
                target=control(root,'我的')
            if target is None:
                if attempt<2:
                    time.sleep(.55)
                    continue
                raise EnvironmentBlocked('无法在当前应用界面定位「我的 → 设置」，请检查登录状态')
            device.tap(*center(target))
        time.sleep(.45)
    raise EnvironmentBlocked('无法打开环境设置，请核对应用版本与开发者模式')


def verify(device,target,progress):
    if target not in OPTIONS:
        raise ValueError('无效的应用环境')
    device.launch()
    before,controls=read_environment(open_panel(device),device.platform)
    progress('环境预检：当前'+LABEL[before]+'，目标'+LABEL[target])
    if before == target and target != 'h5_pre':
        progress('已核验当前环境为'+LABEL[target])
        return

    original_qa = None
    if device.platform == 'ios':
        original_qa = controls['qa'].get('value')
        desired = {'h5_pre': target == 'h5_pre'}
        if target != 'h5_pre':
            desired['qa'] = target == 'qa'
        for key, enabled in desired.items():
            if (controls[key].get('value') == '1') != enabled:
                device.tap(*center(controls[key]))
                time.sleep(.4)
                _, controls = read_environment(open_panel(device), 'ios')
                if (controls[key].get('value') == '1') != enabled:
                    raise EnvironmentBlocked('无法确认环境开关已切换')
    elif before != target:
        device.tap(*center(controls[target]))
        time.sleep(.4)

    device.restart()
    time.sleep(.8)
    after, controls = read_environment(open_panel(device), device.platform)
    if after != target:
        raise EnvironmentBlocked('应用重启后环境与选择不一致')
    if target == 'h5_pre' and original_qa is not None and controls['qa'].get('value') != original_qa:
        raise EnvironmentBlocked('重启后 H5 已切换，但 App 测试开关发生变化')
    progress('切换后已关闭并重启 App，回读环境为'+LABEL[after])
