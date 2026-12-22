"""Attach only the two approved archived PDFs to their original, completed QA stories."""
import hashlib
import http.client
import json
import os
import re
import secrets
import sqlite3
import time

from task_server.core.http_client import read_response_bytes
from . import feishu_project_client as project, requirement_command_jobs as jobs, requirement_design as designs
from .requirement_qa_report import QA_NAMES, planning_version
from .requirement_version_case_design import _valid_finish_time


PROJECT = '67a45d4c1b9ba3fa23a3ca0a'
VERSION = '7179546040'
FIELD = 'field_9799e2'
LABEL = '测试报告report'
NODE = 'state_51'
REPORTS = {
    '7205270225': ('圣诞活动方案', '圣诞活动方案-测试报告.pdf',
                   '1860a60e900b513c8605e41a0056fbc57463530929a0255a3533af5e77e8fae5'),
    '7170255146': ('机器装扮模块', '机器装扮模块-测试报告.pdf',
                   '1f1c392523598503e6f648f49a72d4a9ad87e118706fbf9907dd12601883e732'),
}
_ERRORS = (KeyError, TypeError, ValueError, AttributeError, RuntimeError, OSError,
           http.client.HTTPException, sqlite3.Error, designs.Missing)


class _Blocked(Exception):
    pass


def _check(ok, code):
    if not ok:
        raise _Blocked(code)


