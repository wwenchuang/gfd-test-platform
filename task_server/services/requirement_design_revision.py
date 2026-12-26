"""Recompile source-bound review proposals for explicit workbench design corrections.

A proposal is data only. It cannot provide a verdict, change an owner, publish cases
or complete a workflow node. Generation always audits the currently exported images.
"""
from datetime import datetime, timezone
import hashlib
import json
import re
import time

from . import requirement_coverage as coverage
from . import requirement_design as designs
from . import requirement_design_model as model


def _check(ok):
    if not ok:
        raise ValueError('invalid_prd_revision')


def source_review(source, proposal, manifest):
    """Reconstruct the sentence index. Never trust 'completed' from a proposal."""
    refs = {row['source'] for row in proposal['references']}
    rules = {r['id']: r['source'] for r in proposal['rules']}
    _check(rules and len(rules) == len(proposal['rules']) and all(
        isinstance(r['text'], str) and r['text'].strip() and isinstance(r['id'], str) and r['id']
        for r in proposal['rules']))
    _check(refs.isdisjoint(rules.values()) and refs | set(rules.values()) == set(manifest))
    pictures = [p for p in source['prototypes'] if p.get('kind') == 'prd_image']
    rows, lines = coverage.prd_review_text(source['clauses'], source['title'], len(pictures), prd_images=pictures)
    units = {row['id']+'.'+str(i): text for row in rows if row['id'] not in refs
             for i, text in enumerate(coverage.source_units(row['text']), 1)}
    index = proposal['source_review']
    links, added, decisions = index['links'], index['added'], index.get('decisions', {})
    _check(links.keys() == units.keys() and isinstance(added, list) and set(added) <= rules.keys())
    for key, ids in links.items():
        if ids == 'context':
            note = decisions.get(key, {})
            _check(note.get('excerpt') == units[key] and str(note.get('reason', '')).strip()
                   and note.get('sources') and set(note['sources']) <= set(manifest))
        else:
            _check(isinstance(ids, list) and ids and all(rules.get(rid) == key.split('.')[0] for rid in ids))
    return dict(checked=len(units), completed=True, links=links, decisions=decisions, pending=[],
                document_lines=lines, added=added)


def _load(owner, source, rid):
    """Only a live repair request for this owner and command may consume the private proposal."""
    if source.get('material_scope') != 'refreshed' or not source.get('requirement_ref'):
        return None
    folder = designs._root() / 'design-revisions'
    if not folder.is_dir() or folder.is_symlink():
        return None
    with designs._db() as db:
        rows = db.execute("""SELECT c.id,c.result,d.request FROM requirement_commands c JOIN designs d
            ON d.owner=c.owner WHERE d.id=? AND d.owner=? AND d.source=? AND d.status='running'
            AND c.intent='design_cases' AND c.story=?""",
            (rid, owner, source['id'], source['requirement_ref']['requirement_id']))
        for command, raw, request in rows:
            receipt = json.loads(raw)
            refresh = receipt.get('material_refresh') or {}
            if not (refresh.get('repair_draft') and receipt.get('design_only_recovery')
                    and not receipt.get('agiletc_url') and not refresh.get('focus')
                    and re.fullmatch('[0-9a-f]{64}', command)):
                continue
            key = 'material-refresh/' + refresh['id'] + '/' + source['id']
            path = folder / (command + '.json')
            if hashlib.sha256(key.encode()).hexdigest()[:32] != request or not path.is_file():
                continue
            _check(not path.is_symlink() and path.stat().st_size <= 4*1024*1024)
            proposal = json.loads(path.read_bytes())
            _check(proposal['command'] == command and proposal['version'] == receipt['selection']['planning_version_id'])
            row = db.execute("""SELECT source,result FROM designs WHERE id=? AND owner=? AND status='completed'
                                AND error IS NULL""", (proposal['parent'], owner)).fetchone()
            _check(row is not None)
            who, old = designs._source(db, owner, row[0])
            _check(who == owner and old['requirement_ref'] == source['requirement_ref'])
            original = json.loads(row[1])
            evidence = original['evidence']
            _check(evidence['audit_sha256'] == coverage.audit_fingerprint(original) == proposal['parent_digest'])
            _check(proposal['references'] == original['coverage'].get('references', []))
            inventory = {r['audit_rule']:r['source'] for r in original['coverage']['requirements'] if r.get('audit_rule')}
            _check(len(inventory) == evidence['embedded_prd_audit']['rule_count'])
            _check(inventory.items() <= {(r['id'], r['source']) for r in proposal['rules']})
            proposal['changed'] = _changed_frames(old, source)
            proposal['original'] = evidence
            return proposal


