"""Explicit design recovery may never implicitly request a review or a device run."""
import json
import pytest
from task_server.services import requirement_version_case_design as flow
from test_review_design_materials import version


def run_scoped(version, *, versions=('52', '53'), **flags):
    _, saved, item, _, calls, _, _ = version
    saved.pop('review_requested', None)
    saved.update(flags)
    saved['selection']['version_case_design'] = True
    cfg = dict(project_key='project', mode='development_design', app_id='app', acceptance_field='wiki',
               figma_field='design', figma_files=['Mobile', 'Tablet'])
    policy = {'case_link_fields':['cases'], 'agiletc':dict(create_for_version='52',product_line_id=1,
              biz_id='folder',username='qa',version_label='V2.0.8')}
    return flow.advance(dict(story='123', owner='owner', result=json.dumps(saved)), cfg, policy,
                        design_pin=('123','52','design',versions))


def test_verified_dual_version_can_only_finish_design(version,monkeypatch):
    monkeypatch.setattr(flow, 'resolve_case_set', lambda *args:51)
    version[2]['fields'][0]['field_value']=[53,52]
    assert run_scoped(version)['design_node']=='completed'
    assert version[4]==['sync','design']


@pytest.mark.parametrize('actual', [[53],[52],[52,53,54],[52,53,53],[52,True],None,{},['52','bad']])
def test_recovery_rejects_version_changes(version,actual):
    version[2]['fields'][0]['field_value']=actual
    assert run_scoped(version)['status']=='version_design_scope_changed'
    assert not version[4]


@pytest.mark.parametrize('flag',['full_lifecycle','review_requested','joint_required'])
def test_recovery_rejects_extra_actions(version,flag):
    assert run_scoped(version, versions=('52',), **{flag:True})['status']=='version_design_scope_changed'
    assert not version[4]


def test_recovery_rechecks_all_links_at_writeback(version,monkeypatch):
    version[2]['fields'][0]['field_value']=[52,53]
    real=flow.generation.create_design
    def generate(*args):
        made=real(*args)
        version[2]['fields'][0]['field_value']=[52]
        return made
    monkeypatch.setattr(flow.generation,'create_design',generate)
    assert run_scoped(version)['status']=='design_inputs_changed'
    assert not version[4]
