import importlib.util
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tarfile
import time
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]
BASE = ROOT / 'deploy' / 'qa-storage'
spec = importlib.util.spec_from_file_location('qa_storage_guard', BASE / 'storage_guard.py')
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)
OWNER = os.getuid()


def package(base, name='qa-workbench-skill-1212.tgz', extra=()):
    path = base / name
    if not name.endswith(('.tar.gz', '.tgz')):
        path.write_bytes(b'archive')
    else:
        with tarfile.open(path, 'w:gz') as tf:
            for filename in ['manifest.json','release.py','files/main.js',*extra]:
                info = tarfile.TarInfo(filename)
                info.size = 2
                tf.addfile(info, io.BytesIO(b'{}'))
    path.chmod(0o600)
    return path


def inventory(tmp_path):
    now = time.time() + 31 * guard.DAY
    totals, files = guard.inventory((tmp_path,), now, OWNER)
    return now, totals, files


def apply(files, now, **kwargs):
    params = dict(owner=OWNER, idle=lambda: True, busy=lambda candidates: set(), apply=True)
    return guard.expire(files, now, **{**params, **kwargs})


def test_only_old_known_regular_release_files(tmp_path):
    good = package(tmp_path)
    others = [package(tmp_path, name) for name in [
        'backup.tar.gz', 'qa-ui-case-report.tgz', 'qa-workbench-rollback.tgz',
        'qa-ui-recovery-db.tar.gz', 'qa-api-evidence-1201.tgz', 'qa-api-snapshot.tar.gz',
        'qa-api-baseline.tgz', 'qa-ui-log-1201.tgz', 'qa-ui-1234.zip', 'ui-executions.sqlite3',
        'qa-ui-foo.tgz\n', 'qa-api-artifacts.tgz', 'my-team.zip', 'qa-test-2025.docx']]
    linked = package(tmp_path, 'qa-ui-design-1111.tgz')
    os.link(linked, tmp_path / 'second')
    (tmp_path / 'qa-api-ui-1201.tgz').symlink_to(good)
    unsafe = package(tmp_path, 'qa-ui-unsafe.tgz')
    unsafe.chmod(0o666)
    nested = tmp_path / 'other'
    nested.mkdir()
    others.append(package(nested))
    now, totals, files = inventory(tmp_path)
    assert totals['eligible'] == 1
    assert files[0][0] == good
    assert apply(files, now)['removed'] == 1
    assert not good.exists() and all(p.exists() for p in others) and unsafe.exists() and linked.exists()
    assert inventory(tmp_path)[1]['eligible'] == 0


def test_preserve_recent_change_and_exact_cutoff(tmp_path):
    good = package(tmp_path)
    os.utime(good,(1,1))
    cutoff = good.stat().st_ctime + guard.KEEP * guard.DAY
    assert not guard.inventory((tmp_path,),cutoff,OWNER)[1]
    assert not guard.inventory((tmp_path,),time.time(),OWNER)[1]
    assert guard.inventory((tmp_path,),cutoff+1,OWNER)[1]


def test_preview_never_deletes_and_busy_file_is_kept(tmp_path):
    p = package(tmp_path)
    now, _, files = inventory(tmp_path)
    assert guard.expire(files,now,owner=OWNER,busy=lambda _:set())['selected'] == 1
    with p.open('rb') as f:
        fake = tmp_path/'proc'/'1'/'fd'
        fake.mkdir(parents=True)
        (fake/str(f.fileno())).symlink_to(p)
        result = apply(files,now,busy=lambda rows:guard.in_use(rows,tmp_path/'proc'))
    assert result['in_use'] == 1 and result['removed'] == 0 and p.exists()


def test_inode_or_permission_change_and_untrusted_parent_are_protected(tmp_path):
    p = package(tmp_path)
    now, _, files = inventory(tmp_path)
    other = package(tmp_path, 'must-keep')
    p.unlink()
    p.symlink_to(other)
    assert apply(files,now)['unverified'] == 1
    assert other.read_bytes() == b'archive'
    tmp_path.chmod(0o777)
    assert not inventory(tmp_path)[2]


def test_limits_and_second_idle_check(tmp_path,monkeypatch):
    for i in range(13):
        package(tmp_path, 'qa-api-item-%d.tgz' % i)
    now, _, files = inventory(tmp_path)
    monkeypatch.setattr(guard,'MAX_BYTES',files[0][1].st_size)
    assert apply(files,now,apply=False)['selected'] == 1
    monkeypatch.setattr(guard,'MAX_BYTES',guard.MIB)
    monkeypatch.setattr(guard,'MAX_FILES',12)
    assert apply(files,now,apply=False)['selected'] == 12
    result=apply(files,now,idle=Mock(side_effect=[True, False]))
    assert result['removed'] == 1 and result['interrupted'] and len(list(tmp_path.iterdir())) == 12


