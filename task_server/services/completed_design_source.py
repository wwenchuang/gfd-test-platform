"""Read-only source verification before correcting a completed design's case link."""

import json
from hashlib import sha256

from . import requirement_design, requirement_intake, requirement_version_case_design as flow
from . import workbench_design_materials as materials
from .feishu_requirement_sync import _item, _value


def _require(condition):
    if not condition:
        raise ValueError('design_inputs_changed')


def _shared_section(cfg, item, prd, policy, choice, refs, *, renewed=None):
    """A shared file can advance without any change to the authorized section.

    Reconstruct the exact signed proposal from today's layout and the snapshot's
    original file version. Only the file version may differ. Recheck membership
    using the normal current selection logic, then verify each exported image.
    """
    selected = materials.selected_section(cfg, item, prd, policy, choice)
    if selected.links:
        return selected
    _require(set(choice) == {'revision', 'frames'})
    raw = _value(item['fields'], materials.design_field(cfg, policy))
    if isinstance(raw, list):
        _require(len(raw) == 1)
        raw = raw[0]
    key, node = materials._reference(raw)
    _require(node and key in cfg.get('figma_files', ()))
    if refs is None:
        versions = _original_versions(cfg, item, key, choice['frames'])
    else:
        versions = {r['version'] for r in refs}
        _require(len(versions) == 1 and all(r['file_key'] == key for r in refs))
    data = materials.knowledge_service.figma_api_json('/files/' + key, {'ids': node})
    path = materials.knowledge_service.figma_find_node_path(data.get('document'), node)
    current = data.get('version')
    _require(path and path[-1].get('type') == 'CANVAS' and all(
        materials.knowledge_service.figma_node_visible(part) for part in path))
    _require(isinstance(current, str) and current)
    canvas = path[-1]
    banners, frames = materials._canvas_layout(canvas)
    release = materials._version(item, policy)

    def revision(version):
        # Links from the PRD are checked by selected_section against the current
        # proposal. They are not part of the banner signature.
        proposal = materials._official_banner(cfg, item, prd, policy, key, canvas, version, release,
                                              banners, frames, [], [])
        _require(len(proposal.candidates) == 1)
        return proposal.candidates[0]['revision']

    _require(any(v != current and revision(v) == choice['revision'] for v in versions))
    current_choice = dict(choice, revision=revision(current))
    selected = materials.selected_section(cfg, item, prd, policy, current_choice)
    _require(selected.links)
    if renewed is not None:
        renewed.update(current_choice)
    return selected


def _original_versions(cfg, item, key, frames):
    # Legacy receipts may lack a design ID. Only stored versions reproducing the
    # operator's signed section can authorize the same frames again.
    versions = set()
    with requirement_design._db() as db:
        rows = db.execute("""SELECT id,meta FROM sources WHERE owner=?
            AND json_extract(meta,'$.requirement_ref.source')=?
            AND json_extract(meta,'$.requirement_ref.app_id')=?
            AND json_extract(meta,'$.requirement_ref.requirement_id')=?
            AND json_extract(meta,'$.material_scope') IS NULL""",
            (cfg['user_id'], 'feishu-project:' + cfg['project_key'], cfg['app_id'], str(item['id'])))
        for sid, raw in rows:
            meta = json.loads(raw)
            refs = meta.get('figma_refs') or []
            if (refs and len(refs) == len(frames) and {r['node_id'] for r in refs} == set(frames)
                    and all(r['file_key'] == key and r['version'] == refs[0]['version'] for r in refs)
                    and requirement_design._source_id(meta) == sid):
                versions.add(refs[0]['version'])
    _require(versions)
    return versions


def refresh_inputs(cfg, item, policy, prior, story, version, material):
    """Keep operator approvals bound to the original PRD and selected section."""
    prd = material.clauses
    revision = materials.approval_revision(item, prd, cfg, policy, images=material.images)
    _require(revision == prior.get('prd_review_revision') == prior.get('confirmed_prd_revision', revision)
             and len(material.images) == prior.get('prd_image_count')
             and flow._design_fields_revision(cfg, policy, item) == prior.get('design_fields_revision'))
    notes = flow._design_clarifications(policy, story, version, revision)
    choice = None
    if 'figma_section_selection' in prior:
        choice = dict(prior['figma_section_selection'])
        selected = _shared_section(cfg, item, prd, policy, choice, None, renewed=choice)
    else:
        combine = bool(cfg.get('figma_files')) and not cfg.get('figma_canvas_frame')
        selected = materials.discover_figma(cfg, item, prd, policy, accept_linked_group=True,
                                            include_prd_links=combine)
    _require(selected.links and len(selected.links) == prior.get('figma_frame_count')
             and selected.origin == prior.get('figma_origin')
             and selected.unavailable == prior.get('figma_unavailable'))
    return selected, choice, notes


