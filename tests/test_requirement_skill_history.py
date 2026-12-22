"""Historical QA requests stay readable without overriding a current audit."""
from contextlib import closing
from hashlib import sha256
import json
import sqlite3

import pytest

from task_server.services import feishu_development_design as generation


@pytest.fixture
def db():
    with closing(sqlite3.connect(':memory:')) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute('CREATE TABLE designs(id, owner, source, request, status, created, result)')
        yield conn


def old_request(version, embedded, attempt, audit=8):
    # Literal release labels match QA v19 and the v20 development baseline.
    label = f'development-design/sid/requirement-design.zh.v{version}'
    if embedded:
        label += f'/embedded-prd-coverage-review-{audit}'
    if attempt:
        label += '/retry-' + str(attempt)
    return sha256(label.encode()).hexdigest()[:32]


def insert(db, request, *, status='completed', name='old', clock=1, interrupted=False):
    result = {'cases':[{'id':'C1'}]}
    if interrupted:
        result['evidence'] = {'embedded_prd_audit':{'completed':False}}
    db.execute("INSERT INTO designs VALUES (?, 'owner', 'sid', ?, ?, ?, ?)",
               (name, request, status, clock, json.dumps(result)))


@pytest.mark.parametrize('version,embedded,audit', [
    (19,False,8), (19,True,8), (20,False,8), (20,True,8), (20,True,9), (21,False,9), (21,True,9), (22,True,9), (22,True,10), (22,True,11), (22,True,12),
])
@pytest.mark.parametrize('attempt', [0,1,2])
def test_qa_lookup_is_compatible_only_for_history_and_frozen_builds(db, version, embedded, audit, attempt):
    insert(db, old_request(version, embedded, attempt, audit))
    assert generation.last_design(db,'owner','sid')['id'] == 'old'
    assert generation.last_design(db,'owner','sid',allow_legacy=True)['id'] == 'old'
    assert generation.last_design(db,'owner','sid',allow_legacy=False) is None
    assert generation.last_design(db,'owner','sid',embedded_review=True) is None
    assert generation.last_design(db,'owner','sid',embedded_review=False) is None
    assert generation.last_design(db,'other','sid') is None
    assert generation.last_design(db,'owner','other') is None


@pytest.mark.parametrize('legacy_time', [1,9])
@pytest.mark.parametrize('state', ['running','failed','interrupted','completed'])
def test_no_downgrade_even_if_legacy_receipt_is_written_later(db, legacy_time, state):
    insert(db, old_request(19,True,1), clock=legacy_time)
    insert(db, old_request(20,True,2), name='old-v20', clock=legacy_time + 1)
    insert(db, old_request(20,True,2,9), name='old-v20-r9', clock=legacy_time + 2)
    key = generation.design_request('sid', embedded_review=True)
    insert(db, key, status='completed' if state == 'interrupted' else state,
           clock=4, name='new', interrupted=state == 'interrupted')
    for flags in ({},{'allow_legacy':True},{'allow_legacy':False}):
        observed = generation.last_design(db,'owner','sid', **flags)
        if state == 'interrupted':
            assert observed is None
        else:
            assert observed['id'] == 'new' and observed['status'] == state
    assert generation.last_design(db,'owner','sid',embedded_review=True)['id'] == 'new'


def test_incomplete_legacy_audit_does_not_fall_back_again(db):
    insert(db, old_request(19,False,0))
    insert(db, old_request(19,True,1), clock=2, interrupted=True)
    assert generation.last_design(db, 'owner', 'sid') is None


def test_deployed_v20_audit_failure_is_not_hidden_by_a_delayed_v19_receipt(db):
    insert(db, old_request(20,True,0,9), name='failed-audit', interrupted=True)
    insert(db, old_request(19,True,1), clock=2)
    assert generation.last_design(db, 'owner', 'sid') is None


@pytest.mark.parametrize('partial', [True,False])
def test_signed_revision_12_for_frozen_plan_only(db, monkeypatch,tmp_path,partial):
    from test_requirement_skill_embedded_api_design import generated, answer, GUI
    from task_server.services import requirement_coverage as coverage
    data = generated(monkeypatch,tmp_path,GUI,answer())
    data['evidence']['embedded_prd_audit']['skill_revision']='embedded-prd-coverage-review-12'
    if partial:
        data['evidence']['embedded_prd_audit']['source_review']['pending']=['P1.1']
    data['evidence']['audit_sha256'] = coverage.audit_fingerprint(data)
    insert(db, old_request(22,True,0,12))
    db.execute("UPDATE designs SET result=?", (json.dumps(data),))
    assert not coverage.audit_complete(data)
    assert generation.last_design(db,'owner','sid',allow_legacy=False) is None
    assert generation.last_design(db,'owner','sid',embedded_review=True) is None
    frozen = generation.last_design(db,'owner','sid',allow_legacy=True)
    assert (frozen is None) == partial
    data['cases'][0]['expected'] = 'changed'
    db.execute("UPDATE designs SET result=?", (json.dumps(data),))
    assert generation.last_design(db,'owner','sid',allow_legacy=True) is None


def test_completed_audit_with_invalid_partition_is_not_dispatched(db,monkeypatch,tmp_path):
    from test_requirement_skill_embedded_api_design import generated, answer, GUI
    data = generated(monkeypatch,tmp_path,GUI,dict(answer(),questions=[None]))
    insert(db,generation.design_request('sid',embedded_review=True))
    db.execute("UPDATE designs SET result=?", (json.dumps(data),))
    assert generation.last_design(db,'owner','sid',allow_legacy=False) is None
    assert generation.last_design(db,'owner','sid',embedded_review=True)['id']=='old'
