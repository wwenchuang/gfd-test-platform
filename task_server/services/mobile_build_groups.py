"""Receive mobile PGYER notices from the workbench bot's two approved build groups."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import time

CHATS = {'android': 'oc_47688e8cef24d0246c54d0856c8541d0', 'ios': 'oc_ef267c143f23ef2546cf8c34c37730ee'}
PUBLISHER = 'cli_c08abc1da138d00f'
TARGET_VERSION = '2.0.6'
PAGE = re.compile(r'https://(?:www\.)?pgyer\.com/(?:app/build/)?[A-Za-z0-9_-]+')
DATABASE = Path('/var/lib/midscene-mobile-builds/notices.sqlite3')


def field(text, pattern):
    values = set(re.findall(pattern, text, re.M | re.I))
    return values.pop() if len(values) == 1 else None


def parse(platform, message):
    sender = message.get('sender', {})
    if (message.get('deleted') or message.get('chat_id') != CHATS[platform]
            or sender.get('sender_type') != 'app' or sender.get('id') != PUBLISHER):
        return None
    body = json.loads(message['body']['content'])
    if platform == 'android':
        if message.get('msg_type') != 'interactive':
            return None
        title = body.get('header', {}).get('title', {}).get('content', '')
        if ''.join(title.split()) != '智小白3D又有新包了':
            return None
        elements = body.get('elements', [])
        text = '\n'.join(e.get('text', {}).get('content', '') for e in elements)
        version = field(text, r'^\s*APP版本\s*[:：]\s*([\d.]+)\s*$')
        code = field(text, r'^\s*版本号\s*[:：]\s*(\d+)\s*$')
        number = field(text, r'^\s*构建编号\s*[:：]\s*(\d+)\s*$')
        urls = {b['default_url'] for e in elements for a in e.get('actions', [])
                for b in a.get('behaviors', []) if isinstance(b.get('default_url'), str) and PAGE.fullmatch(b['default_url'])}
    else:
        if message.get('msg_type') != 'text':
            return None
        text = body.get('text', '')
        if field(text,r'^\s*应用名称\s*[:：]\s*(\S+)\s*$') != '智小白3D打印手机版':
            return None
        pair = field(text,r'^\s*应用版本\s*[:：]\s*([\d.]+)\s*[（(](\d+)[）)]\s*$')
        version, code = pair or (None,None)
        number = field(text,r'^\s*蒲公英\s*Build\s*号\s*[:：]\s*(\d+)\s*$')
        url = field(text,r'^\s*下载地址\s*[:：]\s*(\S+)\s*$')
        urls = {url} if url and PAGE.fullmatch(url) else set()
    mid = message.get('message_id','')
    if not (re.fullmatch(r'om_[A-Za-z0-9]+',mid) and version and code and number and len(urls)==1):
        raise ValueError('incomplete_mobile_notice')
    return dict(message_id=mid, platform=platform, version=version, code=code, build=number,
                url=urls.pop(), created=int(message['create_time']))


def schema(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS mobile_build_notices (
            message_id TEXT PRIMARY KEY, platform TEXT NOT NULL, version TEXT NOT NULL,
            code TEXT NOT NULL, build TEXT NOT NULL, url TEXT NOT NULL, created INTEGER NOT NULL,
            status TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS mobile_build_rejections (platform TEXT, message_id TEXT, reason TEXT, PRIMARY KEY(platform,message_id));
        CREATE TABLE IF NOT EXISTS mobile_build_evidence (
            message_id TEXT PRIMARY KEY REFERENCES mobile_build_notices(message_id), device TEXT NOT NULL,
            trigger TEXT NOT NULL, installation TEXT NOT NULL, smoke TEXT NOT NULL,
            duration_ms INTEGER, report TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS mobile_build_cursor (platform TEXT PRIMARY KEY, at INTEGER NOT NULL);
    """)


