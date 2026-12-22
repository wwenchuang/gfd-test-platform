"""A new Feishu requirement cannot run out of space because of unrelated imported files."""
import pytest
from task_server.services import requirement_design as design

def ref(story, **kw):
    return {'source':'feishu-project:abc','app_id':'app','requirement_id':story,'revision':'1',**kw}


@pytest.fixture
def put(tmp_path,monkeypatch):
    monkeypatch.setattr(design,'_root',lambda:tmp_path)
    def add(n,scope=None,*,refresh=False):
        meta={'title':str(n)}
        if scope is not None:
            meta['requirement_ref']=scope
        return design._store('owner',meta,{},refreshed=refresh)
    return add


def test_live_import_count_does_not_starve_next_requirement(put):
    for n in range(31):
        put(n,ref('12'))
    for n in range(4):
        put(n,ref('13'),refresh=True)
    put('manual')
    sid=put('new',ref('14'))
    assert sid==put('new',ref('14'))
    assert put('manual-next')


def test_same_requirement_cannot_escape_quota_by_changing_revision(put):
    for n in range(32):
        put(n,ref('1',revision=str(n)))
    assert put(0,ref('1',revision='0'))
    with pytest.raises(ValueError,match='材料存储上限'):
        put(32,ref('1',revision='32'))
    assert put(32,ref('2'))
    assert put(32,ref('1',app_id='other'))


@pytest.mark.parametrize('bad',[None,{},ref('2',source='manual'),ref(''),ref('2',app_id='')])
def test_invalid_or_manual_scope_does_not_get_its_own_quota(put,bad):
    for n in range(32):put(n)
    with pytest.raises(ValueError,match='材料存储上限'):
        put('new',bad)
