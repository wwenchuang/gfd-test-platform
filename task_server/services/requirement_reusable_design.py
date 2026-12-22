"""Prepare a targeted continuation. This module cannot grant audit credit or run a model."""

from collections import defaultdict
from copy import deepcopy
import hashlib
import re

from . import requirement_coverage as coverage
from . import requirement_design_model as model
from . import requirement_mobile_retry as retry
from . import requirement_source_retry as sources


def _require(ok):
    if not ok:
        raise ValueError('invalid_reusable_design')


def _digest(obj):
    return hashlib.sha256(model._json(obj).encode()).hexdigest()


def _unique(rows):
    index = {r['id']: r for r in rows}
    _require(len(index) == len(rows))
    return index


def _bound(case, points, scope, *, recheck_refs=None):
    """Check manual-only content, exact citations and explicit, positional API origins."""
    linked = [points[p] for p in model._references(case, 'point_ids', points)]
    refs = {ref for p in linked for ref in p['refs']}
    if recheck_refs is None:
        ids = model._references(case, '_candidate_rules', scope)
        _require(refs == {scope[k] for k in ids})
    else:
        # Only old, unlinked checks can be queued for a fresh reading. Validate
        # their points against their exact sources, never guess a rule from a P/V id.
        _require(case['_candidate_rules'] == [] and refs and refs == recheck_refs
                 and refs <= set(scope.values()))
        ids = []
    plan = case['plan']
    _require(plan['kind'] == 'manual' and set(plan) == {'kind','platforms','prerequisites','evidence'})
    model._references(plan, 'platforms', {'android','ios','service'})
    # Preserve literal product states such as “待确认” while declining unresolved claims.
    status = re.sub(r'[“「【‘][^”」】’]*[”」】’]', '', case['expected'])
    _require(not coverage.placeholder_expected(case)
             and not re.search('待确认|待补充|尚未明确|待定', status)
             and not coverage.placeholder_expected({'expected':plan['evidence']}))
    _require(set(case) <= {'id','point_ids','title','precondition','steps','expected','plan',
                          'api_scenarios','_api_rule_ids','_candidate_rules'})
    check = model._validated_draft(dict(points=linked, cases=[case], questions=[]), refs)
    valid = check['cases'][0]
    _require(not valid.get('api_outcome_gaps') and all(valid.get(k)==v for k,v in case.items()
                                                       if not k.startswith('_')))
    _require(check['points'] == linked)
    origins = case.get('_api_rule_ids', [])
    items = case.get('api_scenarios', [])
    _require(isinstance(origins,list) and len(origins)==len(items))
    claims = {}
    for item, key in zip(items, origins):
        _require(key in (ids if recheck_refs is None else scope)
                 and scope[key] == item['source_ref'] and scope[key].startswith('P'))
        name = model._json(item)
        _require(name not in claims or claims[name] == key)
        claims[name] = key
    return ids, claims


def _assertion(case):
    return _digest([case.get('precondition'),case.get('steps'),case.get('expected'),
                    case.get('api_scenarios',[])])


def _branch(case, points):
    """A previously duplicated assertion needs a distinct check, not a new evidence label."""
    sources = frozenset(ref for pid in case['point_ids'] for ref in points[pid]['refs'])
    return sources, frozenset(case['plan']['platforms']), _assertion(case)