def refresh_frames(proposal, content, changed):
    """Replace independent visual examples. Mixed assertions need full regeneration."""
    draft = proposal['draft']
    affected = {p['id'] for p in draft['points'] if set(p['refs']).intersection(changed)}
    old_rules = {r['id'] for r in proposal['rules'] if r['source'] in changed}
    if (not affected or old_rules.intersection(proposal['source_review']['added'])
            or any(set(p['refs']) - changed.keys() for p in draft['points'] if p['id'] in affected)
            or any(r['source'] in changed for r in proposal['references'])):
        return None
    kept = []
    for case in draft['cases']:
        if affected.isdisjoint(case['point_ids']):
            kept.append(case)
        elif (not set(case['point_ids']) <= affected or case.get('api_scenarios')
              or (case.get('plan') or {}).get('kind') == 'api'):
            return None
    if not kept:
        return None
    document = json.loads(content[0]['text'])
    brief = dict(document, clauses=[], comparison_text=model._comparison_text(document, changed))
    selected = [dict(type='text', text=model._json(brief))]
    for label, image in zip(content[1::2], content[2::2]):
        if json.loads(label['text'])['id'] in changed:
            selected.extend((label, image))
    engine = model.dashscope_vl_model()
    rules, optional = model._inventory_embedded_prd(engine, selected, changed)
    # A previously active source cannot silently become decorative.
    _check(not optional and {r['source'] for r in rules} == changed.keys())
    base = dict(points=[p for p in draft['points'] if p['id'] not in affected],
                cases=kept, questions=draft['questions'])
    missing = dict(uncovered_rule_ids=[r['id'] for r in rules], unsupported_cases={})
    revised = model._repair_embedded_prd(base, rules, missing, engine, source_content=content,
                                         criteria=document.get('confirmed_criteria', ()))
    # Keep the next targeted repair's ID namespace free.
    for p in revised['points'][len(base['points']):]:
        p['id'] = 'Frame' + p['id']
    for c in revised['cases'][len(kept):]:
        c.update(id='Frame'+c['id'], point_ids=['Frame'+pid for pid in c['point_ids']])
    unchanged = [r for r in proposal['rules'] if r['id'] not in old_rules]
    return dict(proposal, draft=revised, rules=unchanged + rules, revised_frames=list(changed))


def _changed_frames(old, source):
    keys = ('title','app','version','requirement_ref','clauses','confirmed_source_ids','prd_file_sha256','design_target')
    if any(old.get(k) != source.get(k) for k in keys):
        return set()
    if len(old['prototypes']) != len(source['prototypes']):
        return set()
    changed = set()
    for before, now in zip(old['prototypes'], source['prototypes']):
        if before == now:
            continue
        if (now.get('kind') == 'prd_image' or before != dict(now, sha256=before['sha256'])):
            return set()
        changed.add(now['id'])
    return changed


def generate(owner, source, rid, directory):
    proposal = _load(owner, source, rid)
    if proposal is None:
        return model.generate(source, directory)
    content, manifest, digest = model._input(source, directory)
    evidence = proposal.pop('original')
    changed = proposal.pop('changed')
    if digest != evidence['input_sha256'] or manifest != evidence['source_manifest']:
        previous = evidence['source_manifest']
        if not changed or manifest.keys() != previous.keys() or changed != {
                k for k, value in manifest.items() if value != previous[k]}:
            return model.generate(source, directory)
        proposal = refresh_frames(proposal, content, {k:v for k,v in manifest.items() if k in changed})
        if proposal is None:
            return model.generate(source, directory)
    return compile_review(source, proposal, content, manifest, digest)


