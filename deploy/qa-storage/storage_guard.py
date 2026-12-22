"""QA host maintenance. Default to a read-only inventory. No database mutations."""
import argparse
import fcntl
import gzip
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
import tarfile
import time
import zlib

DAY = 86400
KEEP = 30
MIB = 1024 ** 2
GIB = 1024 * MIB
MAX_FILES = 120
MAX_BYTES = 512 * MIB
STATE = Path('/var/lib/midscene-storage')
HERE = Path(__file__).resolve().parent
AUTH = Path('/opt/midscene-auth')
LEARNING = Path('/opt/midscene-learning')
UI = AUTH / 'ui-executions.sqlite3'
LOCK = Path('/run/lock/qa-ui-execution-maintenance.lock')
# The bastion lands uploads in /, not necessarily the shell user's home.
BASES = (Path('/'), Path('/root'), Path('/tmp'), Path('/var/tmp'), Path('/data'))
PACKAGE = re.compile(
    r'(?:(?:codex-)?qa-(?:ui|api|workbench|kit|platform|workflow|layout|storage)-[a-z0-9][a-z0-9_.-]{1,125}'
    r'|midscene-task-platform-[a-z0-9][a-z0-9_.-]{1,100}'
    r'|(?:week[0-9]+-api|api-theme|thinking-chinese)-(?:[a-f0-9]{5,12}|confirmed)-static'
    r'|(?:kit-)?workbench-(?:unified-(?:final|release)|release)-[0-9]{4,8}'
    r'|week[0-9]+-workbench-(?:style-)?[a-f0-9]{6,12}(?:-v[0-9]+)?)\.(?:tar\.gz|tgz)\Z')
PROTECTED = re.compile(
    r'(?:backup|back[-_]?up|restore|rollback|recover|snapshot|audit|evidence|report|artifact|'
    r'archive|baseline|verification|receipt|fixture|secret|private|credential|database|dump|'
    r'media|record|video|asset|probe|sql|(?:^|[-_.])(?:db|bak|log|old|wal|shm)(?:[-_.]|$))', re.I)
STAGE = re.compile(r'\.000-qa-[a-z0-9-]{2,70}\.[a-z0-9_]{6,12}\Z')
CODE_SUFFIXES = {'.py', '.sh', '.js', '.mjs', '.html', '.css', '.ts'}
SOURCE_SUFFIXES = CODE_SUFFIXES | {'.json', '.md'}
SENSITIVE_MEMBER = re.compile(
    r'(?:^|[-_./])(?:backups?|data|evidence|artifacts?|reports?|fixtures-data|screenshots?|'
    r'recordings?|secrets?|audit|recovery|receipts?|uploads?|dump|credentials?)(?:$|[-_./])', re.I)


def permitted(name):
    return bool(PACKAGE.fullmatch(name) and not PROTECTED.search(name))


def old_file(st, now, owner):
    return (stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == owner
            and not (st.st_mode & 0o022) and max(st.st_mtime, st.st_ctime) < now - KEEP * DAY)


def stamp(st):
    return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def release_contents(path, expected):
    """Verify source-only releases in a bounded stream. Never extract anything."""
    manifest = installer = payload = False
    total = 0
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as raw:
            if stamp(os.fstat(fd)) != stamp(expected):
                return False
            with gzip.GzipFile(fileobj=raw) as data:
                with tarfile.open(fileobj=data, mode='r|') as archive:
                    for i, member in enumerate(archive):
                        total += member.size
                        if i >= 8192 or member.size < 0 or total > 128 * MIB:
                            return False
                        name = Path(member.name)
                        if (name.is_absolute() or '..' in name.parts or '\\' in member.name
                                or any(ord(c) < 32 for c in member.name)):
                            return False
                        if member.isdir():
                            continue
                        if not member.isreg() or member.issparse():
                            return False
                        if name.name.startswith('._') and member.size < 65536:
                            continue
                        if name.suffix not in SOURCE_SUFFIXES or SENSITIVE_MEMBER.search(str(name)):
                            return False
                        manifest |= name.name == 'manifest.json'
                        installer |= name.name in ('install.py', 'release.py', 'install.sh')
                        payload |= len(name.parts) > 1 and name.suffix in CODE_SUFFIXES
                # Read through the gzip checksum. Reject trailing large or nonempty streams.
                padding = data.read(65537)
                if len(padding) > 65536 or any(padding):
                    return False
            return manifest and installer and payload and stamp(os.fstat(fd)) == stamp(expected)
    except (OSError, EOFError, ValueError, tarfile.TarError, zlib.error):
        return False


