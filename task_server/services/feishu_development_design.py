"""Create a private reviewable design from a development-stage Feishu requirement."""
import base64
import hashlib
import json
import math
import re
import time
from urllib.parse import urlsplit

from . import knowledge_service, requirement_coverage, requirement_design, requirement_intake


def _canvas_frame(file_key, canvas_id, binding):
    if (file_key, canvas_id) != (binding['file_key'], binding['canvas_id']):
        raise ValueError('figma_canvas_frame_mismatch')
    # The file endpoint returns the selected layer and its ancestors in the same revision.
    data = knowledge_service.figma_api_json('/files/' + file_key, {'ids':binding['layer_id']})
    path = knowledge_service.figma_find_node_path(data.get('document'), binding['layer_id'])
    if (len(path) < 4 or path[1].get('type') != 'CANVAS' or path[1].get('id') != canvas_id
            or path[-1].get('name') != binding['layer_name']
            or not all(knowledge_service.figma_node_visible(node) for node in path)
            or not any(node.get('id') == binding['frame_id'] and node.get('type') == 'FRAME'
                       for node in path[2:-1])):
        raise ValueError('figma_canvas_frame_mismatch')
    return binding['frame_id'], data.get('version')


def prototype_reference(cfg, link):
    if isinstance(link, dict):
        link = link.get('link') or link.get('url')
    if not isinstance(link, str) or not link.startswith(('https://www.figma.com/', 'https://figma.com/')):
        raise ValueError('figma_frame_link_required')
    file_key, node = knowledge_service.parse_figma_url(link)
    if file_key not in cfg['figma_files'] or not re.fullmatch(r'[0-9]+:[0-9]+', node):
        raise ValueError('figma_frame_out_of_scope')
    return file_key, node


def _export_scale(document):
    bounds = document.get('absoluteRenderBounds') or document.get('absoluteBoundingBox') or {}
    size = [bounds.get(name) for name in ('width', 'height')]
    if not all(type(value) in (int,float) and math.isfinite(value) and value > 0 for value in size):
        return 1.0
    width, height = size
    return max(0.01, min(1.0, 4000 / max(size), math.sqrt(7_800_000 / (width * height))))


def _download_png(url):
    parsed = urlsplit(url) if isinstance(url, str) else None
    if not parsed or parsed.scheme != 'https' or not parsed.hostname:
        raise ValueError('figma_export_unavailable')
    try:
        blob = knowledge_service._urlopen_bytes(url, timeout=30, max_bytes=requirement_design.MAX_IMAGE, retries=1)
        return requirement_design.clean_prototype_png(base64.b64encode(blob).decode('ascii'))
    except ValueError as error:
        if not str(error).startswith(('图片过大', '原型图片超过', '请使用 2 MiB 内')):
            raise
        return None


def _prototype(cfg, link):
    file_key, node = prototype_reference(cfg, link)
    scale = 1.0
    if 'figma_canvas_frame' in cfg:
        node, version = _canvas_frame(file_key, node, cfg['figma_canvas_frame'])
    else:
        data = knowledge_service.figma_api_json('/files/' + file_key + '/nodes', {'ids':node})
        doc = ((data.get('nodes') or {}).get(node) or {}).get('document') or {}
        version = data.get('version') if doc.get('id') == node else None
        scale = _export_scale(doc)
    if not isinstance(version,str) or not version:
        raise ValueError('figma_frame_unavailable')
    for ratio in dict.fromkeys((scale, max(0.01, scale * 0.65))):
        exports = knowledge_service.figma_api_json('/images/' + file_key, {
            'ids':node, 'format':'png', 'version':version, 'scale':format(ratio, '.4g')})
        url = (exports.get('images') or {}).get(node)
        png = _download_png(url)
        if png is None:
            continue
        return dict(file_key=file_key, node_id=node, version=version), png
    raise ValueError('figma_image_limits')