def prepare(source, original_rules, previous, input_hash, *, rules=None, source_review=None):
    """Restore the frozen result, then return input drafts and *work*, never coverage.

    The inventory may grow after source review. The old audit matrix is only a
    routing index. This function never copies coverage, executions or assertions
    of completion into the draft. Always audit the entire resulting inventory.
    """
    refs = retry.restore(source, original_rules, previous, input_hash)
    audit = previous['evidence']['embedded_prd_audit']
    rules = original_rules if rules is None else rules
    review = audit['source_review'] if source_review is None else source_review
    sources._snapshot(source, rules, review, refs)
    by_id = _unique(rules)
    original = _unique(original_rules)
    _require(all(by_id.get(k)==v for k,v in original.items())
             and by_id.keys()-original.keys() <= set(review['added']))
    scope = {key:row['source'] for key,row in by_id.items()}
    reads = {c['id'] for c in source['clauses'] if model._business_read(c['text'])}
    targets = {k:r['source'] for k,r in by_id.items()
               if r['source'] in reads and model._business_read(r['text'])}
    claims = {}
    api = dict(reads=reads,targets=targets,unbound=set(),claims=claims)
    cases = _unique(previous['cases'])
    points = _unique(previous['points'])
    rows = previous['coverage']['requirements']
    matrix = {r['audit_rule']:r['case_ids'] for r in rows if r.get('audit_rule')}
    objections = audit['unsupported_cases']
    _require(set(objections) <= cases.keys() and matrix.keys()==original.keys())
    links, disputed = defaultdict(list), defaultdict(list)
    for mapping, index in [(matrix,links),(audit.get('suspended_links',{}),disputed),
                           (audit.get('boundary_review',{}),disputed)]:
        for key, values in mapping.items():
            _require(key in original and isinstance(values,list) and set(values)<=cases.keys())
            for cid in values:
                index[cid].append(key)
    missing = set(audit['uncovered_rule_ids']) | {k for k,v in matrix.items() if not v}
    for name in ('boundary_gaps','pending_api_rules','api_evidence_gaps'):
        missing.update(audit.get(name,()))
    _require(missing <= original.keys())
    gaps = {row[k] for row in rows for k in ('audit_case','api_case') if row.get(k)}
    _require(gaps<=cases.keys())
    complete = ((audit.get('completed') is True or audit.get('rule_review_completed') is True)
                and audit.get('missing_rule_count')==0)
    pending_sources = list(review['pending']) + list(review.get('deferred', {}))
    pending_refs = {key.partition('.')[0] for key in pending_sources}
    located = {rid for group in review['links'].values() if isinstance(group,list) for rid in group}
    questions = list(previous['questions'])
    for issue in audit.get('format_issues',[]):
        if issue not in questions:
            questions.append(issue)
    draft = dict(points=[], cases=[], questions=questions)
    used_points, retained, kept, redo, needed = set(), [], set(), [], set(missing)
    recheck = []
    from .requirement_focused_retry import impossible_display
    confirmations = previous['evidence'].get('confirmed_design') or []
    originals = {r['id']:r['text'] for r in source['clauses']}
    for cid, case in cases.items():
        ids = links[cid]
        reasons = []
        issue = impossible_display(case, confirmations, originals)
        if issue:
            reasons.append('confirmed_limit_conflict')
        if not complete:
            reasons.append('unverified_review')
        if cid in objections or cid in gaps or disputed[cid]:
            reasons.append('disputed')
        cited = set(case['source_refs'])
        # A well-formed second branch may simply have been left out of a
        # complete review. Do not regenerate all the rules in its paragraph.
        awaiting = not ids and not reasons and not cited.intersection(pending_refs)
        if (not ids and not awaiting) or missing.intersection(ids):
            reasons.append('unverified_links')
        if not awaiting and ({scope[k] for k in ids} != cited
                             or any(scope[k] in pending_refs and k not in located for k in ids)):
            reasons.append('unverified_material')
        selected = []
        item = {k:deepcopy(case[k]) for k in ('id','title','precondition','steps','expected','plan',
                                               'point_ids','api_scenarios') if k in case}
        item['_candidate_rules'] = list(ids)
        # A P-number, a previous hint or even a unique possible rule is not an API origin.
        # Only explicit IDs in the fingerprinted audit can survive a round trip.
        if item.get('api_scenarios'):
            item['_api_rule_ids'] = deepcopy(audit.get('api_rule_ids',{}).get(cid,[]))
            if not item['_api_rule_ids']:
                reasons.append('missing_api_rule_ids')
        if case.get('api_outcome_gaps') or case.get('review_note') or case.get('unexpected_navigation'):
            reasons.append('pending_evidence')
        try:
            selected = [points[p] for p in case['point_ids']]
            _, confirmed = _bound(item, points, scope, recheck_refs=cited if awaiting else None)
            if awaiting:
                _require(set(confirmed.values()) <= original.keys())
        except (KeyError, TypeError, ValueError):
            reasons.append('invalid_manual_check')
        if reasons:
            # A hard objection may have been removed from all effective links.
            # Include each plausible rule for unattributed sources, never pick one.
            affected = set(ids) | set(disputed[cid])
            unknown = (cited | {ref for p in selected for ref in p['refs']}) - {scope[k] for k in affected}
            affected.update(k for k,ref in scope.items() if ref in unknown)
            affected.update(k for k in missing if scope[k] in cited)
            needed.update(affected)
            redo.append(dict(id=cid,rule_ids=[k for k in scope if k in affected],
                             reasons=reasons,objections=objections.get(cid,[])+([issue] if issue else []),case=item,
                             source_refs=list(case['source_refs'])))
            continue
        for p in selected:
            if p['id'] not in used_points:
                draft['points'].append(p)
                used_points.add(p['id'])
        draft['cases'].append(item)
        if awaiting:
            recheck.append(cid)
            continue  # No inherited links, API credit, or relief from missing obligations.
        retained.append(cid)
        kept.update(ids)
        for text,rid in confirmed.items():
            claims[(cid,text)] = {rid}
    needed.update(by_id.keys()-kept)
    api_ids = {r for ids in claims.values() for r in ids}
    needed.update(targets.keys()-api_ids)
    receipt = dict(retained_case_ids=retained,recheck_case_ids=recheck,redo_cases=redo,
                   rule_ids=[k for k in scope if k in needed],
                   uncovered_rule_ids=[k for k in scope if k in missing],
                   added_rule_ids=[k for k in scope if k not in original],
                   unsupported_cases=objections,questions=questions,format_issues=audit.get('format_issues',[]),
                   pending_sources=pending_sources,source_issues=review.get('issues',{}),
                   suspended_links=audit.get('suspended_links',{}),boundary_gaps=audit.get('boundary_gaps',{}),
                   api_evidence_gaps=audit.get('api_evidence_gaps',{}),
                   pending_scope=[row for row in rows if not row.get('audit_rule') and not row['case_ids']],
                   draft_sha256=_digest(draft),prior_audit_sha256=previous['evidence']['audit_sha256'])
    return deepcopy(dict(combined=draft, rules=[by_id[k] for k in receipt['rule_ids']],
                         api_review=api, receipt=receipt))


