"""Out-of-document decisions must be bound to the exact Feishu document and remain distinguishable."""
import json
import pytest
from task_server.services import requirement_version_case_design as flow
from task_server.services import requirement_design_model as model
from task_server.services import feishu_development_design as drafts
from test_review_design_materials import version

REVISION = 'b' * 64
NOTES = ['同一款模型成功打印 5 次也达标', '其他机型也推送，入口可见性待确认']


def evidence():
    return dict(story='72', version='58', revision=REVISION, notes=NOTES)


@pytest.mark.parametrize('patch', [dict(story='71'),dict(version='57'),dict(revision='x'),dict(notes=[]),
                                     dict(notes=['']),dict(notes=[None]),dict(notes='bad'),dict(notes=['x'*901])])
def test_refuse_drifted_inputs(patch):
    with pytest.raises(ValueError):
        flow._design_clarifications(dict(design_clarifications=dict(evidence(),**patch)), '72','58',REVISION)


def test_supplement_is_explicit_and_does_not_replace_prd(tmp_path,monkeypatch):
    cfg=dict(user_id='qa')
    event=dict(source='feishu-project:demo', app_id='app', requirement_id='72', revision='42', title='活动',
               acceptance_criteria=['原文含待确认条件'])
    monkeypatch.setattr(drafts.requirement_design, '_store', lambda owner,meta,images:meta)
    original = drafts.store_source(cfg,event,None)
    cfg['design_clarifications'] = flow._design_clarifications(dict(design_clarifications=evidence()), '72','58',REVISION)
    clarified = drafts.store_source(cfg,event,None)
    assert original['prd_file_sha256'] == clarified['prd_file_sha256']
    assert original['clauses'] == clarified['clauses'][:1]
    assert len(clarified['clauses'])==3 and '补充确认' in clarified['clauses'][1]['text']
    assert 'confirmed_source_ids' not in original
    blocks, manifest, digest = model._input(clarified,tmp_path)
    assert digest != model._input(original,tmp_path)[2]
    assert list(manifest)==['P1','P2','P3']
    assert [x['id'] for x in json.loads(blocks[0]['text'])['confirmed_criteria']]==['P2','P3']
    assert 'confirmed_criteria' not in json.loads(model._input(original,tmp_path)[0][0]['text'])
    assert event['acceptance_criteria']==['原文含待确认条件']


def test_no_supplement_for_ordinary_run(version):
    assert flow._design_clarifications({},'72','58',REVISION)==[]
    assert not version[4]


@pytest.mark.parametrize('refs, valid', [(['P1','P8'], True), (['P8'], False),
                                          (['P1','P7'],False), (['P1','P8-4'],False)])
def test_supplement_can_support_but_not_replace_local_evidence(monkeypatch, refs, valid):
    from test_embedded_prd_source_ids import RULES, draft
    confirmed = dict(id='P8',text='【补充确认】失败不扣费')
    source = dict(title='兑换',app='app',version='r',confirmed_criteria=[confirmed],clauses=[confirmed])
    def respond(_, content, system_prompt):
        body = json.loads(content[0]['text'])
        assert body['allowed_source_ids'] == ['P1','P8']
        assert body['confirmed_criteria'] == [confirmed]
        return draft(refs),{},'request'
    monkeypatch.setattr(model,'_call',respond)
    def generate():
        return model._generate_embedded_prd('offline',[dict(type='text',text=json.dumps(source))],'',RULES[:1])[0]
    if valid:
        assert generate()['points'][0]['refs'] == refs
    else:
        with pytest.raises(ValueError,match='invalid_refs'):
            generate()


def test_invalid_preparation_list_quarantined_even_when_steps_well_formed():
    from test_embedded_prd_source_ids import draft
    batch = draft(['P1'])
    original = batch['cases'][0]
    batch['cases'].append(dict(original, id='C2', plan=dict(kind='ui',prerequisites=[dict(login=True)])))
    errors = []
    model._isolate_incomplete_cases(batch, errors)
    assert batch['cases'] == [original] and '准备条件' in errors[0][1]