def _section_binding(cfg, links):
    """Both cache hits and fresh exports require a current, ordered page selection."""
    from . import feishu_wiki_acceptance as wiki, requirement_design_model as model

    section = cfg.get('verified_figma_section')
    if (not isinstance(section, dict) or set(section) != {'file_key', 'canvas', 'frames', 'version'}
            or any(k in cfg for k in ('figma_canvas_frame', 'verified_figma_canvas', 'design_target'))
            or cfg.get('material_scope') in ('prd_only', 'description_only')):
        raise ValueError('figma_binding_changed')
    key, canvas, nodes, version = (section[k] for k in ('file_key', 'canvas', 'frames', 'version'))
    if (not isinstance(links, list) or not model.MAX_PROTOTYPES < len(links) <= model.MAX_SECTION_FRAMES
            or not isinstance(nodes, list) or len(nodes) != len(links)):
        raise ValueError('figma_frame_count_invalid')
    if (not isinstance(key, str) or not re.fullmatch(r'[a-zA-Z0-9]{1,100}', key)
            or cfg.get('figma_files') != [key] or not isinstance(version, str) or not version.strip()
            or not isinstance(canvas, str) or not re.fullmatch(r'[0-9]+:[0-9]+', canvas)
            or any(not isinstance(n, str) or not re.fullmatch(r'[0-9]+:[0-9]+', n) for n in nodes)
            or canvas in nodes or len(set(nodes)) != len(nodes)):
        raise ValueError('figma_binding_changed')
    nodes = list(nodes)
    try:
        refs = [prototype_reference(cfg, url) for url in links]
    except ValueError:
        raise ValueError('figma_binding_changed') from None
    if refs != [(key, node) for node in nodes]:
        raise ValueError('figma_binding_changed')
    images = cfg.get('prd_images', ())
    remaining = wiki.MAX_PRD_IMAGE_BYTES - sum(len(im.png) for im in images)
    if len(images) > wiki.MAX_PRD_IMAGES or remaining <= 0:
        raise ValueError('prd_document_size_limit')

    return dict(section, frames=nodes), remaining


def _section_exports(cfg, links):
    """Recheck only a verified page's ordered mobile frames and render that exact version."""
    section, remaining = _section_binding(cfg, links)
    key, nodes, version = section['file_key'], section['frames'], section['version']

    def batches(ids):
        for start in range(0, len(ids), 12):
            yield ids[start:start + 12]

    groups, saved = {}, {}
    try:
        # Request the current nodes before exporting. A pinned historical snapshot
        # must not mask a page change since discovery.
        for batch in batches(nodes):
            data = knowledge_service.figma_api_json('/files/' + key + '/nodes',
                                                    {'ids': ','.join(batch), 'depth': 1})
            if data.get('version') != version:
                raise ValueError('figma_changed_during_snapshot')
            for node in batch:
                doc = ((data.get('nodes') or {}).get(node) or {}).get('document') or {}
                if (doc.get('id') != node or doc.get('type') != 'FRAME'
                        or not knowledge_service.figma_node_visible(doc)):
                    raise ValueError('figma_frame_unavailable')
                groups.setdefault(format(_export_scale(doc), '.4g'), []).append(node)
        for _ in range(2):
            retry = {}
            for ratio, ids in groups.items():
                for batch in batches(ids):
                    response = knowledge_service.figma_api_json('/images/' + key, {
                        'ids': ','.join(batch), 'version': version, 'format': 'png', 'scale': ratio})
                    if response.get('version', version) != version:
                        raise ValueError('figma_changed_during_snapshot')
                    exports = response.get('images') or {}
                    for node in batch:
                        png = _download_png(exports.get(node))
                        if png is None:
                            smaller = format(max(0.01, float(ratio) * 0.65), '.4g')
                            if smaller == ratio:
                                raise ValueError('figma_image_limits')
                            retry.setdefault(smaller, []).append(node)
                            continue
                        remaining -= len(png)
                        if remaining < 0:
                            raise ValueError('prd_document_size_limit')
                        saved[node] = png
            groups = retry
    except (ValueError, OSError, RuntimeError, TypeError, AttributeError, KeyError, OverflowError) as error:
        if str(error).startswith('figma_') or str(error) == 'prd_document_size_limit':
            raise
        raise ValueError('figma_search_unavailable') from None
    if len(saved) != len(nodes):
        raise ValueError('figma_image_limits')
    return [(dict(file_key=key, node_id=node, version=version), saved[node]) for node in nodes]