def trusted_dir(path, owner):
    info = path.lstat()
    return (stat.S_ISDIR(info.st_mode) and info.st_uid == owner and
            (not (info.st_mode & 0o022) or bool(info.st_mode & stat.S_ISVTX)))


def inventory(bases, now, owner=0):
    totals = dict(archives=0, archive_bytes=0, eligible=0, eligible_bytes=0, deferred=0)
    candidates = []

    def visit(path, one_level=False):
        if not trusted_dir(path, owner):
            return
        with os.scandir(path) as entries:
            for entry in entries:
                try:
                    if not one_level and path == Path('/') and STAGE.fullmatch(entry.name):
                        if entry.is_dir(follow_symlinks=False):
                            visit(Path(entry.path), True)
                        continue
                    if not entry.name.endswith(('.tgz', '.tar.gz', '.zip', '.tar')):
                        continue
                    s = entry.stat(follow_symlinks=False)
                except FileNotFoundError:
                    continue
                if not stat.S_ISREG(s.st_mode):
                    continue
                totals['archives'] += 1
                totals['archive_bytes'] += s.st_size
                if not permitted(entry.name) or not old_file(s, now, owner):
                    continue
                totals['eligible'] += 1
                totals['eligible_bytes'] += s.st_size
                if s.st_size <= MAX_BYTES and len(candidates) < 4096:
                    candidates.append((Path(entry.path), s))
                else:
                    totals['deferred'] += 1

    for base in bases:
        try:
            visit(base)
        except FileNotFoundError:
            continue
    candidates.sort(key=lambda pair: (pair[1].st_mtime_ns, str(pair[0])))
    return totals, candidates


def in_use(candidates, proc=Path('/proc')):
    keys = {(s.st_dev, s.st_ino) for _, s in candidates}
    used = set()
    if not keys:
        return used
    # A hidden process table cannot prove that a package is idle.
    with os.scandir(proc) as entries:
        for pid in entries:
            if not pid.name.isdecimal():
                continue
            try:
                with os.scandir(Path(pid.path) / 'fd') as handles:
                    for handle in handles:
                        try:
                            s = handle.stat()
                        except (FileNotFoundError, ProcessLookupError):
                            continue
                        key = (s.st_dev, s.st_ino)
                        if key in keys:
                            used.add(key)
            except (FileNotFoundError, ProcessLookupError):
                continue
    return used