def _scenario(case, points):
    """Match the operation, outcome, sources and evidence, independent of labels."""
    plan = case['plan']
    point_evidence = sorted((sorted(points[p]['refs']), points[p]['expected']) for p in case['point_ids'])
    return _digest([_assertion(case), dict(plan, platforms=sorted(plan['platforms'])),
                    point_evidence, case.get('_api_rule_ids', [])])


def compact_replacements(prepared, combined):
    """Keep every original branch. Fold only exact repeats among validated additions."""
    original = prepared['combined']
    old = _unique(original['cases'])
    points = _unique(combined['points'])
    scope = {r['id']: r['source'] for r in prepared['rules']}
    rejected = {_assertion(r['case']) for r in prepared['receipt']['redo_cases'] if r['objections']}
    seen = {_scenario(c, points): c for c in old.values()}
    retry = set(prepared['receipt'].get('retry_duplicate_rules', ()))
    branches = {_branch(c, points): c for c in old.values()} if retry else {}
    retained, duplicates, dropped = [], [], set()
    for case in _unique(combined['cases']).values():
        if case['id'] in old:
            retained.append(case)
            continue
        ids, _ = _bound(case, points, scope)
        key = _scenario(case, points)
        if retry.intersection(ids) and _assertion(case) not in rejected:
            original_case = branches.get(_branch(case, points))
            if original_case is not None:
                duplicates.append(dict(id=case['id'], kept=original_case['id'], rule_ids=ids))
                dropped.update(case['point_ids'])
                continue
        if key not in seen or _assertion(case) in rejected:
            row = deepcopy(case)
            seen[key] = row
            retained.append(row)
            continue
        winner = seen[key]
        if winner['id'] not in old:
            # Fresh citations are search hints only. Never transfer them to
            # retained or pending checks to manufacture a rewrite.
            winner['_candidate_rules'] = list(dict.fromkeys(winner['_candidate_rules'] + ids))
        duplicates.append(dict(id=case['id'], kept=winner['id'], rule_ids=ids))
        dropped.update(case['point_ids'])
    dropped.difference_update(pid for case in retained for pid in case['point_ids'])
    dropped.difference_update(p['id'] for p in original['points'])
    return dict(combined, cases=retained, points=[p for p in points.values() if p['id'] not in dropped]), duplicates


def verify_replacements(prepared, combined):
    """Validate new checks *before* renumbering or stripping their local citations.

    A complete receipt permits a new audit only. No old links count toward it.
    """
    original = prepared['combined']
    receipt = prepared['receipt']
    _require(receipt['draft_sha256']==_digest(original))
    cases, points = _unique(combined['cases']), _unique(combined['points'])
    old = _unique(original['cases'])
    _require(all(cases.get(k)==v for k,v in old.items())
             and all(points.get(p['id'])==p for p in original['points'])
             and set(original['questions'])<=set(combined['questions']))
    scope = {row['id']:row['source'] for row in prepared['rules']}
    _require(list(scope)==receipt['rule_ids'])
    rejected = defaultdict(set)
    for row in receipt['redo_cases']:
        if row['objections']:
            rejected[_assertion(row['case'])].add(row['id'])
    previous = {_scenario(c, points) for c in old.values()}
    retry = set(receipt.get('retry_duplicate_rules', ()))
    branches = {_branch(c, points) for c in old.values()} if retry else set()
    repeated, seen, origins = set(), set(), set()
    for cid, case in cases.items():
        if cid in old:
            continue
        ids, bound = _bound(case,points,scope)
        signature = _assertion(case)
        if signature in rejected:
            repeated.update(rejected[signature])
            continue
        if (_scenario(case, points) in previous or
                (retry.intersection(ids) and _branch(case, points) in branches)):
            continue
        seen.update(ids)
        origins.update(bound.values())
    missing = scope.keys()-seen | (scope.keys() & prepared['api_review']['targets'].keys())-origins
    unresolved = [r['id'] for r in receipt['redo_cases']
                  if r['id'] in repeated or not r['rule_ids'] or missing.intersection(r['rule_ids'])]
    return dict(complete=not missing and not unresolved, unresolved_case_ids=unresolved,
                missing_rule_ids=[k for k in scope if k in missing],
                rewritten_rule_ids=[k for k in scope if k not in missing])