def _desktop_frames(cfg, meta, links):
    """Only a current workbench canvas selection can enable private archive reuse."""
    if meta.get('design_target') != 'desktop_client' or 'verified_figma_canvas' not in cfg:
        return []
    selection = cfg['verified_figma_canvas']
    if (not isinstance(selection, dict) or set(selection) != {'canvas', 'frames', 'version'}
            or not isinstance(selection['canvas'], str) or not re.fullmatch(r'[0-9]+:[0-9]+', selection['canvas'])
            or not isinstance(selection['version'], str) or not selection['version'].strip()
            or 'figma_canvas_frame' in cfg):
        raise ValueError('figma_binding_changed')
    refs = [prototype_reference(cfg, url) for url in links]
    key = refs[0][0]
    nodes = [node for _, node in refs]
    if (not re.fullmatch('[a-zA-Z0-9]{1,100}', key) or cfg['figma_files'] != [key]
            or any(k != key for k, _ in refs) or nodes != selection['frames']
            or selection['canvas'] in nodes or len(set(nodes)) != len(nodes)):
        raise ValueError('figma_binding_changed')
    # Normal source IDs deliberately omit individual frame versions. Pin this
    # reviewed canvas separately so identical pixels never hide a version change.
    meta['desktop_canvas'] = dict(file_key=key, canvas=selection['canvas'], version=selection['version'], frames=nodes)
    return [dict(file_key=key, node_id=node, version=selection['version']) for node in nodes]


def _prd_entry(index, image):
    return dict(id=f'V{index}', file=f'prototype-{index}.png',
                sha256=image.sha256, caption=image.caption, kind='prd_image')


def _archived_frames(owner, meta, refs, *, prd_images=()):
    """Read a complete matching PNG set from this owner's immutable sources only."""
    if not refs:
        return []
    mobile = 'figma_section' in meta
    if mobile:
        # A refresh creates its own source id. It may reuse identical pixels,
        # never an old draft, receipt or material decision.
        expected = [_prd_entry(i, image) for i, image in enumerate(prd_images, len(refs) + 1)]
        excluded = {'material_scope', 'figma_refs', 'prototypes'}
        current = {k: v for k, v in meta.items() if k not in excluded}
    with requirement_design._db() as db:
        db.execute('BEGIN')
        records = db.execute("""SELECT id,meta FROM sources WHERE owner=?
            AND (json_extract(meta,'$.design_target')='desktop_client'
                 OR json_type(meta,'$.figma_section')='object')
            AND json_extract(meta,'$.requirement_ref.requirement_id')=?
            ORDER BY created DESC""", (owner, meta['requirement_ref']['requirement_id']))
        for sid, raw in records:
            saved = json.loads(raw)
            if mobile:
                if {k: v for k, v in saved.items() if k not in excluded} != current:
                    continue
                if not requirement_design._verified_section(saved):
                    raise ValueError('figma_binding_changed')
            elif any(saved.get(k) != meta.get(k) for k in (
                    'desktop_canvas', 'requirement_ref', 'app', 'version', 'title', 'source_type',
                    'prd_file_sha256', 'clauses', 'confirmed_source_ids')):
                continue
            images = saved.get('prototypes')
            if (saved.get('figma_refs') != refs or not isinstance(images, list) or len(images) < len(refs)
                    or requirement_design._source_id(saved) != sid):
                raise ValueError('figma_binding_changed')
            if mobile:
                from .feishu_wiki_acceptance import MAX_PRD_IMAGE_BYTES
                if images[len(refs):] != expected:
                    continue
                count, size = db.execute('SELECT count(*),sum(length(image)) FROM images WHERE owner=? AND source=?',
                                         (owner, sid)).fetchone()
                if count != len(images):
                    raise ValueError('figma_frame_unavailable')
                if size > MAX_PRD_IMAGE_BYTES:
                    raise ValueError('prd_document_size_limit')
            batch = []
            for i, photo in enumerate(images if mobile else images[:len(refs)], 1):
                vid = f'V{i}'
                row = db.execute('SELECT image FROM images WHERE owner=? AND source=? AND id=? AND length(image)<=?',
                                 (owner, sid, vid, requirement_design.MAX_IMAGE)).fetchone()
                if (not row or not isinstance(photo, dict) or photo.get('id') != vid
                        or photo.get('kind') != ('prd_image' if i > len(refs) else None)
                        or photo.get('file') != f'prototype-{i}.png' or not isinstance(row[0], bytes)
                        or not 0 < len(row[0]) <= requirement_design.MAX_IMAGE
                        or hashlib.sha256(row[0]).hexdigest() != photo.get('sha256')):
                    raise ValueError('figma_frame_unavailable')
                if i <= len(refs):
                    batch.append((refs[i-1], row[0]))
            break
        else:
            return []
    # Decode the verified immutable bytes without retaining a SQLite reader
    # while other workbench jobs submit their results.
    for _, png in batch:
        try:
            requirement_design.clean_prototype_png(base64.b64encode(png).decode('ascii'))
        except ValueError:
            raise ValueError('figma_frame_unavailable') from None
    return batch


