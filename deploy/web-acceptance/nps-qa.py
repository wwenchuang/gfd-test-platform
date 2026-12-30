"""Local, explicitly authorized NPS integration exercise. QA only. Writes QA samples."""
import argparse
import getpass
import json
import os
import re
import sys
import time
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path

BASE = 'https://qa-print.wisebeginner3d.com/app'
PATHS = {'auth/phoneLogin', 'users/info', 'nps/check', 'nps/exposure', 'nps/submit'}
# QA contract examples grouped by logical questionnaire, not by number of pages.
SCOPE = (
    ('phone', 'stamp_home', 'stamp', 5),
    ('tablet', 'graffiti_home', 'graffiti', 6),
    ('phone', 'stamp_home', 'stamp', 9),
    ('phone', 'home', 'recommend', 10),
    ('tablet', 'home', 'recommend', 8),
    ('phone', 'ai_model_home', 'ai_model', 1),
    ('tablet', 'ai_model_home', 'ai_model', 9),
    ('tablet', 'stamp_home', 'stamp', 8),
    ('phone', 'cloisonne_home', 'cloisonne', 8),
    ('tablet', 'cloisonne_home', 'cloisonne', 7),
    ('phone', 'puzzle_home', 'puzzle', 6),
    ('tablet', 'puzzle_home', 'puzzle', 5),
    ('phone', 'sign_edit', 'sign', 7),
    ('tablet', 'sign_edit', 'sign', 10),
    ('phone', 'import_closed', 'import', 9),
    ('tablet', 'import_closed', 'import', 4),
    ('tablet', 'graffiti_edit', 'graffiti', 3),
    ('tablet', 'cad_work_home', 'cad_work', 2),
    ('tablet', 'cad_work_edit', 'cad_work', 8),
    ('tablet', 'pixel_model_edit', 'pixel_model', 9),
    ('tablet', 'sculptgl_home', 'sculptgl', 10),
    ('tablet', 'sculptgl_edit', 'sculptgl', 5),
)


def tier(score):
    if type(score) is not int or not 1 <= score <= 10:
        raise ValueError('score')
    return 'negativeTags' if score <= 5 else 'neutralTags' if score <= 8 else 'positiveTags'


def gate(results):
    return len(results) == 3 and sum(x is True for x in results) >= 2


def now():
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec='seconds')


def transport(receipts):
    from task_server.api_testing.executor import HttpExecutor, ExecutorLimits
    client = HttpExecutor(None, None, limits=ExecutorLimits(timeout_seconds=12, max_redirects=0))

    def request(path, body, token=None, client_type='phone'):
        if path not in PATHS or client_type not in ('phone','tablet'):
            raise ValueError('route')
        headers = {'Biz':'ZXB', 'X-Client-Type':client_type, 'Content-Type':'application/json',
                   'X-Request-ID':uuid.uuid4().hex}
        if token:
            headers.update(Authorization=token, Token=token)
        response = client._request('GET' if path == 'users/info' else 'POST',
                                   BASE + '/print3d/api/v1/' + path, headers,
                                   json.dumps(body).encode() if body else None,
                                   authorized_base=BASE, follow_redirects=False)
        data = response.json_body if isinstance(response.json_body, dict) else {}
        code = str(data.get('code'))
        receipts.append(dict(at=now(), path=path, client=client_type, http=response.status_code,
                             code=code if re.fullmatch(r'-?\d{1,6}',code) else 'unknown'))
        if response.status_code != 200 or code != '0':
            raise ValueError('api_result')
        return data.get('data') or {}
    return request


def login(request, phone, code):
    auth = request('auth/phoneLogin', {'phone':phone,'code':code,'source':'H5'})
    token = auth.get('token')
    if not token or not auth.get('userId'):
        raise ValueError('login')
    user = request('users/info', None, token)
    if str(user.get('phone')) not in (phone, phone[:3]+'****'+phone[-4:]) or str(user.get('userId')) != str(auth['userId']):
        raise ValueError('identity')
    return token


