"""Point and case ID whitespace should survive the verified path consistently."""
import pytest
from task_server.services import requirement_design_model as model, requirement_scripts
from test_requirement_skill_embedded_api_design import answer, scene
from test_embedded_prd_source_ids import CONTENT,RULES

@pytest.mark.parametrize('typo',['point','case'])
def test_context_ids_are_canonical_before_api_binding_and_script_lookup(monkeypatch,typo):
    source_draft=answer()
    if typo=='point':
        source_draft['points'][0]['id']=' T1 '
    else:
        source_draft['cases'][0]['id']=' C1 '
    source_draft['cases'][0]['api_scenarios']=[scene()]
    monkeypatch.setattr(model,'_call',lambda *a,**kw:(source_draft,{},'offline'))
    monkeypatch.setattr(requirement_scripts,'prepare',lambda *a,**kw:{'ready':False})
    api={}
    draft,_,_=model._generate_embedded_prd('offline',CONTENT,'',RULES[:1],verify_sources=True,api_review=api,format_gaps=[])
    assert not api['unbound'] and draft['cases'][0]['api_scenarios']==[scene()]
    source=dict(app='qa',requirement_ref={'requirement_id':'111'},clauses=[dict(id='P1',text='查看统计')],prototypes=[])
    result=model._compile_design(draft,source,{'P1':{}},[])
    assert result['cases'][0]['id']=='C1'