def compile_review(source, proposal, content, manifest, digest):
    started, clock = datetime.now(timezone.utc).isoformat(), time.monotonic()
    images = {k:v['sha256'] for k,v in manifest.items() if v['kind'] == 'prototype'}
    engine = model.dashscope_vl_model() if images else model.dashscope_text_model()
    desktop = source.get('design_target') == 'desktop_client'
    if desktop:
        _check(json.loads(content[0]['text']).get('design_target') == source['design_target'])
    index = source_review(source, proposal, manifest)
    rules, draft, refs = proposal['rules'], proposal['draft'], proposal['references']
    optional = {r['source'] for r in refs}
    rows = [row for row in coverage.inventory(source) if row['source'] not in optional]

    def compile_draft(candidate):
        result = model._compile_design(candidate, source, manifest, rows)
        coverage.expand_loading_pages(result, source, rows)
        for note in source.get('design_evidence_notes', []):
            if note not in result['questions']:
                result['questions'].append(note)
        model._attach_prd_references(result, refs)
        _check(not any(c.get('api_outcome_gaps') for c in result['cases']))
        return result

    # The repair proposal cannot certify its own read coverage. Use the same
    # validated sources and independent case links for both mobile and desktop.
    reads = {c['id'] for c in source['clauses'] if model._business_read(c['text'])}
    if desktop:
        targets = {r['id']: r['source'] for r in rules if r['source'] in reads and model._business_read(r['text'])}
    else:
        from .requirement_mobile_retry import read_obligations
        targets = read_obligations(source, rules, reads)
    api_review = dict(reads=reads, targets=targets, unbound=set())
    result = compile_draft(draft)
    from .requirement_design_progress import note
    note('checking')
    audit = model._audit_embedded_prd(result, rules, engine, content, recover_rows=not desktop)
    repairs = []
    if audit['completed'] and (audit['uncovered_rule_ids'] or audit['unsupported_cases']):
        try:
            criteria = json.loads(content[0]['text']).get('confirmed_criteria', ())
            note('repairing')
            revised = model._repair_embedded_prd(draft, rules, audit, engine, criteria=criteria,
                                                 source_content=content, recovery=repairs if not desktop else None)
            if revised == draft:
                raise ValueError('empty_repair')
            candidate = compile_draft(revised)
            model._check_repair_duplicates(result, candidate)
            note('rechecking')
            fresh = model._audit_embedded_prd(candidate, rules, engine, content,
                                              unresolved=audit['unsupported_cases'], recover_rows=not desktop)
            verdict = model._repair_verdict(fresh, model._design_coverage_gaps(result, api_review=api_review),
                                             model._design_coverage_gaps(candidate, api_review=api_review))
            if fresh['completed'] and not verdict['accepted']:
                verdict['candidate'] = dict(case_count=len(candidate['cases']),
                                            uncovered_rule_ids=fresh['uncovered_rule_ids'],
                                            contested_case_ids=sorted(fresh['unsupported_cases']))
            repairs.append(dict(reason='PRD 覆盖缺口定向补写', request_id=fresh.get('request_id'), **verdict))
            if verdict['accepted']:
                result, audit = candidate, fresh
        except (KeyError, ValueError, RuntimeError, TimeoutError, OSError) as error:
            code = str(error) if isinstance(error, ValueError) and str(error) in {
                'duplicate_case', 'empty_repair', 'invalid_api_repair', 'model_call_budget'
            } else type(error).__name__
            repairs.append(dict(reason='补写未通过校验，保留原审计异议', accepted=False, error_code=code))
    model._record_api_gaps(result, api_review, audit=audit)
    result['evidence'] = dict(requested_model=engine, model='', request_id=audit.get('request_id',''),
        response_id='', usage={}, started_at=started, completed_at=datetime.now(timezone.utc).isoformat(),
        elapsed_ms=round((time.monotonic()-clock)*1000), input_sha256=digest, source_manifest=manifest,
        prototype_sha256=images, prompt_version=model.PROMPT_VERSION, repairs=repairs,
        revision=dict(revised_frames=proposal.get('revised_frames', []),
                      parent=proposal['parent'], original_audit_sha256=proposal['parent_digest'], rules=rules,
                      proposal_sha256=hashlib.sha256(model._json(proposal).encode()).hexdigest()),
        embedded_prd_audit=dict(audit, source_review=index, rule_count=len(rules),
                                skill_revision=model.EMBEDDED_PRD_SKILL_REVISION))
    result['evidence']['audit_sha256'] = coverage.audit_fingerprint(result)
    if not coverage.audit_complete(result):
        result['checks']['partial'] = True
    return result
