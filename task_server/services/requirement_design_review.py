"""Reconcile version-design audit findings with a reviewer's cited PRD evidence."""
import hashlib
import json
import re
import unicodedata

from . import requirement_coverage


def _finding_id(row):
    key = [row['audit_case'], row['source'], row['subject']]
    return hashlib.sha256(json.dumps(key, ensure_ascii=False).encode()).hexdigest()[:24]


def findings(design):
    cases = {case['id']: case for case in design.get('cases', ())}
    for row in (design.get('coverage') or {}).get('requirements', ()):
        case = cases.get(row.get('audit_case'))
        if case and not row.get('case_ids') and not row.get('requires_correction'):
            yield dict(id=_finding_id(row), case=case['id'], title=case['title'],
                       sources=case.get('source_refs', ()), reason=row['subject'])


def _normalized(value):
    return ''.join(unicodedata.normalize('NFKC', value).split())


def validate_finding(design, source, finding, clause, quote, note):
    if not all(isinstance(value, str) for value in (finding, clause, quote, note)):
        raise ValueError('请填写本版材料的编号、原文和复核说明')
    if not re.fullmatch(r'[a-f0-9]{24}', finding) or not re.fullmatch(r'P[1-9][0-9]*', clause):
        raise ValueError('请选择当前用例引用的文字材料')
    quote, note = quote.strip(), note.strip()
    if not quote or not note or len(quote) > 1000 or len(note) > 500:
        raise ValueError('请填写材料原文和复核说明')
    selected = next((entry for entry in findings(design) if entry['id'] == finding), None)
    if not selected or clause not in selected['sources']:
        raise ValueError('本条审计发现或用例来源已变化，请刷新任务')
    text = next((row['text'] for row in source['clauses'] if row['id'] == clause), '')
    if _normalized(quote) not in _normalized(text):
        raise ValueError('未在所选材料中找到这段原文')
    decision = dict(clause=clause, excerpt=quote, note=note)
    evidence = design.get('evidence') or {}
    if _bound_audit(evidence):
        ref = (evidence.get('source_manifest') or {}).get(clause) or {}
        if (not requirement_coverage.audit_complete(design) or ref.get('kind') != 'clause'
                or ref.get('sha256') != hashlib.sha256(text.strip().encode()).hexdigest()):
            raise ValueError('复核材料或用例已变化，请刷新原任务重新核对')
        decision['binding'] = _binding(evidence, finding, decision)
    return decision


def _bound_audit(evidence):
    audit = evidence.get('embedded_prd_audit') or {}
    return 'audit_sha256' in evidence or audit.get('skill_revision') == requirement_coverage.AUDIT_REVISION


def _binding(evidence, finding, decision):
    fields = [evidence.get('audit_sha256'), finding, decision.get('clause'),
              decision.get('excerpt'), decision.get('note')]
    return hashlib.sha256(json.dumps(fields, ensure_ascii=False).encode()).hexdigest()


def current_decisions(run, receipt):
    review = receipt.get('coverage_review') or {}
    if (not isinstance(review, dict) or not run or review.get('run') != run
            or not isinstance(review.get('findings'), dict)):
        return {}
    return review['findings']