def _check(cfg, policy, item, prior, frozen, story, version):
    _require(str(item['id']) == story and version in flow._design_versions(item)
             and prior['selection']['planning_version_id'] == version
             and prior['selection']['version_case_design'] is True)
    _require(frozen['source_type'] == 'excerpt' and frozen.get('material_scope') in (None, 'refreshed')
             and frozen['id'] == requirement_design._source_id({k: v for k, v in frozen.items() if k != 'id'}))
    if 'confirmed_criteria' in prior:
        policy = dict(policy, design_clarifications=prior['confirmed_criteria'])
    _require(flow._design_fields_revision(cfg, policy, item) == prior['design_fields_revision'])
    material = materials.document_material(cfg, item, policy)
    prd = material.clauses
    revision = materials.approval_revision(item, prd, cfg, policy, images=material.images)
    _require(revision == prior['prd_review_revision'] == prior.get('confirmed_prd_revision', revision)
             and len(material.images) == prior['prd_image_count'])
    if frozen.get('material_scope') == 'refreshed':
        refresh = prior['material_refresh']
        _require(refresh['status'] == 'draft_ready' and refresh['design']['source_id'] == frozen['id']
                 and refresh['prd_revision'] == revision)
    # Reproduce the original Feishu intake without storing a new event, draft or image.
    source_cfg = dict(cfg, acceptance_field=materials.document_field(cfg, policy))
    event = requirement_intake._event(_item(source_cfg, item, story, document_clauses=prd)[0])
    _require(frozen['requirement_ref'] == {key: event[key] for key in requirement_intake.IDS}
             and frozen['title'] == event['title'] and frozen['app'] == event['app_id']
             and frozen['version'] == event['revision'] == prior.get('material_revision', event['revision']))
    clauses = event['acceptance_criteria']
    _require(frozen['prd_file_sha256'] == sha256('\n'.join(clauses).encode()).hexdigest())
    notes = flow._design_clarifications(policy, story, version, revision)
    texts = clauses + ['【补充确认】' + text for text in notes]
    expected = [dict(id=f'P{i}', text=text) for i, text in enumerate(texts, 1)]
    _require(frozen['clauses'] == expected and frozen.get('confirmed_source_ids', []) ==
             [row['id'] for row in expected[len(clauses):]])

    refs = frozen['figma_refs']
    _require(isinstance(refs, list) and refs and len(refs) == prior['figma_frame_count'])
    images = frozen['prototypes']
    for i, ref in enumerate(refs, 1):
        caption = f"需求关联设计 {ref['file_key']} 节点 {ref['node_id']}"
        _require(images[i - 1]['file'] == f'prototype-{i}.png' and images[i - 1]['caption'] == caption)
    _require(images[len(refs):] == [
        dict(id=f'V{i}', file=f'prototype-{i}.png', kind='prd_image', caption=img.caption, sha256=img.sha256)
        for i, img in enumerate(material.images, len(refs) + 1)])
    if 'figma_section_selection' in prior:
        choice = prior['figma_section_selection']
        if frozen.get('material_scope') == 'refreshed' and refresh.get('repair_draft'):
            current = refresh['figma_section_selection']
            _require(current['frames'] == choice['frames'])
            choice = current
        selected = _shared_section(cfg, item, prd, policy, choice, refs)
    else:
        combine = bool(cfg.get('figma_files')) and not cfg.get('figma_canvas_frame')
        selected = materials.discover_figma(cfg, item, prd, policy, accept_linked_group=True,
                                            include_prd_links=combine)
    _require(selected.links and len(selected.links) == len(refs)
             and selected.origin == prior['figma_origin'] and selected.unavailable == prior['figma_unavailable'])
    scope = materials.generation_scope(cfg, selected)
    materials.verify_bound_frames(scope, frozen, {}, links=selected.links, count=len(refs))


def check_source(cfg, policy, item, prior, frozen, story, version):
    """Verify an owned draft against the original command and live materials, never node state alone."""
    try:
        _check(cfg, policy, item, prior, frozen, story, version)
    except (ValueError, TypeError, AttributeError, IndexError, KeyError, OSError, RuntimeError) as error:
        if str(error) in ('figma_frame_unavailable', 'prd_document_required', 'prd_document_size_limit'):
            raise ValueError(str(error)) from None
        raise ValueError('design_inputs_changed') from None