def test_nested_regression_evidence_and_unknown_contents_survive(tmp_path):
    good = package(tmp_path, 'qa-ui-patch-1111.tgz', ['old/home.js', 'new/home.js', '._new'])
    examples = ['data/kit-regression-evidence.zip', 'old/nested.zip', 'files/log.sqlite3',
                'evidence/raw.json', 'job/a.mp4', '../name.js', '/private.json', 'result.docx']
    keep = [package(tmp_path, f'qa-kit-patch-{i}.tgz',[inner]) for i,inner in enumerate(examples)]
    bad = package(tmp_path,'qa-ui-corrupt.tgz')
    bad.write_bytes(bad.read_bytes()[:-8])
    no_manifest = package(tmp_path,'qa-ui-single.tgz')
    with tarfile.open(no_manifest,'w:gz') as tf:
        tf.addfile(tarfile.TarInfo('files/test.js'))
    now, _, files = inventory(tmp_path)
    preview = apply(files, now, apply=False)
    assert preview['preview_paths'] == [str(good)]
    assert preview['unverified'] == len(keep) + 2
    assert apply(files, now)['removed'] == 1 and not good.exists()
    assert all(p.exists() for p in keep+[bad,no_manifest])


def test_package_opened_during_inspection_is_kept(tmp_path):
    item=package(tmp_path)
    now, _, files=inventory(tmp_path)
    info=item.stat()
    result=apply(files,now,busy=Mock(side_effect=[set(),{(info.st_dev,info.st_ino)}]))
    assert result['in_use'] == 1 and item.exists()


def test_ui_idle_check_does_not_mutate_sqlite(tmp_path):
    p = tmp_path/'ui.sqlite3'
    db=sqlite3.connect(p)
    db.executescript('CREATE TABLE batches(execution_settled); CREATE TABLE device_leases(name);'
                     'CREATE TABLE ui_monkey_runs(status); INSERT INTO batches VALUES(1);')
    before=p.read_bytes()
    assert not guard.execution_busy(p) and p.read_bytes()==before
    for table, value in [('batches',0),('device_leases','phone'),('ui_monkey_runs','stopping')]:
        db.execute(f'INSERT INTO {table} VALUES(?)',(value,))
        db.commit()
        assert guard.execution_busy(p)
        db.execute(f'DELETE FROM {table}')
        db.commit()
    db.close()
    symbolic=tmp_path/'link'
    symbolic.symlink_to(p)
    assert guard.execution_busy(symbolic)


def metrics():
    return dict(at=200000,disk_available=40*guard.GIB,disk_used_pct=71,
                memory={'MemAvailable':10*guard.GIB,'MemTotal':16*guard.GIB,
                        'service':guard.GIB,'service_max':3*guard.GIB,'oom_kill':0},
                files={'executions':45*guard.GIB},container_logs=2*guard.GIB)


@pytest.mark.parametrize('case',['busy','disk','memory','service'])
def test_skip_pressure_or_live_without_scanning_or_rotation(tmp_path,monkeypatch,case):
    data = metrics()
    if case=='memory':
        data['memory']['MemAvailable']=guard.GIB
    if case=='service':
        data['memory']['service']=3*guard.GIB
    if case=='disk':
        data['disk_available']=100*guard.MIB
    monkeypatch.setattr(guard,'STATE',tmp_path)
    monkeypatch.setattr(guard,'measure',lambda:data)
    monkeypatch.setattr(guard,'idle',lambda:case!='busy')
    monkeypatch.setattr(guard,'rotate',lambda:pytest.fail('rotation'))
    monkeypatch.setattr(guard,'inventory',lambda *_:pytest.fail('scan'))
    result = guard.run(True)
    assert result['skip']
    assert json.loads((tmp_path/'last.json').read_text())['skip']==result['skip']


def test_pressure_trend_and_no_unbounded_history(tmp_path,monkeypatch):
    data = metrics()
    monkeypatch.setattr(guard,'STATE',tmp_path)
    monkeypatch.setattr(guard,'measure',lambda:data)
    monkeypatch.setattr(guard,'idle',lambda:False)
    assert not guard.run(True)['warnings']
    data['at']+=guard.DAY
    data['files']['executions']+=guard.GIB*2
    data['container_logs']=8*guard.GIB
    data['memory']['oom_kill']=1
    assert set(guard.run(True)['warnings'])=={'service_oom','executions_growth_over_1GiB_per_day',
                                             'container_log_rotation_needed'}
    assert [f.name for f in tmp_path.iterdir()]==['last.json']