def expire(candidates, now, *, apply=False, owner=0, busy=in_use, idle=lambda: False, after=None):
    result = dict(in_use=0, changed=0, selected=0, selected_bytes=0, removed=0,
                  removed_bytes=0, allocated_bytes=0, unverified=0, limit_reached=False)
    if not apply:
        result['preview_paths'] = []
    scanned = scanned_bytes = 0
    # An ambiguous old bundle should never keep newer files out of every future scan.
    if after:
        start = next((i for i, (p, s) in enumerate(candidates)
                      if (s.st_mtime_ns, str(p)) > tuple(after)), 0)
        candidates = candidates[start:] + candidates[:start]
    last = None
    used = busy(candidates)
    for path, before in candidates:
        if (before.st_dev, before.st_ino) in used:
            result['in_use'] += 1
            continue
        if scanned >= MAX_FILES or scanned_bytes + before.st_size > MAX_BYTES:
            result['limit_reached'] = True
            result['resume_after'] = last
            break
        if not permitted(path.name) or not trusted_dir(path.parent, owner):
            result['changed'] += 1
            continue
        scanned += 1
        scanned_bytes += before.st_size
        last = [before.st_mtime_ns, str(path)]
        if not release_contents(path, before):
            result['unverified'] += 1
            continue
        if apply and not idle():
            result['interrupted'] = 'execution_active_or_unknown'
            break
        if apply and busy([(path, before)]):
            result['in_use'] += 1
            continue
        # Pin the directory, never follow a link, and compare the exact inspected inode.
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            if stamp(current) != stamp(before) or not old_file(current, now, owner):
                result['changed'] += 1
                continue
            result['selected'] += 1
            result['selected_bytes'] += before.st_size
            if apply:
                os.unlink(path.name, dir_fd=parent)
                result['removed'] += 1
                result['removed_bytes'] += before.st_size
                result['allocated_bytes'] += before.st_blocks * 512
                print(json.dumps({'removed':str(path), 'bytes':before.st_size}), flush=True)
            else:
                result['preview_paths'].append(str(path))
        except FileNotFoundError:
            result['changed'] += 1
        finally:
            os.close(parent)
    return result


def execution_busy(path):
    # Run in a separate process as the platform account. Never open the live
    # SQLite file from the process that inspects files or scans /proc.
    if not stat.S_ISREG(path.lstat().st_mode):
        return True
    connection = sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=0.15)
    try:
        connection.execute('PRAGMA query_only=ON')
        deadline = time.monotonic() + 1
        connection.set_progress_handler(lambda: time.monotonic() > deadline, 500)
        return bool(connection.execute('''SELECT EXISTS(SELECT 1 FROM device_leases)
            OR EXISTS(SELECT 1 FROM batches WHERE execution_settled=0)
            OR EXISTS(SELECT 1 FROM ui_monkey_runs WHERE status IN ('queued','running','stopping'))''').fetchone()[0])
    finally:
        connection.close()


def idle():
    try:
        active = subprocess.run(['systemctl','is-active','--quiet','midscene-task.service'],timeout=4)
        if active.returncode:
            return False
        check = subprocess.run(['/usr/sbin/runuser', '-u', 'midscene', '--', '/usr/bin/python3',
                                '-IB', str(Path(__file__).resolve()), 'probe'], timeout=5)
        return check.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def size(path):
    try:
        s = path.lstat()
        return s.st_size if stat.S_ISREG(s.st_mode) else 0
    except FileNotFoundError:
        return 0


def memory():
    info = {}
    for row in Path('/proc/meminfo').read_text().splitlines():
        name, _, rest = row.partition(':')
        if name in {'MemTotal','MemAvailable','SwapFree','SwapTotal'}:
            info[name] = int(rest.split()[0]) * 1024
    cg = Path('/sys/fs/cgroup/system.slice/midscene-task.service')
    if (cg/'memory.current').is_file():
        info['service'] = int((cg/'memory.current').read_text())
        cap = (cg/'memory.max').read_text().strip()
        if cap.isdigit():
            info['service_max'] = int(cap)
        info['oom_kill'] = int(dict(row.split() for row in (cg/'memory.events').read_text().splitlines())['oom_kill'])
    return info