def store_source(cfg, event, link, *, refreshed=False):
    clauses = event['acceptance_criteria']
    meta = dict(source_type='excerpt', title=event['title'], app=event['app_id'], version=event['revision'],
                requirement_ref={key:event[key] for key in requirement_intake.IDS},
                prd_file_sha256=hashlib.sha256('\n'.join(clauses).encode()).hexdigest(),
                clauses=[dict(id='P'+str(i),text=text) for i,text in enumerate(clauses,1)], prototypes=[])
    if 'design_target' in cfg:
        # The workbench resolves this against the selected project and version.
        # Never copy a target from the event text, Figma label or a proposed draft.
        scope = requirement_design._material_bucket(meta['requirement_ref'])
        if (cfg['design_target'] != 'desktop_client' or not scope
                or scope[:2] != ('feishu-project:' + str(cfg.get('project_key') or ''), cfg.get('app_id'))
                or cfg.get('material_scope') == 'description_only' or cfg.get('expand_coupon_tiers')):
            raise ValueError('prd_document_out_of_scope')
        meta['design_target'] = cfg['design_target']
    if cfg.get('design_clarifications'):
        # Keep PRD bytes, revision and original P numbers intact, even on a retry.
        meta['confirmed_source_ids'] = []
        for text in cfg['design_clarifications']:
            if len(meta['clauses']) >= 100:
                raise ValueError('prd_document_size_limit')
            ref = 'P' + str(len(meta['clauses']) + 1)
            meta['clauses'].append(dict(id=ref, text='【补充确认】' + requirement_design._text(text, 880)))
            meta['confirmed_source_ids'].append(ref)
    if refreshed:
        meta["material_scope"] = "refreshed"
    elif cfg.get("material_scope") in {"prd_only", "description_only"}:
        meta["material_scope"] = cfg["material_scope"]
    if cfg.get("pilot_focus"):
        meta["pilot_focus"] = cfg["pilot_focus"]
    if cfg.get("expand_coupon_tiers"):
        meta["expand_coupon_tiers"] = True
        if cfg.get("design_evidence_notes"):
            meta["design_evidence_notes"] = cfg["design_evidence_notes"]
    images = {}
    section = 'verified_figma_section' in cfg
    if section:
        scope = requirement_design._material_bucket(meta['requirement_ref'])
        if (not cfg.get('figma_field') or not cfg.get('user_id') or not scope
                or scope[:2] != ('feishu-project:' + str(cfg.get('project_key') or ''), cfg.get('app_id'))
                or not meta['requirement_ref'].get('revision')):
            raise ValueError('prd_document_out_of_scope')
    if 'figma_field' in cfg:
        from .requirement_design_model import MAX_PROTOTYPES

        links = link if isinstance(link,list) else [link]
        if section:
            selection, remaining = _section_binding(cfg, links)
            meta['figma_section'] = selection
            pinned = [dict(file_key=selection['file_key'], node_id=n, version=selection['version'])
                      for n in selection['frames']]
            prepared = _archived_frames(cfg['user_id'], meta, pinned, prd_images=cfg.get('prd_images', ()))
            if not prepared:
                prepared = _section_exports(cfg, links)
            if len(prepared) != len(pinned):
                raise ValueError('figma_frame_unavailable')
            if sum(len(png) for _, png in prepared) > remaining:
                raise ValueError('prd_document_size_limit')
        else:
            if not 1 <= len(links) <= MAX_PROTOTYPES:
                raise ValueError('figma_frame_count_invalid')
            pinned = _desktop_frames(cfg, meta, links)
            prepared = _archived_frames(cfg['user_id'], meta, pinned)
        meta['figma_refs'] = []
        versions = {}
        seen = set()
        for i,url in enumerate(links,1):
            try:
                ref, png = prepared[i-1] if prepared else _prototype(cfg,url)
                if pinned and ref != pinned[i-1]:
                    raise ValueError('figma_changed_during_snapshot')
            except ValueError as error:
                if str(error).startswith('figma_'):
                    raise
                raise ValueError('figma_search_unavailable') from None
            file_key = ref['file_key']
            if versions.setdefault(file_key,ref['version']) != ref['version']:
                raise ValueError('figma_changed_during_snapshot')
            node = (file_key,ref['node_id'])
            if node in seen:
                raise ValueError('duplicate_figma_frame')
            seen.add(node)
            vid='V'+str(i)
            meta['figma_refs'].append(ref)
            meta['prototypes'].append(dict(id=vid,file=f'prototype-{i}.png',sha256=hashlib.sha256(png).hexdigest(),
                                           caption=f"需求关联设计 {file_key} 节点 {ref['node_id']}"))
            images[vid] = png
    prd_images = cfg.get('prd_images', ())
    if prd_images:
        from .requirement_design_model import MAX_PROTOTYPES

        if len(images) + len(prd_images) > MAX_PROTOTYPES:
            # No expanded capacity for manual imports or a different project.
            bucket = requirement_design._material_bucket(meta['requirement_ref'])
            if (not bucket or bucket[:2] != ('feishu-project:' + str(cfg.get('project_key') or ''), cfg.get('app_id'))):
                raise ValueError('prd_document_out_of_scope')
            from .feishu_wiki_acceptance import MAX_PRD_IMAGES
            if len(prd_images) > MAX_PRD_IMAGES:
                raise ValueError('prd_document_size_limit')
        for image in prd_images:
            index = len(images) + 1
            vid = 'V' + str(index)
            images[vid] = image.png
            meta['prototypes'].append(_prd_entry(index, image))
    if refreshed:
        return requirement_design._store(cfg['user_id'], meta, images, refreshed=True)
    return requirement_design._store(cfg['user_id'],meta,images)


