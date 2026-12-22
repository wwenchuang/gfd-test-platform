"""Measure visible iOS business content using the selected phone's WDA and USB image stream."""
import base64
from contextlib import contextmanager
from functools import lru_cache
import importlib.util
import json
import math
import re
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request

from mobile_app_environment import IOS, EnvironmentBlocked, bounds, center, matches, open_panel, read_environment, leave_settings

DEVICE = '00008110-000150CC21C2801E'
PACKAGE = 'com.kfb.3d'
# Groups correspond to independent visible pieces of business content.
MARKERS = {
    '首页': [('主题专区',), ('掐丝珐琅',), ('推荐', '热门')],
    '成长': [('教材同步学',), ('建模大冒险',), ('科创乐园',)],
    '创作': [('自由创作', '角色手办','更多创作方式'), ('模型导入', '魔法涂鸦')],
    '广场': [('推荐',), ('最新',), ('精选', '测试内容', '货币符号')],
    '我的': [('我的成长',), ('打印记录',), ('创意积分', '个勋章挑战')],
    '印章': [('单章DIY',), ('立即定制',), ('创意展台', '把你的创意')],
    '掐丝珐琅': [('挂件',), ('书签','书页个性点缀'), ('吧唧', '创意展台')],
    '打印记录': [('打印记录',), ('筛选',), ('重新编辑', '打印编号', '暂无打印记录')],
    '我的设备': [('当前设备',), ('实时画面',), ('耗材颜色','自检校准')],
    '设备列表': [('我的设备','设备列表'), ('切换','暂无设备','暂无绑定设备'), ('添加设备',)],
    '我的成长': [('我的成长',), ('成长值', '经验值', '等级', '我的能力')],
    '成长报告': [('本周成长经验','本月成长经验','暂无成长报告'), ('成功打印','创作作品','本周报告')],
    '我的勋章': [('我的勋章',), ('勋章挑战',), ('已获得勋章', '成长成就')],
    '主题专区': [('主题专区',), ('光隅小灯具', '标题SDADASDA','测测测', '得我','主题封面卡片')],
    'Steam课程': [('STEAM', '科创课'), ('立即学习', '创意桌面玩具')],
    '印章生成3D预览图': [('你的印章已生成',), ('去打印',), ('制作完成',),('印章3D模型',)],
}

ROUTES = {
    '首页': ('成长','首页'), '成长': ('首页','成长'), '创作': ('首页','创作'),
    '广场': ('首页','广场'), '我的': ('首页','我的'), '印章': ('首页','印章'),
    '掐丝珐琅': ('首页','掐丝珐琅'), '打印记录': ('我的','打印记录'),
    '我的设备': ('我的','我的设备'), '设备列表': ('我的','我的设备','当前打印机'),
    '我的成长': ('我的','我的成长'), '成长报告': ('我的','我的成长','成长报告'),
    '我的勋章': ('我的','去看看'), '主题专区': ('首页','查看全部'),
    'Steam课程': ('成长','科创乐园'),
    '印章生成3D预览图': ('首页','印章','单章DIY，立即定制','猪','下一步：盖印效果','下一步：试盖效果','下一步：选择把手','牛','下一步：完成'),
}

def normalized(words):
    return [''.join(word.split()).upper() for word in words]

def hits(page, words):
    words = normalized(words)
    if page in ('我的设备','打印记录'):
        empty = next((w for w in words if any(text in w for text in
            ('还没有添加打印机','快去添加打印机','暂无绑定设备','暂无打印记录','暂无打印机'))),None)
        if empty and any(page in w for w in words):
            return [page,empty]
    return [next((marker for marker in group if any(marker.upper() in w for w in words)), '')
            for group in MARKERS[page]]