def low_memory(mem):
    return (mem['MemAvailable'] < max(GIB, mem['MemTotal'] // 5) or
            ('service_max' in mem and mem['service'] >= mem['service_max'] * .85))


def measure():
    fs = os.statvfs('/')
    allocated = (fs.f_blocks - fs.f_bfree) * fs.f_frsize
    available = fs.f_bavail * fs.f_frsize
    paths = {'executions':UI, 'operations':AUTH/'operations.sqlite3',
             'notify_log':LEARNING/'sonic-notify.log'}
    docker = Path('/var/lib/docker/containers')
    return dict(at=int(time.time()), disk_available=available,
                disk_used_pct=round(100 * allocated / (allocated + available), 1),
                memory=memory(), files={key:size(path) for key,path in paths.items()},
                recovery_archives=sum(size(path) for path in Path('/var/backups').glob(
                    'qa-ui-executions-before-recovery-*/ui-executions.sqlite3.zst')),
                schedule_backups=sum(size(path) for path in Path('/var/tmp').glob(
                    'schedule-*/backup/ui-execution.sqlite3')),
                container_logs=sum(size(path) for path in docker.glob('*/*-json.log')))


def warnings(current, prior):
    messages = []
    if current['disk_used_pct'] >= 80 or current['disk_available'] < 20 * GIB:
        messages.append('disk_pressure')
    if low_memory(current['memory']):
        messages.append('memory_pressure')
    if current['memory'].get('oom_kill',0) > prior.get('memory',{}).get('oom_kill',0):
        messages.append('service_oom')
    if current['container_logs'] > 5 * GIB:
        messages.append('container_log_rotation_needed')
    if prior and current['at'] > prior['at'] + 3600:
        seconds = current['at'] - prior['at']
        for key, value in current['files'].items():
            delta = value - prior['files'].get(key,value)
            if delta * DAY > GIB * seconds:
                messages.append(key + '_growth_over_1GiB_per_day')
    return messages


def save_status(status):
    temporary = STATE / 'next.json'
    with temporary.open('w', encoding='utf-8') as f:
        json.dump(status, f, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temporary, STATE/'last.json')


def rotate():
    path = LEARNING/'sonic-notify.log'
    if not path.exists():
        return 'absent'
    import pwd
    st = path.lstat()
    if st.st_uid != pwd.getpwnam('midscene').pw_uid or st.st_nlink != 1 or not stat.S_ISREG(st.st_mode):
        return 'protected'
    subprocess.run(['/usr/sbin/logrotate','--state',str(STATE/'logrotate.state'),
                    str(HERE/'notify.logrotate')], check=True, timeout=150)
    return 'checked'


def run(apply):
    current = measure()
    previous = {}
    if (STATE/'last.json').is_file():
        previous = json.loads((STATE/'last.json').read_text())
    prior = previous.get('measured', {})
    after = previous.get('resume_after')
    status = dict(mode='apply' if apply else 'preview', days=KEEP, measured=current,
                  warnings=warnings(current,prior))
    ok = idle()
    if not ok:
        status['skip'] = 'execution_active_or_unknown'
    if low_memory(current['memory']):
        status['skip'] = 'low_available_memory'
    if apply and current['disk_available'] < 512 * MIB:
        status['skip'] = 'critical_disk_pressure'
    if not apply or 'skip' not in status:
        totals, files = inventory(BASES, current['at'])
        status['packages'] = totals
        status['cleanup'] = expire(files, current['at'], apply=apply, idle=idle, after=after)
        after = status['cleanup'].get('resume_after')
        if apply:
            status['notify_rotation'] = ('busy' if status['cleanup'].get('interrupted') or not idle()
                                         else rotate())
    if after:
        status['resume_after'] = after
    if apply:
        status['disk_available_after'] = os.statvfs('/').f_bavail * os.statvfs('/').f_frsize
        save_status(status)
    return status


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('mode',nargs='?',choices=['preview','apply','probe'],default='preview')
    args = parser.parse_args()
    if args.mode == 'probe':
        return int(execution_busy(UI))
    if os.getuid() != 0:
        parser.error('Host inventory must run as root')
    os.umask(0o077)
    if args.mode == 'apply':
        fd = os.open(LOCK, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, 'a') as lock:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != 0:
                raise PermissionError('Unexpected maintenance lock')
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print('{"skip":"maintenance_lock"}')
                return 0
            status = run(True)
    else:
        status = run(False)
    print(json.dumps(status, sort_keys=True))
    return 0


if __name__ == '__main__':
    sys.exit(main())