_DESIGN_FAILURES = frozenset({
    'invalid_sources', 'incomplete_prd_inventory', 'invalid_prd_inventory_source',
    'invalid_rules', 'invalid_operations_rules', 'empty_prd_acceptance_rules',
    'model_timeout', 'model_request_failed', 'invalid_model_response', 'response_too_large',
    'invalid_case', 'invalid_cases', 'invalid_case_plan', 'invalid_steps', 'invalid_item',
    'invalid_expected', 'invalid_precondition', 'invalid_title', 'invalid_points', 'invalid_refs',
    'invalid_point_ids', 'invalid_prd_batch', 'invalid_api_scenario_source', 'duplicate_case',
    'empty_design', 'incomplete_prd_cases', 'prd_audit_incomplete', 'prd_audit_failed',
    'invalid_prd_review_rule', 'invalid_prd_review_case',
})


def design_failure_code(code):
    """Return only known codes and bounded material IDs. Never relay provider text."""
    if not isinstance(code, str):
        return ''
    if code in _DESIGN_FAILURES:
        return code
    match = re.fullmatch(r'prd_inventory_(?:missing|invalid)_([pv])([1-9][0-9]{0,2})', code)
    if match:
        from .requirement_design_model import MAX_SOURCE_PROTOTYPES
        if int(match[2]) <= (100 if match[1] == 'p' else MAX_SOURCE_PROTOTYPES):
            return code
    return ''


