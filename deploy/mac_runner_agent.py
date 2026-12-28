"""Login recovery for an existing Mac phone runner. Never installs credentials or submits jobs."""
import argparse
import fcntl
import importlib.util
import shutil
import os
from pathlib import Path
import plistlib
import subprocess
import sys

# Local job admission only. QA report retention runs on a different filesystem.
LOCAL_MIN_FREE_BYTES = 5 * 1024**3
SERVICES = {'android': ('MidsceneAndroid', 'run-android.py'), 'ios': ('MidsceneIOS', 'run-preview.py')}


def settings(home, platform, local=False):
    directory, script = SERVICES[platform]
    root = home / 'Applications' / directory
    workspace = root / 'workspace' if platform == 'android' else home / 'midscene-runner'
    env = dict(line.split('=', 1) for line in (root / 'runner.env').read_text().splitlines()
               if '=' in line and not line.startswith('#'))
    runner = env.get('RUNNER_ID', '').strip().strip('"').strip("'")
    if not runner.startswith('mac-' + platform + '-') or not (root / script).is_file():
        raise ValueError('Runner identity or launcher missing')
    if Path(env.get('MIDSCENE_RUNNER_WORKSPACE', str(workspace)).strip().strip('"').strip("'")) != workspace:
        raise ValueError('unexpected workspace')
    if local:
        workspace = root / 'service-workspace'
        if workspace.is_symlink():
            raise ValueError('local workspace cannot be redirected')
        workspace.mkdir(mode=0o700, exist_ok=True)
    if not workspace.is_dir() or not os.access(workspace, os.W_OK):
        raise ValueError('mount the runner workspace before installation')
    return root, workspace, script, runner


def plan(home, platform, local=False):
    root, workspace, script, runner = settings(home, platform, local)
    label = 'com.midscene.runner.' + platform
    # Pin the mounted directory so a delayed volume cannot redirect writes to the system disk.
    return dict(Label=label, ProgramArguments=['/usr/bin/python3', str(root / 'runner_recover.py'),
                platform, '--start', str(workspace.resolve()), runner] + (['--local'] if local else []),
                WorkingDirectory=str(root), RunAtLoad=True, KeepAlive=True, ThrottleInterval=60,
                ProcessType='Background', Umask=0o077)


def serve_local(root, workspace, platform, runner_id):
    lock = (root / ('runner.lock' if platform == 'android' else 'preview.lock')).open('a')
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    for line in (root / 'runner.env').read_text().splitlines():
        if line.strip() and not line.lstrip().startswith('#') and '=' in line:
            key, value = line.split('=', 1)
            os.environ[key.strip()] = value.strip().strip(chr(34)).strip(chr(39))
    if os.environ['RUNNER_ID'] != runner_id or os.environ.get('MIDSCENE_RUNNER_PLATFORM', platform) != platform:
        raise ValueError('runner changed')
    os.environ.update(MIDSCENE_RUNNER_PLATFORM=platform, MIDSCENE_RUNNER_WORKSPACE=str(workspace))
    if platform == 'android':
        for name in ('DEVICE_ID','ANDROID_DEVICE_ID','ANDROID_SERIAL'):
            os.environ.pop(name, None)
    else:
        os.environ['PATH'] = '/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin'
    spec = importlib.util.spec_from_file_location('mac_phone_runner', root / 'mac-midscene-runner.py')
    runner = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = runner
    spec.loader.exec_module(runner)
    if runner.WORKSPACE != workspace or runner.RUNNER_ID != runner_id:
        raise ValueError('runner configuration mismatch')
    previous = runner.workspace_is_writable
    runner.workspace_is_writable = lambda path: has_space(path) and previous(path)
    if platform == 'android':
        runner.RUNNER_CAPABILITIES['explicit_target_only'] = True
        (root / 'runner.pid').write_text(str(os.getpid()) + chr(10))
    runner.main()


def has_space(path):
    return shutil.disk_usage(path).free >= LOCAL_MIN_FREE_BYTES


def start(home, platform, pinned, local=False):
    root, workspace, script, runner = settings(home, platform, local)
    if [str(workspace.resolve()), runner] != pinned:
        raise ValueError('workspace mount or runner identity changed')
    os.chdir(root)
    os.umask(0o077)
    log = root / 'runner-recovery.log'
    if log.exists() and log.stat().st_size > 4 * 1024 * 1024:
        log.replace(log.with_suffix('.log.1'))
    fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    os.dup2(fd, 1)
    os.dup2(fd, 2)
    os.close(fd)
    if local:
        return serve_local(root, workspace, platform, runner)
    # The original launcher holds the exclusive per-runner lock for the whole process.
    os.execl('/usr/bin/python3', 'python3', '-u', script)


def install(home, platform, local=False):
    definition = plan(home, platform, local)
    domain = 'gui/' + str(os.getuid())
    root = Path(definition['WorkingDirectory'])
    plist = home / 'Library/LaunchAgents' / (definition['Label'] + '.plist')
    plist.parent.mkdir(parents=True, exist_ok=True)
    for dest, content in [(root / 'runner_recover.py', Path(__file__).read_bytes()),
                          (plist, plistlib.dumps(definition))]:
        if dest.is_symlink() or (dest.exists() and dest.read_bytes() != content):
            raise ValueError('existing installation differs, leave active agent untouched')
        if not dest.exists():
            with dest.open('xb') as handle:
                handle.write(content)
    target = domain + '/' + definition['Label']
    if subprocess.run(['launchctl','print',target], stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL).returncode:
        subprocess.run(['launchctl','bootstrap',domain,str(plist)],check=True)
    print('Registered', target)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('platform', choices=SERVICES)
    parser.add_argument('--local', action='store_true')
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument('--install', action='store_true')
    group.add_argument('--start', nargs=2)
    args = parser.parse_args()
    os.umask(0o077)
    if sys.platform != 'darwin' or os.getuid() == 0:
        raise SystemExit('Use the existing Mac runner login')
    if args.install:
        install(Path.home(), args.platform, args.local)
    else:
        start(Path.home(), args.platform, args.start, args.local)
