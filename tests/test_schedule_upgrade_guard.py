import json
from pathlib import Path
import subprocess
import sys

import pytest


def run_guard(tmp_path, pairs, old, active):
    base = tmp_path / 'deploy/3d-daily'
    base.mkdir(parents=True)
    source = tmp_path / 'task_server/services'
    source.mkdir(parents=True)
    file = source / 'ui_case_platforms.py'
    file.write_bytes(Path('task_server/services/ui_case_platforms.py').read_bytes())
    (base / 'ios-counterparts.json').write_text(json.dumps(pairs))
    existing = tmp_path / 'live.json'
    existing.write_text(json.dumps(old))
    (tmp_path / 'ios.json').write_text(json.dumps(dict(platform='ios', cases=active)))
    return subprocess.run([sys.executable, '-IB', 'deploy/3d-daily/verify_pairs.py',
                           file, existing, tmp_path], capture_output=True, text=True)


@pytest.mark.parametrize('candidate', [{}, {'parent': 'other'}, {'other': 'selected'}])
def test_no_removing_or_reassigning_active_ios_pair(tmp_path, candidate):
    result = run_guard(tmp_path, candidate, {'parent': 'selected'}, [dict(case_id='selected')])
    assert result.returncode != 0 and 'selected' in result.stderr


def test_preserve_shared_and_accept_new_dedicated_pair(tmp_path):
    result = run_guard(tmp_path, {'parent': ['parent','new']}, {'parent':'parent','unused':'old'},
                       [dict(case_id='parent'), dict(case_id='new'), dict(case_id='old',deferred=True)])
    assert result.returncode == 0, result.stderr


def test_installer_checks_before_overwriting_files():
    source = Path('deploy/install-server.sh').read_text()
    assert source.index('verify_pairs.py') < source.index('install -d')
