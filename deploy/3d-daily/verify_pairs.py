"""Reject a server upgrade that drops or reassigns a scheduled phone variant."""
import json
from pathlib import Path
import runpy
import sys


def check(candidate, live, schedules):
    module = runpy.run_path(str(candidate))
    if not live.exists():
        return
    previous, origins = module['_bindings'](json.loads(live.read_text('utf-8')))
    for platform in ('android', 'ios'):
        path = schedules / (platform + '.json')
        if not path.exists():
            continue
        doc = json.loads(path.read_text('utf-8'))
        if doc['platform'] != platform or not isinstance(doc['cases'], list):
            raise SystemExit('无法核对现有定时计划 ' + platform)
        for row in doc['cases']:
            if row.get('deferred'):
                continue
            key = row['case_id']
            if key not in previous and key not in origins:
                continue  # independent script, checked by the platform's live catalog
            platforms, parent = module['platform_binding'](dict(case_id=key, app_package='com.kfb.model'))
            shared = platform == 'ios' and previous.get(key) == key
            if (parent != origins.get(key, key) or platform not in platforms
                    or (shared and module['_COUNTERPARTS'].get(key) != key)
                    or (platform == 'android' and key not in module['_COUNTERPARTS'])):
                raise SystemExit(f'升级会改变定时用例配对，已停止安装 {platform} {key}')


if __name__ == '__main__':
    check(*map(Path, sys.argv[1:]))