def _fingerprint(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _scope(cfg, story, version, headers, pdf):
    _check(story in REPORTS and version == VERSION and cfg.get('app_id') == 'com.kfb.model'
           and cfg.get('project_key') == PROJECT and cfg.get('work_item_type_key') == 'story'
           and FIELD not in (cfg.get('case_link_fields') or [])
           and not any(k.endswith('_field') and v == FIELD for k, v in cfg.items()), 'attachment_scope')
    title, filename, sha = REPORTS[story]
    _check(cfg.get('expected_title') in ({title, title + ' '} if story == '7170255146' else {title}), 'attachment_title')
    _check(type(pdf) is bytes and pdf.startswith(b'%PDF-') and pdf.rstrip().endswith(b'%%EOF')
           and hashlib.sha256(pdf).hexdigest() == sha, 'attachment_pdf_changed')
    actor = headers.get('X-USER-KEY')
    _check(actor and actor == os.environ.get('FEISHU_PROJECT_USER_KEY') and headers.get('X-PLUGIN-TOKEN')
           and all(isinstance(headers[k], str) and headers[k].isascii() and headers[k].isprintable()
                   and headers[k] == headers[k].strip() for k in ('X-USER-KEY', 'X-PLUGIN-TOKEN')), 'attachment_actor')
    return dict(title=title, filename=filename, sha256=sha, field_key=FIELD, field_name=LABEL)


def _field_uid(fields, filename, *, nested):
    _check(isinstance(fields, list) and all(isinstance(f, dict) for f in fields), 'attachment_fields')
    rows = [f for f in fields if f.get('field_key') == FIELD or f.get('field_name') == LABEL]
    _check(len(rows) == 1, 'attachment_field_ambiguous')
    row, = rows
    _check(row.get('field_key') == FIELD and row.get('field_type_key') == 'multi_file'
           and (row.get('field_name') == LABEL or (nested and row.get('field_name') in (None, ''))),
           'attachment_field_changed')
    values = row.get('field_value')
    _check(isinstance(values, list) and len(values) <= 1, 'attachment_field_occupied')
    if not values:
        return None
    file, = values
    _check(isinstance(file, dict) and file.get('name') == filename
           and isinstance(file.get('uid'), str) and re.fullmatch('[a-zA-Z0-9_-]{1,254}={0,2}', file['uid']),
           'attachment_field_occupied')
    return file['uid']


def _read(cfg, story, headers, spec):
    # The story itself includes both field definitions. No project-wide schema access needed.
    row = jobs._story(cfg, story, [], headers)
    _check(str(row['id']) == story and row.get('name') == cfg['expected_title']
           and row.get('simple_name') == 'y99fwz' and row.get('project_key') == PROJECT
           and row.get('work_item_type_key') == 'story' and planning_version(row) == VERSION, 'attachment_scope')
    nodes = row['workflow_infos']['workflow_nodes']
    active = row.get('current_nodes', [])
    _check(isinstance(nodes, list) and isinstance(active, list), 'attachment_qa_node')
    qa = [n for n in nodes if n.get('id') == NODE or ''.join(n.get('name', '').lower().split()) in QA_NAMES]
    _check(len(qa) == 1 and qa[0].get('id') == NODE and ''.join(qa[0]['name'].lower().split()) == 'qa测试环境验证'
           and all(n['id'] != NODE for n in active), 'attachment_qa_node')
    node, = qa
    finished = node.get('actual_finish_time')
    _check(isinstance(finished, str) and finished.endswith('Z') and _valid_finish_time(finished), 'attachment_qa_open')
    owners = node.get('owners')
    _check(isinstance(owners, list) and headers['X-USER-KEY'] in owners
           and all(isinstance(v, str) and v and v == v.strip() for v in owners), 'attachment_qa_owner')
    uid = _field_uid(row['fields'], spec['filename'], nested=False)
    _check(_field_uid(node['fields'], spec['filename'], nested=True) == uid, 'attachment_views_disagree')
    scope = _fingerprint([PROJECT, cfg['app_id'], story, VERSION, headers['X-USER-KEY'], NODE,
                          node['name'], finished, sorted(owners), spec, row['name']])
    return scope, uid


# Official Feishu Project SDK, v2/service/attachment/{api,builder}.go.
# Always use the scoped API. Never follow attachment URLs or redirects from field values.
def _transfer(story, headers, operation, content_type, body):
    connection = http.client.HTTPSConnection('project.feishu.cn', timeout=12)
    try:
        path = f'/open_api/{PROJECT}/work_item/story/{story}/file/{operation}'
        auth = {k: headers[k] for k in ('X-USER-KEY', 'X-PLUGIN-TOKEN')}
        connection.request('POST', path, body, {'Content-Type':content_type, **auth})
        reply = connection.getresponse()
        data = read_response_bytes(reply, 1024 * 1024, 'Feishu')
        ok = 200 <= reply.status < 300
        if ok and operation == 'download' and data.startswith(b'%PDF-'):
            return data
        try:
            raw = json.loads(data)
            code = raw.get('err_code') if isinstance(raw, dict) else None
        except ValueError:
            code = None
        diagnostic = f'attachment_{operation}_http_{reply.status}'
        if type(code) is int and 0 < abs(code) < 10**10:
            diagnostic += '_code_' + str(abs(code))
        _check(ok and operation == 'upload' and type(code) is int and code == 0, diagnostic)
    finally:
        connection.close()


def _upload(story, headers, filename, pdf):
    boundary = 'qa' + secrets.token_hex(24)
    prefix = (f'--{boundary}\r\nContent-Disposition: form-data; name="field_key"\r\n\r\n{FIELD}\r\n'
              f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n'
              'Content-Type: application/pdf\r\n\r\n')
    body = prefix.encode() + pdf + f'\r\n--{boundary}--\r\n'.encode()
    _transfer(story, headers, 'upload', 'multipart/form-data; boundary=' + boundary, body)


def _verify_bytes(story, headers, spec, uid):
    data = _transfer(story, headers, 'download', 'application/json', json.dumps({'uuid':uid}).encode())
    _check(hashlib.sha256(data).hexdigest() == spec['sha256'], 'attachment_hash_mismatch')


def _marker(story, spec):
    return designs._root() / ('.qa-report-upload-' + story + '-' + spec['sha256'] + '.json')


def _reserve(story, spec, digest):
    # Durable, exclusive reservation. A timeout may mean Feishu saved the file.
    try:
        fd = os.open(_marker(story, spec), os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise _Blocked('attachment_upload_pending') from None
    with os.fdopen(fd, 'w') as out:
        json.dump(dict(story=story, fields_digest=digest, created_at=int(time.time())), out)
        out.flush()
        os.fsync(out.fileno())


def inspect_attachment(cfg, story, version, headers, pdf_bytes):
    """Read only. A matching name alone cannot establish a previous upload."""
    try:
        spec = _scope(cfg, story, version, headers, pdf_bytes)
        scope, uid = _read(cfg, story, headers, spec)
        if uid:
            _verify_bytes(story, headers, spec, uid)
        else:
            _check(not os.path.lexists(_marker(story, spec)), 'attachment_upload_pending')
        return dict(spec, status='ready', fields_digest=_fingerprint([scope, uid]), already_uploaded=bool(uid))
    except _Blocked as exc:
        return dict(status='blocked', reason=str(exc))
    except _ERRORS:
        return dict(status='blocked', reason='attachment_read_unverified')


def correct_attachment(cfg, story, version, headers, expected_digest, pdf_bytes, verify):
    """Require the original job approval and a fresh snapshot. Only a single POST may write."""
    attempted = False
    try:
        spec = _scope(cfg, story, version, headers, pdf_bytes)
        _check(isinstance(expected_digest, str) and re.fullmatch('[a-f0-9]{64}', expected_digest),
               'attachment_preview_changed')
        try:
            approved = verify()
        except _ERRORS:
            raise _Blocked('attachment_approval_changed') from None
        _check(approved is True or approved is None, 'attachment_approval_changed')
        scope, uid = _read(cfg, story, headers, spec)
        _check(expected_digest == _fingerprint([scope, uid]), 'attachment_preview_changed')
        if not uid:
            _reserve(story, spec, expected_digest)
            attempted = True
            error = 'attachment_readback_unverified'
            try:
                _upload(story, headers, spec['filename'], pdf_bytes)
            except _Blocked as exc:
                error = str(exc)
            except _ERRORS:
                error = 'attachment_upload_unverified'
            # Read back even after an ambiguous HTTP result. Never repeat the upload.
            for delay in (0, .4, 1):
                if delay:
                    time.sleep(delay)
                try:
                    observed, uid = _read(cfg, story, headers, spec)
                except _Blocked as exc:
                    if str(exc) == 'attachment_views_disagree':
                        continue
                    raise
                _check(scope == observed, 'attachment_scope_changed')
                if uid:
                    break
            _check(uid, error)
        _verify_bytes(story, headers, spec, uid)
        return dict(spec, status='corrected', changed=attempted, uid=uid)
    except _Blocked as exc:
        return dict(status='blocked', reason=str(exc))
    except _ERRORS:
        return dict(status='blocked', reason='attachment_readback_unverified' if attempted else 'attachment_read_unverified')