def exercise(request, spec, session, token, row, seen):
    client, scene, feature, score = spec
    row.update(client=client, scene=scene, feature=feature, score=score)
    data = request('nps/check', dict(sceneCode=scene,featureCode=feature,sessionId=session),token,client)
    row['shown'] = data.get('show') is True
    if not row['shown']:
        raise ValueError('not_shown')
    trigger = data.get('triggerSn')
    if not trigger or trigger in seen or data.get('featureCode') != feature or not data.get('question'):
        raise ValueError('unmatched_trigger')
    seen.add(trigger)
    options = data.get(tier(score)) or []
    tag = next((x for x in options if x.get('code') and x.get('name') and x['code'] != 'other'), None)
    if not tag:
        raise ValueError('missing_tag')
    row['version'] = str(data.get('ruleVersion',''))[:8]
    row['tag'] = str(tag['name'])[:40]
    row['action'] = 'submit'
    request('nps/exposure',dict(triggerSn=trigger),token,client)
    row['exposed'] = True
    payload = dict(triggerSn=trigger, action='submit', score=score, tags=[tag['code']], content=row['sample'])
    request('nps/submit',payload,token,client)
    row['submitted'] = True


def check_network():
    # Use exactly the executor's policy. Do not submit an account on a blocked network.
    from task_server.api_testing.executor import HostPolicy, HostPolicyError
    try:
        HostPolicy.from_environment().resolve(BASE)
    except (HostPolicyError, OSError):
        print('本机网络无法按平台策略解析 QA 接口。请检查 QA 网络，未发送登录或问卷请求。', file=sys.stderr)
        return False
    return True


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--qa-samples', action='store_true', help='Record samples with a dedicated QA allowlisted account')
    p.add_argument('--receipt', type=Path)
    p.add_argument('--check-network', action='store_true')
    args=p.parse_args()
    if args.check_network:
        if args.qa_samples or args.receipt:
            p.error('network check accepts no other options')
        return 0 if check_network() else 2
    if not args.qa_samples or not args.receipt or not sys.stdin.isatty():
        p.error('explicit QA approval and a terminal required')
    if os.path.lexists(args.receipt):
        print('Receipt already exists. Refusing to repeat the run.', file=sys.stderr)
        return 2
    if not check_network():
        return 2
    phone = getpass.getpass('QA test account: ')
    mask = os.environ.get('MIDSCENE_NPS_EXPECTED_MASK', '')
    if mask and (not re.fullmatch(r'1[3-9][0-9]{9}', phone)
                 or phone[:3] + '****' + phone[-4:] != mask):
        p.error('QA account does not match the test plan')
    label = os.environ.get('MIDSCENE_NPS_RUN_LABEL', 'QA-NPS-'+uuid.uuid4().hex[:8])
    if not re.fullmatch(r'QA-NPS-[a-f0-9]{8}', label):
        p.error('invalid QA sample batch')
    code = getpass.getpass('QA verification code: ')
    if not re.fullmatch(r'1\d{10}', phone) or not re.fullmatch(r'\d{4,8}', code):
        p.error('invalid input')
    sessions={k:uuid.uuid4().hex for k in ('phone','tablet')}
    seen=set()
    smoke=[]
    accepted = 0
    try:
        # A concurrent run may have claimed this path during the prompts.
        fd = os.open(args.receipt, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        print('Receipt already exists. Refusing to repeat the run.', file=sys.stderr)
        return 2
    with os.fdopen(fd, 'w', encoding='utf-8') as out:
        def record(item):
            out.write(json.dumps(item,ensure_ascii=False)+'\n')
            out.flush()
            print(item.get('sample','QA'),item['status'],item.get('reason',''),flush=True)
        audit=[]
        try:
            token=login(transport(audit),phone,code)
        except Exception:
            record(dict(status='blocked',reason='login_or_identity',events=audit))
            return 2
        record(dict(status='identity_matched',events=audit))
        for i, spec in enumerate(SCOPE):
            if i==3 and not gate(smoke):
                record(dict(status='paused',reason='smoke_gate'))
                return 2
            row=dict(sample=label+'-%02d'%(i+1),events=[])
            try:
                exercise(transport(row['events']),spec,sessions[spec[0]],token,row,seen)
                row['status']='accepted'
                accepted += 1
            except ValueError as err:
                row['status']='failed'
                row['reason']=str(err) if str(err) in ('api_result','missing_tag','not_shown','unmatched_trigger') else 'invalid_response'
            except Exception:
                row.update(status='blocked',reason='transport_or_schema')
            record(row)
            if i<3:
                smoke.append(row['status']=='accepted')
            if row['status']=='blocked' or row.get('reason')=='unmatched_trigger' or (row.get('exposed') and not row.get('submitted')):
                return 2
            time.sleep(.55)
    # A trigger is reserved before tags and exposure are checked, even on failure.
    return 0 if accepted == len(SCOPE) else 1


if __name__=='__main__':
    sys.exit(main())
