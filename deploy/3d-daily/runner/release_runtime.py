"""Optional Mac Runner adapter. Exact task and platform matches only."""
import hashlib
import json
from pathlib import Path
import runpy
import plistlib
import re
import subprocess

ROOT = Path(__file__).resolve().parent


def task_key(tasks):
    return hashlib.sha256(json.dumps(tasks, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def battery_percent(platform, device, env):
    cmd = ([env.get('ADB_BIN') or 'adb', '-s', device, 'shell', 'dumpsys', 'battery']
           if platform == 'android' else ['ideviceinfo', '-u', device, '-q',
                                         'com.apple.mobile.battery', '-k', 'BatteryCurrentCapacity'])
    for _ in range(2):
        try:
            raw = subprocess.check_output(cmd, text=True, timeout=5, stderr=subprocess.DEVNULL)
            if platform == 'android':
                raw, = re.findall(r'(?m)^\s*level:\s*([0-9]+)\s*$', raw)
            if 0 <= int(raw) <= 100:
                return int(raw)
        except (OSError, ValueError, subprocess.SubprocessError):
            continue
    return None


def installed_build(platform, device, env):
    """No cache, no other device, no fallback to a version from the baseline."""
    def output(*args):
        return subprocess.check_output(args, timeout=10, stderr=subprocess.DEVNULL)

    try:
        if platform == 'android':
            raw = output(env.get('ADB_BIN') or 'adb', '-s', device, 'shell', 'dumpsys',
                         'package', 'com.kfb.model').decode()
            name, = set(re.findall(r'(?m)^\s*versionName=(\S+)', raw))
            build, = set(re.findall(r'(?m)^\s*versionCode=(\S+)', raw))
        elif platform == 'ios':
            apps = plistlib.loads(output('ideviceinstaller', '-u', device, 'list', '-b', 'com.kfb.3d', '--xml'))
            app, = [a for a in apps if a.get('CFBundleIdentifier') == 'com.kfb.3d']
            name, build = app['CFBundleShortVersionString'], str(app['CFBundleVersion'])
        else:
            raise ValueError
        if not re.fullmatch(r'[0-9]+(?:\.[0-9]+){1,3}', name) or not re.fullmatch(r'[0-9]+(?:\.[0-9]+)*', build):
            raise ValueError
        return name, build
    except (ValueError, TypeError, KeyError, AttributeError, OSError, subprocess.SubprocessError, plistlib.InvalidFileException):
        raise ValueError('ZXB_ENTRY_BLOCKED version') from None


def configure(env, tasks, root=ROOT):
    platform = env.get('MIDSCENE_ZXB_NAV_PLATFORM')
    original = env.get('MIDSCENE_ZXB_NAV_MODULE')
    if not original or platform not in ('android', 'ios'):
        return None
    digest = task_key(tasks)
    key = json.loads((root/'approved.json').read_text())[platform].get(digest)
    if not key:
        return None
    revision = key
    dynamic = key in ('D41:sample2', 'D44:sample2')
    if dynamic:
        env['ZXB_SAMPLE_GUARD'] = '1'
        key = key.split(':')[0]
        if runpy.run_path(str(root/'revise_daily.py'))['check_sample'](tasks) != key:
            raise ValueError('daily sample mismatch')
        if key == 'D44':
            env['ZXB_HISTORY_OWNER'] = '智小白用户8972'
    if platform=='ios' and key=='D01':
        env.update(QA_LOCAL_BASE_NAV=original, MIDSCENE_ZXB_NAV_MODULE=str(root/'ios_notification.cjs'))
    if platform=='ios' and key=='D07':
        env.update(QA_LOCAL_BASE_NAV=original, MIDSCENE_ZXB_NAV_MODULE=str(root/'coin_followup.cjs'))
    if platform=='ios' and key in ('D37','D38'):
        env.update(QA_LOCAL_BASE_NAV=original, MIDSCENE_ZXB_NAV_MODULE=str(root/'ios_privacy.cjs'))
    if platform=='android' and key=='D17':
        env.update(QA_LOCAL_BASE_NAV=original, MIDSCENE_ZXB_NAV_MODULE=str(root/'pattern.cjs'))
    if platform=='android' and key=='D10':
        env.update(QA_LOCAL_BASE_NAV=original, MIDSCENE_ZXB_NAV_MODULE=str(root/'mascot.cjs'))
    if key=='D29' or (key=='D32' and platform=='ios'):
        adapter = 'nav.cjs' if platform=='ios' else 'lesson_motion.cjs'
        env.update(QA_LOCAL_BASE_NAV=original, QA_LOCAL_PLAYER=str(root/'player.cjs'),
                   MIDSCENE_ZXB_NAV_MODULE=str(root/adapter))
    if (env.get('MIDSCENE_MODEL_BASE_URL','').rstrip('/')=='https://dashscope.aliyuncs.com/compatible-mode/v1'
            and not any(k in env for k in ('MIDSCENE_MODEL_RETRY_COUNT','MIDSCENE_MODEL_RETRY_INTERVAL'))
            and not any(k.startswith(('MIDSCENE_PLANNING_MODEL_', 'MIDSCENE_INSIGHT_MODEL_')) for k in env)):
        option = '--require '+json.dumps(str(root/'transport.cjs'),ensure_ascii=False)
        env.update(QA_DAILY_RECHECK_LINK='1',MIDSCENE_MODEL_RETRY_COUNT='0',
                   NODE_OPTIONS=(env.get('NODE_OPTIONS','')+' '+option).strip())
    # Only approved daily flows on the managed test phones. Keep the per-case adapter.
    policy = root / 'entry_policy.json'
    if policy.is_file():
        rule = json.loads(policy.read_text()).get(platform, {})
        device = env.get('ANDROID_SERIAL' if platform == 'android' else 'IOS_DEVICE_ID')
        original_app = 'com.kfb.3d' if platform=='ios' else 'com.kfb.model'
        legacy = key in rule.get('cases', [])
        # A scoped rollout leaves other approved revisions on their original module.
        pinned = rule.get('verified_guards', {}).get(digest)
        daily = (rule.get('daily_guard') is True or pinned is not None) and re.fullmatch(r'D[0-9]{2}', key)
        camera = legacy and rule.get('camera') == 'allow'
        launches = [step['launch'] for task in tasks for step in task['flow'] if 'launch' in step]
        if (device and device == rule.get('device') and launches and set(launches) == {original_app}
                and (daily or (legacy and (platform != 'ios' or camera)))):
            module = root/'entry_guard.cjs'
            if daily and pinned is not None:
                if not isinstance(pinned, str) or not re.fullmatch('[a-f0-9]{64}', pinned):
                    raise ValueError('invalid guard digest')
                module = root / f'entry_guard_{pinned}.cjs'
                if (module.is_symlink() or not module.is_file()
                        or hashlib.sha256(module.read_bytes()).hexdigest() != pinned):
                    raise ValueError('daily guard digest mismatch')
            if daily:
                env.update(ZXB_DAILY_GUARD='1', ZXB_ALLOW_CAMERA='1' if camera else '0')
                level = battery_percent(platform, device, env)
                env['ZXB_BATTERY'] = str(level) if level is not None else 'unknown'
                if key in ('D53', 'D63', 'D64', 'D65'):
                    try:
                        name, build = installed_build(platform, device, env)
                    except ValueError:
                        # Let the first protected step emit a structured blocker in the report.
                        name, build = '', ''
                    env.update(ZXB_INSTALLED_VERSION=name, ZXB_INSTALLED_BUILD=build)
            env.update(ZXB_ENTRY_CASE=key, ZXB_ENTRY_HISTORY='1' if key == 'D44' else '0',
                       ZXB_ENTRY_BASE=env['MIDSCENE_ZXB_NAV_MODULE'],
                       MIDSCENE_ZXB_NAV_MODULE=str(module))
    if dynamic and env.get('ZXB_ENTRY_CASE') != key:
        raise ValueError('daily sample device mismatch')
    return revision


def check_frames(job_dir, key, root=ROOT):
    if key == 'D44:sample2':
        try:
            report, = (job_dir/'midscene_run'/'report').glob('*.html')
            check = runpy.run_path(str(root/'daily_evidence.py'))['check_report']
            evidence = check(report, root/'ocr', '智小白用户8972')
        except Exception:
            evidence = dict(passed=False, reason='unreadable')
        (job_dir/'daily-evidence.json').write_text(json.dumps(evidence, ensure_ascii=False))
        return '' if evidence['passed'] else 'ZXB_EVIDENCE D44 ' + evidence['reason']
    modules={'D09':'recommendation','D44':'print_filter','D62':'device_recommendation'}
    if key not in modules:
        return ''
    module = modules[key]
    try:
        report, = (job_dir/'midscene_run'/'report').glob('*.html')
        check = runpy.run_path(str(root/(module+'.py')))['check_report']
        evidence = check(report, root/'ocr')
    except Exception as exc:
        evidence = {'passed':False,'readable':False,'reason':type(exc).__name__}
    (job_dir/(module+'.json')).write_text(json.dumps(evidence,ensure_ascii=False,indent=2))
    if evidence['passed']:
        return ''
    if not evidence.get('readable'):
        return key+' 回放无法核验，请复核原始截图'
    if key=='D62':
        return 'D62 推荐卡片、详情文件参数或返回后的模型不一致'
    return key+(' 推荐词未换组或重复' if key=='D09' else ' 本人筛选与重置的打印编号不符合预期')
