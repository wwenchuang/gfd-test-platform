"""One-shot worker for an explicitly approved, already completed QA report.

Run under the platform service account. Preview is read only. Application requires
the digest of the preview and the very same command, policy, owner, story and PDF.
No CLI input selects a Feishu identity, URL, field, node or workflow operation.
"""
import hashlib
import json
import os
from pathlib import Path
import re

from task_server.services import completed_design_repair as jobs
from task_server.services import requirement_report_attachment as attachments

VERSION = '7179546040'
TARGETS = {
    '7205270225': ('圣诞活动方案', '3d0c1becb7eea09ca7543ccdda31c954b3df82da0e1590392f14efa15497f64d',
                   '1860a60e900b513c8605e41a0056fbc57463530929a0255a3533af5e77e8fae5'),
    '7170255146': ('机器装扮模块', 'dfa20ecdffc8bab2cf0faefcbbae039e55c7678729b15ca39647c5175af22189',
                   '1f1c392523598503e6f648f49a72d4a9ad87e118706fbf9907dd12601883e732')
}


def require(value, reason):
    if not value:
        raise ValueError(reason)


def load_scope(story):
    title, command, _ = TARGETS[story]
    raw = json.loads(Path(os.environ['MIDSCENE_FEISHU_REQUIREMENT_CONFIG']).read_text())
    cfg, = [c for c in (raw if isinstance(raw, list) else [raw])
            if c.get('app_id') == 'com.kfb.model' and c.get('work_item_type_key') == 'story'
            and c.get('mode') == 'development_design' and c.get('project_key') == '67a45d4c1b9ba3fa23a3ca0a']
    jobs.jobs._config(cfg)
    require(jobs.designs.authorized(cfg['user_id'], cfg['username']), 'owner_unverified')
    row = jobs._read(cfg['user_id'], command)
    prior = json.loads(row['result'])
    require(row['story'] == story and row['owner'] == cfg['user_id'] and row['id'] == command
            and json.loads(row['config_key']) == [cfg['project_key'], cfg['app_id']]
            and prior.get('title') in ({title, title + ' '} if story == '7170255146' else {title})
            and prior.get('design_only_recovery') is True
            and prior['selection']['version_case_design'] is True
            and prior['selection']['planning_version_id'] == VERSION, 'original_job_mismatch')
    policy = json.loads(Path(os.environ['MIDSCENE_REQUIREMENT_COMMAND_POLICY']).read_text())
    design = jobs.flow.version_case_policy(policy[cfg['project_key']], cfg['app_id'], story, VERSION)
    require('field_9799e2' not in design['case_link_fields'], 'field_overlap')
    return dict(cfg, expected_title=prior['title'], case_link_fields=design['case_link_fields']), row


def run(story, pdf, confirmation=None):
    require(story in TARGETS, 'unsupported_story')
    title, command, expected = TARGETS[story]
    require(hashlib.sha256(pdf).hexdigest() == expected, 'pdf_changed')
    require(confirmation is None or re.fullmatch('[a-f0-9]{64}', confirmation), 'bad_confirmation')
    cfg, row = load_scope(story)
    with jobs._locked(row, confirmation is not None):
        def verify():
            require(load_scope(story) == (cfg, row), 'job_changed')
            return True
        args = (cfg, story, VERSION, jobs.project.project_headers())
        plan = attachments.inspect_attachment(*args, pdf)
        if plan.get('status') != 'ready':
            return plan
        require(plan['title'] == title and plan['sha256'] == expected and
                plan['field_key'] == 'field_9799e2', 'attachment_changed')
        fields = plan['fields_digest']
        digest = hashlib.sha256(json.dumps([command, row['result'], fields, expected],
                                           sort_keys=True).encode()).hexdigest()
        if confirmation is None:
            return dict(plan, confirmation=digest)
        require(confirmation == digest, 'preview_changed')
        verify()
        return attachments.correct_attachment(*args, fields, pdf, verify)