def test_old_release_cleanup_dry_run_does_not_touch_hidden_files_or_extract(tmp_path):
    metadata=package(tmp_path,'.DS_Store')
    work=tmp_path/'midscene-task-platform'
    work.mkdir()
    apple=package(work,'._pkg')
    for i in range(5):
        package(tmp_path, 'midscene-task-platform-%d.tar.gz' % i)
    out=subprocess.run(['bash',str(ROOT/'deploy/cleanup-server-packages.sh'),str(tmp_path)],cwd=tmp_path,
                       env={**os.environ,'DRY_RUN':'1','KEEP':'3'},capture_output=True,check=True,text=True)
    assert metadata.exists() and apple.exists() and len(list(tmp_path.glob('*.tar.gz')))==5
    assert out.stdout.count('删除旧部署包')==2


def test_host_limits_and_installer_are_scoped():
    timer=(BASE/'midscene-storage.timer').read_text()
    unit=(BASE/'midscene-storage.service').read_text()
    assert '04:20:00 Asia/Shanghai' in timer and 'Persistent=true' in timer
    assert 'CPUQuota=25%' in unit and 'MemoryMax=160M' in unit
    assert 'ReadOnlyPaths=/opt/midscene-auth -/var/backups -/var/lib/docker' in unit
    installer=(BASE/'install.sh').read_text()
    assert all(s not in installer for s in ('docker restart','systemctl restart','systemctl stop'))
    assert 'mode=check' in installer and 'enable --now "$name.timer"' in installer
    assert 'copytruncate' not in (BASE/'notify.logrotate').read_text()


def test_legacy_release_hook_preserves_shared_files_and_directories(tmp_path):
    base = tmp_path/'upload folder'
    base.mkdir()
    unrelated = [package(base, name) for name in (
        'midscene-task-platform-custom-backup.tar.gz', 'midscene-task-platform-1\nother.tar.gz',
        '._file', '.DS_Store')]
    extracted = base/'midscene-task-platform'
    extracted.mkdir()
    unrelated.append(package(extracted, 'midscene-task-platform-1.tar.gz'))
    unrelated.append(package(tmp_path, 'never-delete'))
    for i in range(4):
        package(base, f'midscene-task-platform-20261001-00000{i}.tar.gz')
    command = ['bash',str(ROOT/'deploy/cleanup-server-packages.sh'),str(base)]
    env = dict(os.environ, DRY_RUN='0', KEEP='2')
    subprocess.run(command, cwd=tmp_path, env=env, check=True)
    subprocess.run(command, cwd=tmp_path, env=env, check=True)
    assert len(list(base.glob('*-20261001-*.tar.gz'))) == 2
    assert all(p.exists() for p in unrelated)
    assert subprocess.run(command, env={**env,'DRY_RUN':'bad'}).returncode != 0


def test_preview_apply_repeat_and_status_readback(tmp_path,monkeypatch):
    root = tmp_path/'landing'
    root.mkdir()
    state=tmp_path/'state'
    state.mkdir()
    old=package(root)
    proof=package(root,'qa-workbench-kit-1110.tgz',['data/kit-regression-evidence.zip'])
    data=metrics()
    data['at']=int(time.time()+35*guard.DAY)
    monkeypatch.setattr(guard, 'STATE', state)
    monkeypatch.setattr(guard, 'BASES', (root,))
    monkeypatch.setattr(guard, 'measure', lambda:data)
    monkeypatch.setattr(guard, 'idle', lambda:True)
    monkeypatch.setattr(guard, 'rotate', lambda:'checked')
    scan,clean=guard.inventory,guard.expire
    monkeypatch.setattr(guard,'inventory',lambda dirs,now:scan(dirs,now,OWNER))
    monkeypatch.setattr(guard,'expire',lambda files,now,**kw: clean(
        files,now,owner=OWNER,busy=lambda _:set(),**kw))
    preview=guard.run(False)
    assert preview['cleanup']['preview_paths']==[str(old)]
    assert old.exists() and not list(state.iterdir())
    result=guard.run(True)
    assert result['cleanup']['removed']==1 and not old.exists() and proof.exists()
    assert json.loads((state/'last.json').read_text()) == result
    assert guard.run(True)['cleanup']['removed']==0 and proof.exists()


def test_unverified_files_do_not_starve_next_day(tmp_path,monkeypatch):
    ambiguous=package(tmp_path,'qa-api-first.tgz',['evidence/output.json'])
    later=package(tmp_path,'qa-api-later.tgz')
    os.utime(ambiguous, (1,1))
    now, _, files=inventory(tmp_path)
    monkeypatch.setattr(guard,'MAX_FILES',1)
    first=apply(files,now)
    assert first['unverified']==1 and first['limit_reached'] and later.exists()
    second=apply(files,now,after=first['resume_after'])
    assert second['removed']==1 and ambiguous.exists() and not later.exists()