def _design_receipt(run, sid, *, embedded_review=False):
    if embedded_review and run['status'] == 'completed' and not requirement_coverage.audit_complete(run.get('result') or {}):
        # Preserve the private draft but do not offer it to automatic writeback.
        return dict(status='design_failed', reason='prd_audit_incomplete', source_id=sid, design_id=run['id'])
    receipt = dict(status='design_' + run['status'], source_id=sid, design_id=run['id'])
    error = run.get('error')
    if run['status'] == 'failed' and isinstance(error, str):
        match = re.fullmatch(r'生成失败（([a-z][a-z0-9_]{2,64})）', error)
        reason = design_failure_code(match[1] if match else error)
        if reason:
            receipt['reason'] = reason
    return receipt


def create_refresh_design(cfg, event, links, refresh_id):
    sid = store_source(cfg, event, links, refreshed=True)
    request = hashlib.sha256(f'material-refresh/{refresh_id}/{sid}'.encode()).hexdigest()[:32]
    try:
        run = requirement_design.start(cfg['user_id'], cfg['username'], sid, request, wait=True)
    except requirement_design.Busy:
        return {'status': 'design_busy', 'source_id': sid}
    return _design_receipt(run, sid, embedded_review=bool(cfg.get('verified_figma_section')))


def design_request(sid, attempt=0, *, embedded_review=False):
    from .requirement_design_model import EMBEDDED_PRD_SKILL_REVISION
    return _request_key(sid, attempt, EMBEDDED_PRD_SKILL_REVISION if embedded_review else None)


def _request_key(sid, attempt, revision, *, prompt_version=None):
    from .requirement_design_model import PROMPT_VERSION
    label = f'development-design/{sid}/{prompt_version or PROMPT_VERSION}'
    if revision:
        label += '/' + revision
    if attempt:
        label += '/retry-' + str(attempt)
    return hashlib.sha256(label.encode()).hexdigest()[:32]


def _embedded_recovery_requests(sid):
    # Version only the recovery algorithm. Successful audits, new designs and
    # ordinary requirements keep their original keys and frozen evidence.
    from .requirement_design_model import EMBEDDED_PRD_SKILL_REVISION
    revision = EMBEDDED_PRD_SKILL_REVISION + '/source-refs-v2'
    return [_request_key(sid, i, revision) for i in range(3)]


