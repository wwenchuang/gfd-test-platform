import hashlib
import json
import time
from pathlib import Path

import pytest

from deploy import mac_runner_archive as arch


@pytest.fixture
def pair(tmp_path):
    src = tmp_path / ('uib_' + 'a' * 32 + '_1_1')
    src.mkdir()
    dst = tmp_path / 'disk'
    dst.mkdir()
    report = src / 'attempt' / 'test.html'
    report.parent.mkdir()
    report.write_bytes(b'test')
    key = hashlib.sha256(b'html\0test').hexdigest()
    item = dict(job_id=src.name, status='passed', report_path=str(report),
                report_url='/api/ui-executions/' + src.name[:-4] + '/artifacts/' + key)
    (src / 'final_result.json').write_text(json.dumps(item))
    (src / 'attempts.json').write_text('[]')
    return src, dst / src.name


def move(pair, verify=lambda: None):
    return arch.transfer(*pair, verify, time.time()+5)


def test_readback_and_skip_existing_link(pair):
    src, dst = pair
    files = arch.inventory(src)
    move(pair)
    assert src.is_symlink() and src.resolve() == dst
    assert arch.inventory(dst) == files
    assert (src / 'attempt/test.html').read_bytes() == b'test'
    assert not arch.eligible(src, 0, time.time()+5)


@pytest.mark.parametrize('mode', ['url', 'identity', 'interrupted', 'missing', 'changed', 'escape',
                                  'collision', 'unplug', 'corrupt', 'late_write', 'link_fail'])
def test_protect_original(pair, mode, monkeypatch):
    src, dst = pair
    p = src / 'final_result.json'
    row = json.loads(p.read_text())
    if mode == 'url':
        row['report_url'] = row['report_url'].replace('a'*32, 'b'*32)
    if mode == 'identity':
        row['job_id'] = 'different'
    if mode == 'interrupted':
        row['status'] = 'interrupted'
    if mode == 'missing':
        row.pop('report_url')
    if mode == 'changed':
        (src/'attempt/test.html').write_bytes(b'changed')
    if mode == 'escape':
        (src/'linked').symlink_to(tmp := src.parent/'other')
        tmp.write_bytes(b'unsafe')
    if mode == 'collision':
        dst.mkdir()
        (dst/'other').write_bytes(b'old')
    if mode == 'link_fail':
        def fail(*args, **kwargs):
            raise OSError('no link')
        monkeypatch.setattr(Path, 'symlink_to', fail)
    p.write_text(json.dumps(row))

    def verify():
        if dst.exists():
            if mode == 'unplug':
                raise OSError('disk offline')
            if mode == 'corrupt':
                (dst/'attempt/test.html').write_bytes(b'bad')
            if mode == 'late_write':
                (src/'new').write_bytes(b'late')
    with pytest.raises((OSError, ValueError)):
        move(pair, verify)
    assert src.is_dir() and not src.is_symlink() and p.is_file()
    if mode == 'collision':
        assert (dst/'other').read_bytes() == b'old'


def test_skip_hot_or_unapproved_history(pair):
    src, _ = pair
    assert not arch.eligible(src, 0, time.time()-3600)
    assert not arch.eligible(src, time.time()+1, time.time()+2)
    assert arch.eligible(src, 0, time.time()+5)
    (src/'final_result.json').unlink()
    assert not arch.eligible(src, 0, time.time()+5)


def test_daily_agent_has_no_historical_approval(tmp_path):
    plan = arch.definition(tmp_path, Path('/Volumes/External'), 'drive', 12345)
    assert plan['StartInterval'] == 3600
    assert plan['ProgramArguments'][-2:] == ['--since', '12345']
    assert '--approved' not in plan['ProgramArguments']
    assert '--install' not in plan['ProgramArguments']
    assert plan['RunAtLoad'] and plan['ProcessType'] == 'Background'


def test_wrong_disk_blocks_before_copy(monkeypatch, tmp_path):
    monkeypatch.setattr(Path, 'is_mount', lambda self: True)
    monkeypatch.setattr(arch.subprocess, 'check_output', lambda *a, **k:
                        arch.plistlib.dumps({'VolumeUUID': 'other', 'MountPoint': '/Volumes/Archive'}))
    with pytest.raises(ValueError, match='volume mismatch'):
        arch.mounted(Path('/Volumes/Archive'), 'expected')


def test_no_fallback_to_internal_disk(pair, monkeypatch):
    src, dst = pair
    home = src.parent
    monkeypatch.setattr(arch, 'APPS', ('Example',))
    root = home/'Applications/Example/service-workspace'
    root.mkdir(parents=True)
    (dst.parent/'Example-历史执行').mkdir()
    src.rename(root/src.name)
    monkeypatch.setattr(arch, 'mounted', lambda *a: dst.parent.stat().st_dev)
    with pytest.raises(ValueError, match='unexpected workspace'):
        arch.archive(home, dst.parent, 'test', 1)
    assert not (root/src.name).is_symlink()


def test_new_attempt_holds_entire_batch(pair):
    src, _ = pair
    cutoff = time.time()+5
    assert not arch.busy_batches(src.parent, cutoff)
    peer = src.with_name(src.name[:-4]+'_2_1')
    peer.mkdir()
    assert arch.busy_batches(src.parent, cutoff) == {src.name[:-4]}
    (peer/'final_result.json').write_bytes(b'{}')
    assert arch.busy_batches(src.parent, time.time()-30) == {src.name[:-4]}


def test_offline_destination_retains_verified_hold(pair):
    src, dst = pair
    calls = []
    def verify():
        calls.append(1)
        if src.is_symlink():
            raise OSError('unmounted before local removal')
    with pytest.raises(OSError):
        move(pair, verify)
    assert len(calls) >= 3
    assert src.is_dir() and not src.is_symlink()
    assert arch.inventory(src) == arch.inventory(dst)
    move(pair)
    assert src.resolve() == dst