def visual_words(page, path, tokens):
    words = [token['text'] for token in tokens]
    if page=='印章生成3D预览图' and any('你的印章已生成' in word for word in words):
        from PIL import Image
        with Image.open(path) as source:
            model=source.convert('RGB').resize((100,200)).crop((31,34,69,64))
        gold=sum(r-b>60 and g-b>35 for r,g,b in model.getdata())
        return words + (['印章3D模型'] if gold > model.width*model.height*.09 else [])
    if page != '主题专区' or not any('主题专区' in row['text'] and row['y'] < .15 for row in tokens):
        return words
    # On this build theme covers are icon-only cards under the centered nav title.
    from PIL import Image
    with Image.open(path) as source:
        rgb = source.convert('RGB').resize((100,200))
    covers = 0
    for left, right in ((6,28),(36,58),(67,90)):
        pixels = list(rgb.crop((left,24,right,53)).getdata())
        if sum(b-r > 35 and b-g > 10 for r,g,b in pixels) > len(pixels)*.15:
            covers += 1
    return words + (['主题封面卡片'] if covers >= 2 else [])

def ready(page, words):
    return all(hits(page, words))

def interval(click_ack, negative_request, ready_response):
    low = 0 if negative_request is None else max(0, math.floor(negative_request - click_ack))
    return [low, math.ceil(ready_response)]

def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2))

def visible(root):
    return [n.get('label') or n.get('name','') for n in root.iter() if n.get('visible') == 'true']

def locate(root, name):
    if name == '当前打印机':
        # At Home the device name and idle indicator occupy the native header.
        title = matches(root, '当前设备')
        if not title:
            return None
        nodes = [n for n in root.iter() if n.get('visible') == 'true' and n.get('label','').startswith('EP')
                 and center(title[0])[1] < center(n)[1] < center(title[0])[1]+130]
    else:
        nodes = matches(root, name)
    buttons = [n for n in nodes if n.get('type') == 'XCUIElementTypeButton']
    nodes = buttons or nodes
    # A button and its own label can have slightly different centers.
    if nodes and max(center(n)[0] for n in nodes)-min(center(n)[0] for n in nodes)<15 and max(center(n)[1] for n in nodes)-min(center(n)[1] for n in nodes)<15:
        return center(nodes[0])
    return None

def screenshot(phone):
    return base64.b64decode(phone.call('GET','/screenshot')['value'])

def recognize(files):
    if not files:
        return []
    command = [str(ocr_binary()), *map(str,files)]
    data = subprocess.check_output(command, timeout=120, stderr=subprocess.DEVNULL)
    return [json.loads(line) for line in data.splitlines()]