def apply_decisions(design, run, receipt):
    decisions = current_decisions(run, receipt)
    if not decisions:
        return design
    evidence = design.get('evidence') or {}
    bound = _bound_audit(evidence)
    if bound:
        if not requirement_coverage.audit_complete(design):
            return design
        decisions = {key: value for key, value in decisions.items()
                     if isinstance(value, dict) and value.get('binding') == _binding(evidence, key, value)}
    coverage = design['coverage']
    requirements = coverage['requirements']
    retained = [row for row in requirements if not row.get('audit_case')
                or row.get('requires_correction') or _finding_id(row) not in decisions]
    if len(retained) == len(requirements):
        return design
    if bound:
        audit = evidence['embedded_prd_audit']
        remaining = {row['audit_case'] for row in retained if row.get('audit_case')}
        resolved = set(audit['unsupported_cases']) - remaining
        # Only restore the exact pairs originally matched, after all objections
        # about that case have been resolved for this run. New links are forbidden.
        suspended = audit.get('suspended_links', {})
        groups = dict(audit.get('boundary_review', {}))
        gaps = dict(audit.get('boundary_gaps', {}))
        rows = []
        for row in retained:
            rid = row.get('audit_rule')
            accepted = [cid for cid in suspended.get(rid, ()) if cid in resolved]
            # The audit verified the group together. A partial decision
            # must never make an unreviewed counterexample count.
            if rid in groups and not remaining.intersection(groups[rid]):
                accepted = groups.pop(rid)
                gaps.pop(rid, None)
                row = dict(row, subject=row['text'])
            if accepted:
                row = dict(row, case_ids=list(dict.fromkeys(row['case_ids'] + accepted)))
            rows.append(row)
        retained = rows
        audit = dict(audit, unsupported_cases={cid: issues for cid, issues in audit['unsupported_cases'].items()
                                             if cid in remaining},
                     uncovered_rule_ids=[r['audit_rule'] for r in retained if r.get('audit_rule') and not r['case_ids']])
        if 'boundary_review' in audit:
            audit.update(boundary_review=groups, boundary_gaps=gaps)
        evidence = dict(evidence, embedded_prd_audit=audit)
    checks = design['checks']
    partial = (not checks.get('draft_complete') or bool(checks.get('unreferenced_source_ids'))
               or bool(checks.get('uncovered_point_ids')) or any(not row.get('case_ids') for row in retained))
    result = dict(design, coverage=dict(coverage, requirements=retained), checks=dict(checks, partial=partial))
    if bound:
        result['evidence'] = evidence
        evidence['audit_sha256'] = requirement_coverage.audit_fingerprint(result)
    return result


def rule_evidence(design):
    """Read-only rule index for the workbench. Never expose source or objection text."""
    review = (design.get('evidence') or {}).get('scenario_review') or {}
    if review.get('final'):
        cases = {c['id']: c for c in design.get('cases', ())}
        index = []
        for check in review['final']['checks']:
            cid = check['case']
            entry = cases.get(cid, {})
            linked = bool(cid and check['source'] in entry.get('source_refs', ()) and check['quote']
                          and check['quote'] in entry.get('expected', '') and not check['gap'])
            index.append(dict(rule='场景 '+check['id'], source=check['source'], cases=[cid] if linked else [],
                              locations=[], objections=[] if linked else ['uncovered']))
        return index
    audit = (design.get('evidence') or {}).get('embedded_prd_audit')
    if not isinstance(audit, dict):
        return []
    complete = requirement_coverage.audit_complete(design) and not audit.get('missing_rule_count')
    cases = {c['id']: c for c in design.get('cases', ())}
    locations = {}
    for key, ids in ((audit.get('source_review') or {}).get('links') or {}).items():
        if isinstance(ids, list) and re.fullmatch(r'P[1-9]\d*\.[1-9]\d*', key):
            for rid in ids:
                if isinstance(rid, str) and rid.startswith(key.partition('.')[0] + '-'):
                    locations.setdefault(rid, []).append(key)
    rows = []
    for row in (design.get('coverage') or {}).get('requirements', ()):
        rid, source = row.get('audit_rule'), row.get('source')
        if not isinstance(rid, str) or not re.fullmatch(r'[PV][1-9]\d*-[1-9]\d*', rid) or rid.split('-')[0] != source:
            continue
        links, objections = [], []
        if complete:
            links = [cid for cid in row.get('case_ids', ()) if isinstance(cid, str)
                     and re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]{0,63}', cid)
                     and source in cases.get(cid, {}).get('source_refs', ())
                     and cid not in audit.get('unsupported_cases', {})]
            if rid in audit.get('boundary_gaps', {}):
                objections.append('boundary')
            if rid in audit.get('api_evidence_gaps', {}) or rid in audit.get('pending_api_rules', ()):
                objections.append('api')
            if rid in audit.get('suspended_links', {}) or rid in audit.get('boundary_review', {}):
                objections.append('disputed')
            if not links and not objections:
                objections.append('uncovered')
        else:
            objections.append('incomplete')
        rows.append(dict(rule=rid, source=source, cases=links, locations=locations.get(rid, []), objections=objections))
    return rows