def last_design(db, owner, sid, *, embedded_review=None, allow_legacy=True):
    """Prefer current work. Only history and frozen builds may use past request keys."""
    def lookup(requests):
        placeholders = ','.join('?' for _ in requests)
        return db.execute(f"""SELECT * FROM designs WHERE owner=? AND source=? AND request IN ({placeholders})
                              ORDER BY created DESC LIMIT 1""", (owner, sid, *requests)).fetchone()

    variants = (False, True) if embedded_review is None else (embedded_review,)
    # A late result from the old generator must never mask a recovery in
    # progress, failed recovery, or a new draft still awaiting audit.
    row = lookup(_embedded_recovery_requests(sid)) if embedded_review is not False else None
    if row is None:
        row = lookup([design_request(sid, i, embedded_review=variant) for variant in variants for i in range(3)])
    history = row is None and embedded_review is None and allow_legacy
    if history:
        # Keep the last deployed generation ahead of older releases, even if
        # an old retry arrives after a newer audit has already been rejected.
        for version, revisions in (
            ('requirement-design.zh.v22', ('embedded-prd-coverage-review-12',)),
            ('requirement-design.zh.v22', ('embedded-prd-coverage-review-11',)),
            ('requirement-design.zh.v22', ('embedded-prd-coverage-review-10',)),
            ('requirement-design.zh.v22', ('embedded-prd-coverage-review-9',)),
            ('requirement-design.zh.v21', (None, 'embedded-prd-coverage-review-9')),
            ('requirement-design.zh.v20', (None, 'embedded-prd-coverage-review-9')),
            ('requirement-design.zh.v20', ('embedded-prd-coverage-review-8',)),
            ('requirement-design.zh.v19', (None, 'embedded-prd-coverage-review-8')),
        ):
            row = lookup([_request_key(sid, i, revision, prompt_version=version)
                          for revision in revisions for i in range(3)])
            if row is not None:
                break
    if embedded_review is None and row and row['status'] == 'completed':
        # Automatic build lookup must not execute a partial audit or fall back to an
        # older design. The generator still reads the same row to schedule retries.
        result = json.loads(row['result'])
        evidence = result.get('evidence') or {}
        if {'embedded_prd_audit', 'audit_sha256'}.intersection(evidence):
            if (not requirement_coverage.audit_complete(result, previous_snapshot=history)
                    or evidence['embedded_prd_audit'].get('format_issues')
                    or (result.get('checks') or {}).get('draft_complete') is False):
                return None
    return row


def _next_design_request(db, cfg, sid, embedded_review):
    owner = cfg['user_id']
    prior = last_design(db, owner, sid, embedded_review=embedded_review)
    requests = [design_request(sid, i, embedded_review=embedded_review) for i in range(3)]
    allowed = embedded_review and cfg.get('_allow_embedded_algorithm_retry') is True
    origin = cfg.get('_embedded_retry_origin')
    if allowed and (prior is None or not isinstance(origin, tuple) or len(origin) != 2 or origin[0] != sid):
        # The pinned failed design cannot authorize a new or changed source.
        return None
    if prior is None:
        return requests[0]
    request = prior['request']
    interrupted = (embedded_review and prior['status'] == 'completed'
                   and not requirement_coverage.audit_complete(json.loads(prior['result'])))
    if prior['status'] != 'failed' and not interrupted:
        return request

    if embedded_review:
        recovery = _embedded_recovery_requests(sid)
        if request in recovery or allowed:
            if not allowed or origin[1] != prior['id']:
                return request
            # A delayed failure can coexist with a live run or a valid draft.
            # Do not replace either, or present an older success as the latest.
            keys = requests + recovery
            placeholders = ','.join('?' for _ in keys)
            others = db.execute(f"""SELECT status,result FROM designs
                WHERE owner=? AND source=? AND request IN ({placeholders})
                AND request!=? AND status IN ('running','completed')""", (owner, sid, *keys, request))
            if any(row['status'] == 'running' or requirement_coverage.audit_complete(json.loads(row['result']))
                   for row in others):
                return request
            if request not in recovery:
                return recovery[0]
            requests = recovery
    attempt = requests.index(request)
    if attempt < 2 and time.time() - (prior['finished'] or prior['created']) >= (300, 1800)[attempt]:
        return requests[attempt + 1]
    return request


def create_design(cfg, event, link):
    owner = cfg['user_id']
    sid = store_source(cfg,event,link)
    embedded_review = bool(cfg.get('prd_images') or cfg.get('verified_figma_section')) or any(
        requirement_coverage.table_row(text) for text in event['acceptance_criteria'])
    with requirement_design._db() as db:
        request = _next_design_request(db, cfg, sid, embedded_review)
    if request is None:
        return {'status': 'design_inputs_changed'}
    try:
        run = requirement_design.start(owner,cfg['username'],sid,request,wait=True)
    except requirement_design.Busy:
        return {'status':'design_busy'}
    return _design_receipt(run, sid, embedded_review=embedded_review)