@lru_cache(maxsize=1)
def ocr_binary():
    source = Path(__file__).with_name('mobile_loading_ocr.swift')
    # Keep each process's executable private, including during compilation.
    import atexit
    cache = tempfile.TemporaryDirectory(prefix='midscene-loading-ocr-')
    atexit.register(cache.cleanup)
    binary = Path(cache.name)/'ocr'
    subprocess.run(['swiftc',str(source),'-o',str(binary)],check=True,timeout=60,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return binary

def navigation_point(phone, root, name, temp):
    point = locate(root, name)
    if point or name == '当前打印机':
        return point
    image = temp/'nav.png'
    image.write_bytes(screenshot(phone))
    words = [row for row in recognize([image])[0] if normalized([row['text']]) == normalized([name])]
    if len(words) == 1:
        size = phone.call('GET','/window/size')['value']
        return (round(words[0]['x']*size['width']), round(words[0]['y']*size['height']))

@contextmanager
def mjpeg(device):
    with socket.socket() as probe:
        probe.bind(('127.0.0.1',0))
        port = probe.getsockname()[1]
    process = subprocess.Popen(['iproxy','-u',device,f'{port}:9100','-s','127.0.0.1'],
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        for _ in range(25):
            try:
                if process.poll() is not None:
                    raise EnvironmentBlocked('iOS 连续画面 USB 转发已退出')
                stream = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                    f'http://127.0.0.1:{port}',timeout=4)
                break
            except OSError:
                time.sleep(.1)
        else:
            raise EnvironmentBlocked('iOS 连续画面服务未就绪')
        with stream:
            if process.poll() is not None:
                raise EnvironmentBlocked('无法确认连续画面转发归属')
            yield stream
    finally:
        process.terminate()
        process.wait(timeout=3)

def receive(stream, directory, frames, done):
    last = 0
    while not done.is_set():
        line = stream.readline(512)
        if not line:
            return
        if not line.lower().startswith(b'content-length:'):
            continue
        length = int(line.split(b':')[1])
        if not 1 <= length <= 8_000_000 or stream.readline(512).strip():
            return
        data = stream.read(length)
        receipt = time.monotonic()
        if len(data) != length:
            return
        if receipt-last < .12:
            continue
        path = directory/f'frame-{len(frames):03}.jpg'
        path.write_bytes(data)
        frames.append((path,receipt))
        last = receipt

def redact(image, tokens):
    from PIL import ImageDraw
    image = image.convert('RGB')
    w,h = image.size
    draw = ImageDraw.Draw(image)
    def cover(left,top,right,bottom):
        draw.rectangle((int(left*w),int(top*h),int(right*w),int(bottom*h)),fill=(62,68,74))
    words=normalized([r['text'] for r in tokens])
    if any('我的成长' in v for v in words) and any('耗材商城' in v for v in words):
        cover(.04,.12,.54,.25)
    for token,word in zip(tokens,words):
        if not re.search(r'EP(?:ONE|7)|[A-F\d]{7,}|1[3-9]\d{6}|打印编号|疯狂打卡', word):
            continue
        left,top,right,bottom=token['bounds']
        cover(max(0,left-.02),max(0,top-.005),min(1,right+.02),min(1,bottom+.005))
    return image

def classify_animation(page_frames, maximum_gap, received_content):
    if any(hit for _,hit in page_frames):
        return 'seen'
    if received_content and len(page_frames)>=2 and maximum_gap <= 250:
        return 'not_seen'
    return 'unknown'

def sheet(directory, frames, origin, readings):
    from PIL import Image, ImageDraw
    files = []
    for i in range(0,len(frames),16):
        group = frames[i:i+16]
        image = Image.new('RGB',(4*123, math.ceil(len(group)/4)*280),'white')
        draw=ImageDraw.Draw(image)
        for k,(path,ts) in enumerate(group):
            with Image.open(path) as original:
                raw=redact(original,readings[path])
                raw.thumbnail((120,258))
                x, y = k%4*123,k//4*280
                image.paste(raw,(x,y))
                draw.text((x,y+260),f'{round((ts-origin)*1000)} ms',fill='black')
        name = f'frames-{i//16+1}.jpg'
        image.save(directory/name, quality=78)
        files.append(name)
    return files

def capture(phone, device, page, point, directory, temp):
    from PIL import Image
    frames=[]
    done=threading.Event()
    with mjpeg(device) as stream:
        thread=threading.Thread(target=receive,args=(stream,temp,frames,done),daemon=True)
        thread.start()
        try:
            deadline=time.monotonic()+5
            while not frames and time.monotonic()<deadline:
                time.sleep(.02)
            if not frames:
                raise EnvironmentBlocked('没有取得点击前画面')
            origin=time.monotonic()
            acknowledged=True
            try:
                phone.tap(*point)
            except EnvironmentBlocked:
                # Rotation can interrupt a WDA response after the input is delivered.
                acknowledged=False
            ack=time.monotonic()
            # This fresh synchronous request can bound a positive loading/previous-page observation.
            synchronous={}
            for n,delay in enumerate((0,.7,1.6)):
                time.sleep(max(0,ack+delay-time.monotonic()))
                requested=time.monotonic()
                image=temp/f'direct-{n}.png'
                try:
                    image.write_bytes(screenshot(phone))
                except EnvironmentBlocked:
                    break
                synchronous[image]=(requested,time.monotonic())
            time.sleep(max(0,origin+(10 if page=='印章生成3D预览图' else 4.5)-time.monotonic()))
        finally:
            done.set()
            thread.join(5)
    sampled = [(f,t) for f,t in frames if t >= origin]
    previous = [(f,t) for f,t in frames if t < origin][-1:]
    photos=sorted(previous+sampled+[(p,v[1]) for p,v in synchronous.items()],key=lambda v:v[1])
    readings=recognize([p for p,_ in photos])
    from mobile_loading_android import flask_position, flask_references
    references=flask_references()
    audit=[]
    observations=[]
    animation_image=None
    legacy_image=None
    first=None
    negative=None
    found=None
    for (path,receipt),tokens in zip(photos,readings):
        words=visual_words(page,path,tokens)
        found_hits=hits(page, words)
        marks=[h for h in found_hits if h]
        if receipt < origin and all(found_hits):
            raise EnvironmentBlocked('起始画面已包含目标业务内容，无法测量本次跳转')
        elapsed=(receipt-origin)*1000
        with Image.open(path) as picture:
            box=flask_position(picture.convert('RGB'),references)
        old_text=any(('加载中' in w or '正在加载' in w) for w in words)
        if receipt>=origin and first is None and all(found_hits) and not old_text and not box:
            first,found=elapsed,path
        if path in synchronous and first is None and (old_text or box) and not all(found_hits):
            negative=(synchronous[path][0]-origin)*1000
        if first is None or elapsed <= first:
            observations.append((elapsed,bool(box)))
            if box and receipt>=origin and animation_image is None:
                animation_image=path
        if old_text and not box and receipt>=origin and legacy_image is None and (first is None or elapsed<=first):
            legacy_image=path
        audit.append({'legacy_loading_text':old_text and not box,'unified_flask':bool(box),'received_ms':round(elapsed,1),'matched':marks,'source':'WDA screenshot' if path in synchronous else 'WDA MJPEG'})
    readings_by_path={p:r for (p,_),r in zip(photos,readings)}
    evidence=sheet(directory,photos,origin,readings_by_path)
    if animation_image:
        with Image.open(animation_image) as raw:
            image=redact(raw,readings_by_path[animation_image])
            image.thumbnail((520,1120));image.save(directory/'animation.jpg',quality=86)
        evidence.append('animation.jpg')
    if legacy_image:
        with Image.open(legacy_image) as raw:
            image=redact(raw,readings_by_path[legacy_image])
            image.thumbnail((520,1120));image.save(directory/'legacy-loading.jpg',quality=86)
        evidence.append('legacy-loading.jpg')
    final=found or photos[-1][0]
    final_name='ready.jpg' if found is not None else 'last.jpg'
    with Image.open(final) as raw:
        image=redact(raw,readings_by_path[final])
        image.thumbnail((520,1120))
        image.save(directory/final_name,quality=86)
    evidence.append(final_name)
    write_json(directory/'timing.json',{'input':'WDA 点击发送至返回', 'click_ack_ms':round((ack-origin)*1000,1),
               'click_acknowledged':acknowledged,'direct_request_ms':[round((v[0]-origin)*1000,1) for v in synchronous.values()],'required_content':MARKERS[page],'frames':audit})
    evidence.append('timing.json')
    gaps=[b[0]-a[0] for a,b in zip(observations,observations[1:])]
    max_gap=max(gaps,default=float('inf'))
    animation=classify_animation([(ts,seen) for ts,seen in observations if ts>=0],max_gap,found is not None)
    result=dict(page=page,status='observed' if first is not None else 'inconclusive',
                animation=animation,evidence=evidence,
                detail='WDA 点击发出至首帧可识别业务内容，USB 收帧时间给出上界；逐帧与统一烧瓶图样比对。' if found else
                       '已实际点击入口，观察窗口内首屏业务内容未全部识别。')
    if animation=='not_seen':
        result['detail']+=f' 就绪前采样间隔最大 {math.ceil(max_gap)} ms，已检查的画面未见统一烧瓶。'
    elif animation=='seen':
        result['animation_first_range_ms']=[0,math.ceil(next(ts for ts,seen in observations if ts>=0 and seen))]
        result['detail']+=' 就绪前捕获统一烧瓶，见 animation.jpg；时间上界取首次 USB 收帧。'
    else:
        result['detail']+=' 采样覆盖不足以排除短暂动画。'
    if legacy_image:
        result['legacy_loading']='seen'
        result['detail']+=' 另见旧式加载文字，未计入统一烧瓶。'
    if not acknowledged:
        result['detail']+=' WDA 点击回执中断，实际导航以画面核对。'
        negative=None
    if page=='印章生成3D预览图':
        result['timing_scope']='generation_and_navigation'
    if first is not None:
        result['duration_range_ms']=interval((ack-origin)*1000,negative,first)
    return result

def prepare(phone, page, temp):
    route=ROUTES[page]
    root=phone.source()
    if not (locate(root,'创作') and locate(root,'我的')):
        phone.restart()
        root=phone.source()
    for name in route[:-1]:
        point=navigation_point(phone,root,name,temp)
        if point is None:
            raise EnvironmentBlocked('未定位前置入口「'+name+'」')
        phone.tap(*point)
        time.sleep(.45)
        root=phone.source()
    point=navigation_point(phone,root,route[-1],temp)
    if point is None:
        raise EnvironmentBlocked('未定位计时入口「'+route[-1]+'」')
    return point

def _measure(device_id,page,directory,port):
    from PIL import Image
    row=dict(page=page,status='blocked',animation='unknown',evidence=[])
    with tempfile.TemporaryDirectory(prefix='midscene-loading-frames-') as tmp:
        temp=Path(tmp)
        phone=IOS(port,PACKAGE)
        try:
            phone.call('POST','/appium/settings',{'settings':{'waitForIdleTimeout':0,'animationCoolOffTimeout':0,'screenshotQuality':2,'mjpegServerFramerate':20,'mjpegScalingFactor':70}})
            phone.launch()
            point=prepare(phone,page,temp)
            row=capture(phone,device_id,page,point,directory,temp)
            if phone.call('GET','/wda/activeAppInfo')['value'].get('bundleId')!=PACKAGE:
                raise EnvironmentBlocked('采集结束时前台应用发生变化')
        except EnvironmentBlocked as exc:
            row['detail']=str(exc)
            try:
                nav=temp/'navigation.png'
                nav.write_bytes(screenshot(phone))
                with Image.open(nav) as raw:
                    image=redact(raw,recognize([nav])[0])
                    image.thumbnail((520,1120));image.convert('RGB').save(directory/'navigation.jpg',quality=83)
                row['evidence']=['navigation.jpg']
            except (EnvironmentBlocked,OSError):
                pass
        finally:
            try:
                root=phone.source()
                home=locate(root,'首页')
                if home:
                    phone.tap(*home)
                else:
                    phone.restart()
                if not locate(phone.source(),'创作'):
                    raise EnvironmentBlocked('未确认恢复底部导航')
            except EnvironmentBlocked:
                row['detail']=row.get('detail','')+' 采集后未确认恢复首页。'
            finally:
                phone.close()
    write_json(directory/'result.json',row)
    return row

def measure(device_id,page,output_dir,*,wda_port=None):
    if device_id != DEVICE or page not in ROUTES:
        raise ValueError('iOS 设备或页面不在逐页采集范围内')
    directory=Path(output_dir)
    directory.mkdir(mode=0o700,parents=True,exist_ok=True)
    if wda_port is not None:
        return _measure(device_id,page,directory,wda_port)
    spec=importlib.util.spec_from_file_location('loading_mac_runner',Path(__file__).with_name('mac-midscene-runner.py'))
    runner=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    state=runner.http_json('GET','/api/runners',timeout=10)
    devices=[d for d in state.get('devices',[]) if d.get('device_id')==device_id]
    if len(devices)!=1 or devices[0].get('usage_status')!='idle' or devices[0].get('active_job_id'):
        raise EnvironmentBlocked('指定 iPhone 未确认空闲')
    with runner.ios_usb_forward(device_id) as port:
        phone=IOS(port,PACKAGE)
        try:
            phone.launch()
            if read_environment(open_panel(phone),'ios')[0]!='qa':
                raise EnvironmentBlocked('指定 iPhone 当前不在 QA 环境')
            leave_settings(phone,True)
        finally:
            phone.close()
        return _measure(device_id,page,directory,port)