def workflow_snapshot(db):
    cursors = dict(db.execute('SELECT platform,at FROM mobile_build_cursor'))
    rows = db.execute("""SELECT n.message_id,n.platform,n.version,n.code,n.build,n.created,n.status,
                                e.device,e.trigger,e.installation,e.smoke,e.duration_ms,e.report
                         FROM mobile_build_notices n LEFT JOIN mobile_build_evidence e USING(message_id)
                         ORDER BY n.created DESC,n.message_id DESC LIMIT 100""")
    builds = []
    for mid,platform,version,code,build,created,status,device,trigger,installation,smoke,ms,report in rows:
        evidence = None
        if device:
            evidence = dict(device=device, trigger=trigger, installation=installation,
                            smoke=smoke,duration_ms=ms,report=report)
        builds.append(dict(message_id=mid,platform=platform,version=version,code=code,build=build,
                           created=created,status=status,evidence=evidence))
    return dict(target_version=TARGET_VERSION,builds=builds,
                channels=[dict(platform=p, synchronized_at=cursors.get(p)) for p in CHATS])


def read_workflows():
    from .ui_execution_contract import require_ui_actor
    from .mobile_build_retest import annotate
    profile = require_ui_actor(permission='ui.view',app_id='com.kfb.model')
    with closing(sqlite3.connect(DATABASE.as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
        workflow = workflow_snapshot(db)
    annotate(profile,workflow['builds'])
    return workflow


def store(db, build):
    # A reread cannot reset a job already in progress, even after a service restart.
    status = 'awaiting_qa_environment' if build['version'] == TARGET_VERSION else 'observed'
    values = tuple(build[k] for k in ('message_id','platform','version','code','build','url','created'))
    added = db.execute('INSERT OR IGNORE INTO mobile_build_notices VALUES (?,?,?,?,?,?,?,?)', (*values,status)).rowcount
    if not added:
        prior = db.execute('SELECT message_id,platform,version,code,build,url,created FROM mobile_build_notices WHERE message_id=?', values[:1]).fetchone()
        if tuple(prior) != values:
            raise ValueError('notice_identity_changed')
    return bool(added)


def messages(params):
    cmd = [os.environ.get('LARK_CLI','/opt/midscene-feishu-docs/lark-cli'),'api','GET',
           '/open-apis/im/v1/messages','--as','bot','--params',json.dumps(params),'--format','json']
    result = subprocess.run(cmd,capture_output=True,text=True,timeout=45)
    if result.returncode:
        raise RuntimeError('feishu_request_failed')
    data = json.loads(result.stdout)
    if data.get('code',0) != 0 or data.get('ok') is False or 'items' not in data.get('data',{}):
        raise RuntimeError('feishu_history_unavailable')
    return data['data']


def poll(db, platform, end, *, fetch=messages):
    row = db.execute('SELECT at FROM mobile_build_cursor WHERE platform=?',(platform,)).fetchone()
    start = max(0,(row[0]-300) if row else end-86400)
    params = dict(container_id_type='chat',container_id=CHATS[platform],start_time=str(start),
                  end_time=str(end),sort_type='ByCreateTimeAsc',page_size=50,card_msg_content_type='user_card_content')
    seen = set()
    added = 0
    while True:
        page = fetch(params)
        for msg in page['items']:
            try:
                build = parse(platform,msg)
                if build:
                    added += store(db,build)
            except (KeyError,ValueError,TypeError,AttributeError):
                db.execute('INSERT OR IGNORE INTO mobile_build_rejections VALUES (?,?,?)',
                           (platform,str(msg.get('message_id',''))[:120],'invalid_or_changed_notice'))
        if not page.get('has_more'):
            break
        token = page.get('page_token')
        if not token or token in seen:
            raise RuntimeError('feishu_pagination_error')
        seen.add(token)
        params['page_token'] = token
    db.execute('INSERT INTO mobile_build_cursor VALUES (?,?) ON CONFLICT(platform) DO UPDATE SET at=MAX(at,excluded.at)',(platform,end))
    return added


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--database',type=Path,default=DATABASE)
    args=cli.parse_args()
    failed=False
    with closing(sqlite3.connect(args.database,timeout=30)) as db:
        schema(db)
        for platform in CHATS:
            try:
                with db:
                    count=poll(db,platform,int(time.time()))
                print(platform,'received',count,flush=True)
            except (OSError,ValueError,KeyError,RuntimeError,subprocess.SubprocessError,sqlite3.Error) as exc:
                print(platform,'poll_failed',type(exc).__name__,flush=True)
                failed=True
    return int(failed)


if __name__=='__main__':
    raise SystemExit(main())
