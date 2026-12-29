"""Archive settled Mac UI evidence only. No access to runner secrets or scheduling."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid

JOB = re.compile(r'(uib_[a-f0-9]{32})_[1-9][0-9]*_[1-9][0-9]*')
APPS = ('MidsceneAndroid', 'MidsceneIOS')
LABEL = 'com.midscene.runner.archive'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path, prefix=b''):
    h = hashlib.sha256(prefix)
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b''):
            h.update(chunk)
    return h.hexdigest()


def entries(folder):
    # Do not silently skip unreadable subtrees during verification.
    for item in folder.iterdir():
        yield item
        if stat.S_ISDIR(item.lstat().st_mode):
            yield from entries(item)


def inventory(folder, cutoff=None):
    require(folder.is_dir() and folder.resolve() == folder, 'unsafe root')
    files = {}
    for p in entries(folder):
        info = p.lstat()
        require(stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode), 'unexpected entry')
        if cutoff is not None:
            require(info.st_mtime <= cutoff, 'recent change')
        name = str(p.relative_to(folder))
        files[name] = None if stat.S_ISDIR(info.st_mode) else (info.st_size, digest(p))
    require('attempts.json' in files and 'final_result.json' in files, 'missing records')
    return files


def eligible(src, since, cutoff):
    result = src / 'final_result.json'
    return (JOB.fullmatch(src.name) and not src.is_symlink() and src.is_dir()
            and result.is_file() and not result.is_symlink()
            and since <= result.stat().st_mtime <= cutoff and src.stat().st_mtime <= cutoff)


def busy_batches(root, cutoff):
    active = set()
    for src in root.iterdir():
        match = JOB.fullmatch(src.name)
        if match and not src.is_symlink() and not eligible(src, 0, cutoff):
            active.add(match.group(1))
    return active


def receipt(src):
    data = json.loads((src / 'final_result.json').read_bytes())
    require(isinstance(data, dict) and data.get('job_id') == src.name
            and data.get('status') in ('passed', 'failed'), 'not final')
    report = Path(data.get('report_path') or '')
    require(report.resolve() == report and src in report.parents and report.is_file()
            and report.suffix == '.html' and report.stat().st_size, 'invalid report')
    key = digest(report, b'html\0')
    batch = JOB.fullmatch(src.name).group(1)
    require(data.get('report_url') == f'/api/ui-executions/{batch}/artifacts/{key}', 'no matching receipt')
    return report.relative_to(src), key


def durable_copy(src, dst):
    shutil.copy2(src, dst)
    with open(dst, 'rb') as fd:
        os.fsync(fd.fileno())
    return dst


def transfer(src, dst, verify, cutoff, expected=None):
    require(eligible(src, 0, cutoff) and dst.name == src.name and dst.parent.is_dir()
            and dst.parent.resolve() == dst.parent, 'unsafe path')
    original = inventory(src, cutoff)
    report, key = receipt(src)
    require(expected is None or key == expected, 'receipt changed')
    verify()
    if not os.path.lexists(dst):
        stage = Path(tempfile.mkdtemp(prefix='.copy-', dir=dst.parent))
        try:
            shutil.copytree(src, stage, symlinks=True, dirs_exist_ok=True, copy_function=durable_copy)
            require(inventory(stage) == original, 'copy mismatch')
            verify()
            require(not os.path.lexists(dst), 'destination occupied')
            stage.rename(dst)
        finally:
            if stage.is_dir() and not stage.is_symlink():
                verify()
                shutil.rmtree(stage)
    # A prior interrupted copy may already exist. Never replace different content.
    verify()
    require(inventory(dst) == original and inventory(src, cutoff) == original, 'content changed')
    hold = src.with_name('.verified-' + src.name + '-' + uuid.uuid4().hex)
    src.rename(hold)
    linked = False
    try:
        src.symlink_to(dst, target_is_directory=True)
        linked = True
        verify()
        require(src.resolve() == dst and digest(src / report, b'html\0') == key
                and inventory(hold) == original, 'readback mismatch')
    except BaseException:
        if linked and src.is_symlink() and src.readlink() == dst:
            src.unlink()
        if not os.path.lexists(src):
            hold.rename(src)
        raise
    shutil.rmtree(hold)
    return sum(1 for item in original.values() if item), sum(item[0] for item in original.values() if item)


def mounted(volume, identity):
    require(volume.parent == Path('/Volumes') and volume.resolve() == volume and volume.is_mount(),
            'volume unavailable')
    info = plistlib.loads(subprocess.check_output(['/usr/sbin/diskutil', 'info', '-plist', str(volume)],
                                                 timeout=15))
    require(info.get('VolumeUUID') == identity and info.get('MountPoint') == str(volume),
            'volume mismatch')
    require(shutil.disk_usage(volume).free >= 10*1024**3, 'archive disk low')
    return volume.stat().st_dev


def archive(home, volume, identity, since, approved=None):
    device = mounted(volume, identity)
    def verify():
        require(volume.is_mount() and volume.stat().st_dev == device
                and shutil.disk_usage(volume).free >= 10*1024**3, 'archive unavailable')
    cutoff = time.time() - (300 if approved is not None else 3600)
    moved = 0
    for app in APPS:
        root = home / 'Applications' / app / 'service-workspace'
        dest = volume / (app + '-历史执行')
        require(root.resolve() == root and dest.resolve() == dest and dest.stat().st_dev == device
                and root.stat().st_dev != device, 'unexpected workspace')
        active = busy_batches(root, cutoff)
        for src in sorted(root.iterdir()):
            if approved is not None and (app, src.name) not in approved:
                continue
            if not eligible(src, since, cutoff) or JOB.fullmatch(src.name).group(1) in active:
                continue
            verify()
            try:
                count, size = transfer(src, dest / src.name, verify, cutoff,
                                       approved[(app, src.name)] if approved is not None else None)
            except (OSError, ValueError, TypeError, shutil.Error, RuntimeError) as exc:
                print('kept', app, src.name, type(exc).__name__, flush=True)
                continue
            print('verified', app, src.name, count, size, flush=True)
            moved += 1
    print('archived', moved, 'free GiB', round(shutil.disk_usage(home).free / 2**30, 2), flush=True)


def definition(state, volume, identity, since):
    return dict(Label=LABEL, RunAtLoad=True, StartInterval=3600, ProcessType='Background',
                Umask=0o077, WorkingDirectory=str(state),
                ProgramArguments=['/usr/bin/python3', str(state / 'archive.py'),
                                  '--volume', str(volume), '--uuid', identity, '--since', str(since)])


def install(home, state, volume, identity, since):
    require(sys.platform == 'darwin' and os.getuid() != 0, 'use the Mac runner login')
    mounted(volume, identity)
    domain = 'gui/' + str(os.getuid())
    path = home / 'Library/LaunchAgents' / (LABEL + '.plist')
    path.parent.mkdir(parents=True, exist_ok=True)
    plan = definition(state, volume, identity, since)
    for target, data in [(state / 'archive.py', Path(__file__).read_bytes()),
                         (path, plistlib.dumps(plan))]:
        require(not target.is_symlink(), 'linked installation')
        if not target.exists():
            with target.open('xb') as output:
                output.write(data)
        require(target.read_bytes() == data, 'existing installation differs')
    if subprocess.run(['launchctl', 'print', domain + '/' + LABEL], stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL).returncode:
        subprocess.run(['launchctl', 'bootstrap', domain, str(path)], check=True)
    print('Registered', LABEL)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--volume', required=True, type=Path)
    parser.add_argument('--uuid', required=True)
    parser.add_argument('--since', required=True, type=int)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--install', action='store_true')
    mode.add_argument('--approved', type=Path, help='One-off list of app, job and QA digest')
    args = parser.parse_args()
    os.umask(0o077)
    os.nice(10)
    require(args.since > 0 or args.approved is not None, 'missing start date')
    home = Path.home()
    state = home / 'Library' / 'Application Support' / LABEL
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(state.resolve() == state, 'invalid state path')
    if args.install:
        return install(home, state, args.volume, args.uuid, args.since)
    approved = None
    if args.approved:
        approved = {}
        for line in args.approved.read_text().splitlines():
            app, job, key = line.split()
            require(app in APPS and JOB.fullmatch(job) and re.fullmatch('[0-9a-f]{64}', key)
                    and (app, job) not in approved, 'invalid receipt')
            approved[app, job] = key
    with (state / 'archive.lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if args.approved is not None:
                raise
            return
        if approved is None:
            log = state / 'archive.log'
            if log.exists() and log.stat().st_size > 1024*1024:
                log.replace(log.with_suffix('.previous'))
            fd = os.open(log, os.O_CREAT | os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW, 0o600)
            os.dup2(fd, 1)
            os.dup2(fd, 2)
            os.close(fd)
        print('scan', time.strftime('%Y-%m-%d %H:%M:%S'), flush=True)
        archive(home, args.volume, args.uuid, args.since, approved)


if __name__ == '__main__':
    main()
