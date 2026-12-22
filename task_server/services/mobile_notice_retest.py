"""Link an evidenced QA failure to its later real-device retest on a newer distribution build."""
from contextlib import closing
import json
import sqlite3

from . import feishu_project_client as project


def schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS mobile_release_issues (
        owner TEXT, project TEXT, kind TEXT, item TEXT, platform TEXT, case_id TEXT, revision TEXT,
        issue INTEGER, original_build INTEGER, PRIMARY KEY(owner,project,kind,item,platform,case_id,revision,issue))""")
    db.execute("""CREATE TABLE IF NOT EXISTS mobile_issue_sources (
        owner TEXT, project TEXT, kind TEXT, issue INTEGER, platform TEXT, case_id TEXT, revision TEXT,
        batch TEXT NOT NULL, PRIMARY KEY(owner,project,kind,issue,platform,case_id,revision))""")
    db.execute("""CREATE TABLE IF NOT EXISTS mobile_retest_comments (
        project TEXT, issue INTEGER, batch TEXT, text TEXT NOT NULL, receipt INTEGER,
        PRIMARY KEY(project,issue,batch))""")


def write_once(db, project_key, kind, issue, batch_id, content):
    key = (project_key,issue,batch_id)
    row = db.execute('SELECT text,receipt FROM mobile_retest_comments WHERE project=? AND issue=? AND batch=?',key).fetchone()
    if row and row[1]:
        return row[1]
    path = f'/open_api/{project_key}/work_item/{kind}/{issue}'
    headers = project.project_headers()
    with db:
        insert = db.execute('INSERT OR IGNORE INTO mobile_retest_comments VALUES(?,?,?,?,NULL)',(*key,content)).rowcount
    if insert:
        # Commit intent first. A lost response is recovered by reading the original issue.
        reply = project.project_post(path+'/comment/create',{'content':content},headers=headers)
        receipt = reply.get('data')
    else:
        text = db.execute('SELECT text FROM mobile_retest_comments WHERE project=? AND issue=? AND batch=?',key).fetchone()[0]
        receipt = project.find_comment(path,issue,text,headers)
    if type(receipt) is int and receipt > 0:
        with db:
            db.execute('UPDATE mobile_retest_comments SET receipt=? WHERE project=? AND issue=? AND batch=?',(receipt,*key))
        return receipt


def bind_issue(db, key, issue, number, batch_id):
    with db:
        db.execute('INSERT OR IGNORE INTO mobile_release_issues VALUES(?,?,?,?,?,?,?,?,?)',(*key,issue,number))
        db.execute("""INSERT OR IGNORE INTO mobile_issue_sources
                      SELECT owner,project,kind,issue,platform,case_id,revision,?
                      FROM mobile_release_issues WHERE
                      (owner,project,kind,item,platform,case_id,revision,issue,original_build)=(?,?,?,?,?,?,?,?,?)""",
                   (batch_id,*key,issue,number))


def bind_report_issue(target, requirement, batch, attempt, issue):
    """Bind a report submission to the build receipt already recorded for this requirement."""
    from .mobile_build_groups import DATABASE
    from . import feishu_build_plan, requirement_design

    build = batch['selection']['expected_build']
    key = (batch['owner_user_id'],target['project_key'],target['work_item_type_key'],requirement['requirement_id'],
           attempt['platform'],attempt['case_id'],attempt['case_revision'])
    if not DATABASE.exists():
        return False
    with closing(sqlite3.connect(DATABASE.as_uri() + '?mode=rw',uri=True,timeout=3)) as db:
        schema(db)
        number = None
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='mobile_release_runs'").fetchone():
            rows = db.execute('SELECT scope FROM mobile_release_runs WHERE owner=? AND message_id=?',
                              (key[0],build['build_id'])).fetchall()
            scopes = [json.loads(row[0]) for row in rows]
            matching = [scope for scope in scopes if
                        (scope.get('requirement_id'),scope.get('platform'),scope.get('package'),scope.get('version'),scope.get('code')) ==
                        (key[3],key[4],build['package'],build['version_name'],build['version_code'])]
            if len(matching) == 1 and str(matching[0].get('build','')).isdigit():
                number = int(matching[0]['build'])
        if number is None:
            with requirement_design._db() as designs:
                feishu_build_plan._inbox(designs)
                rows = designs.execute("""SELECT material FROM feishu_qa_builds WHERE
                    owner=? AND app_id=? AND project=? AND item=? AND platform=? AND build_id=?""",
                    (key[0],batch['app_id'],key[1],key[3],key[4],build['build_id'])).fetchall()
                numbers = set()
                for (raw,) in rows:
                    record = json.loads(raw)
                    if all(record.get(k) == build[k] for k in ('environment','package','version_name','version_code')):
                        numbers.add(record.get('build_sequence'))
                if len(numbers)==1:
                    number, = numbers
        if type(number) is not int or not 0 < number < 2**63:
            return False
        bind_issue(db,key,issue,number,batch['ui_batch_id'])
        return True


def observe(db, cfg, scope, batch, review, target):
    if (not batch.get('execution_settled') or not target or target.get('project_key')!=cfg['project_key']
            or batch.get('owner_user_id')!=cfg['user_id'] or batch.get('app_id')!=cfg['app_id']):
        return
    expected = batch['selection'].get('expected_build',{})
    if (expected.get('environment'),expected.get('build_id')) != ('qa',scope['message_id']):
        return
    schema(db)
    found = {a['attempt_id']:a for a in (review or {}).get('attempts',[]) if a.get('status')=='submitted'}
    number = int(scope['build'])
    for attempt in batch['case_attempts']:
        if attempt['platform']!=scope['platform']:
            continue
        key = (cfg['user_id'],cfg['project_key'],target['work_item_type_key'],scope['requirement_id'],
               attempt['platform'],attempt['case_id'],attempt['case_revision'])
        issue = found.get(attempt['attempt_id'],{}).get('issue_id')
        if type(issue) is int and issue > 0 and attempt['status']=='failed':
            bind_issue(db,key,issue,number,batch['ui_batch_id'])
        if attempt['attempt_no'] != 1 and attempt['attempt_id'] not in found:
            continue
        if attempt['status'] not in ('passed','failed') or not attempt.get('stop_confirmed'):
            continue
        previous = db.execute("""SELECT issue FROM mobile_release_issues WHERE
            (owner,project,kind,item,platform,case_id,revision)=(?,?,?,?,?,?,?) AND original_build<?""",(*key,number)).fetchall()
        for (prior,) in previous:
            if attempt['status']=='failed' and issue!=prior:
                continue
            bid=batch['ui_batch_id']
            result='通过' if attempt['status']=='passed' else '同一断言仍失败'
            content=(f"QA 真机复测{result}。需求 {scope['requirement_id']}，{scope['platform']} "
                     f"{scope['version']} Build {number}，设备 {attempt['device_id']}。\n"
                     f"工作台报告 /task-manager.html?ui_batch={bid}")
            write_once(db,cfg['project_key'],target['work_item_type_key'],prior,bid,content)
