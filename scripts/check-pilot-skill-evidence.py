#!/usr/bin/env python3
"""只读核对同一材料的多次测试设计。输入文件请放在受限目录。

--snapshot 接受工作台 GET /api/platform/requirement-design?source_id=… 的完整 JSON。
应从隔离评估库取得同一材料的全部试验。保留失败记录，每次生成使用不同请求号。
不提供 --rules 时只盘点材料和可比回执。评审人需对照原始材料独立冻结规则和可接受的完整表述。
--rules 格式示例（示意数据）
{"approved":true,"source_id":"材料原编号","prompt_version":"requirement-design.zh.v22",
 "model":"实际返回的模型名","rules":[{"refs":["P1","V1"],"examples":[
 {"precondition":"预览页已打开","steps":["点关闭"],"expected":"回到列表"}]}]}
同一规则的同义表述放入 examples，条件或预期不同的分支分列。逐项全文比对，不推测语义。
若规则限定执行方式或平台，可为该条规则另加 kind 和 platforms，例如 "kind":"ui","platforms":["ios"]。
输出按原文件顺序，rule_hits 为每条规则命中轮数，case_rows 为各规则命中的用例行号（从 1 开始）。
空数组表示没有匹配，需要人工复核。原始文字、模型名、账号和业务编号均不输出。
退出码 0 仅表明声明为平台导出的文件满足离线对照，1 表示待核实、模拟或存在缺口，2 表示输入无效。
本工具不联网。不能认证文件来源、评审人身份、图片原件或真机结果。
"""
import argparse
from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import re
import sys


if __name__ == '__main__':
    os.environ['MIDSCENE_ENV_FILE'] = ''
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from task_server.services import requirement_coverage as coverage
from task_server.services import requirement_design, requirement_design_model as model


def require(condition):
    if not condition:
        raise ValueError('invalid_evidence')


def text(value):
    require(isinstance(value, str) and value.strip())
    return value.strip()


def rows(values):
    require(isinstance(values, list) and values)
    return values


def fingerprint(source):
    """Mirror model._input using the exported image digests. No image files are opened."""
    meta = dict(source)
    require(meta.pop('id') == requirement_design._source_id(meta))
    snapshot = {key: text(source[key]) for key in ('app', 'title', 'version')}
    manifest, images = {}, {}
    clauses, prototypes = [], []
    embedded = source.get('material_scope') == 'refreshed'
    for clause in rows(source['clauses']):
        ref, body = clause['id'], text(clause['text'])
        require(re.fullmatch(r'P[1-9]\d*', ref) and ref not in manifest)
        clauses.append(dict(id=ref, text=body))
        manifest[ref] = dict(kind='clause', sha256=hashlib.sha256(body.encode()).hexdigest())
        embedded |= coverage.table_row(body)
    for image in source['prototypes']:
        ref, digest = image['id'], image['sha256']
        require(re.fullmatch(r'V[1-9]\d*', ref) and ref not in manifest and re.fullmatch('[0-9a-f]{64}', digest))
        label = dict(id=ref, caption=image.get('caption', '').strip(), sha256=digest)
        if image.get('kind') == 'prd_image':
            label['kind'] = 'prd_image'
            embedded = True
        prototypes.append(label)
        manifest[ref] = dict(kind='prototype', sha256=digest)
        images[ref] = digest
    snapshot.update(clauses=clauses, prototypes=prototypes)
    return dict(source_manifest=manifest, prototype_sha256=images,
                input_sha256=hashlib.sha256(model._json(snapshot).encode()).hexdigest()), embedded


def scenario(case):
    return text(case['precondition']), tuple(map(text, rows(case['steps']))), text(case['expected'])


def approved_rules(guide, source_id, manifest):
    if guide is None:
        return []
    require(set(guide) == {'approved', 'source_id', 'prompt_version', 'model', 'rules'})
    require(guide['approved'] is True and guide['source_id'] == source_id)
    text(guide['prompt_version'])
    text(guide['model'])
    rules, used = [], set()
    for rule in rows(guide['rules']):
        require(set(rule) <= {'refs', 'examples', 'kind', 'platforms'})
        refs = frozenset(rows(rule['refs']))
        require(len(refs) == len(rule['refs']) and refs <= manifest.keys())
        kind = rule.get('kind')
        require('kind' not in rule or kind in {'api', 'manual', 'ui'})
        platforms = frozenset(rows(rule['platforms'])) if 'platforms' in rule else frozenset()
        require(platforms <= {'android', 'ios', 'web', 'service'})
        examples = set()
        for example in rows(rule['examples']):
            require(set(example) == {'precondition', 'steps', 'expected'} and not coverage.placeholder_expected(example))
            value = scenario(example)
            # Different references alone do not create a new business assertion.
            key = (kind, platforms, value)
            require(key not in used)
            used.add(key)
            examples.add(value)
        rules.append((refs, kind, platforms, examples))
    return rules


def case_matches(result, rules, manifest):
    points = {point['id']: frozenset(rows(point['refs'])) for point in result['points']}
    require(len(points) == len(result['points']) and all(refs <= manifest.keys() for refs in points.values()))
    matches = [[] for _ in rules]
    for index, case in enumerate(result['cases'], 1):
        # Exclude deterministic expansions and imported historical smoke cases.
        if case.get('review_note') or case.get('rule_instance') or case.get('prior_navigation_batches'):
            continue
        refs = frozenset(ref for pid in rows(case['point_ids']) for ref in points[pid])
        if sorted(refs) != sorted(rows(case['source_refs'])):
            continue
        observed = scenario(case)
        plan = case.get('plan', {})
        for found, (required, kind, platforms, examples) in zip(matches, rules):
            if (required <= refs and observed in examples and (not kind or kind == plan.get('kind'))
                    and platforms <= set(plan.get('platforms', []))):
                found.append(index)
    return matches


def evaluate(snapshot, guide, minimum=3):
    require(minimum >= 2 and snapshot.get('ok', True) is True and isinstance(snapshot['runs'], list))
    source = snapshot['source']
    expected, embedded = fingerprint(source)
    rules = approved_rules(guide, source['id'], expected['source_manifest'])
    report = dict(clauses=len(source['clauses']), images=len(source['prototypes']), minimum=minimum,
                  independent=0, runs=[], rule_hits=[0] * len(rules), stable_rules=0)
    seen, baseline = set(), None
    for run in snapshot['runs']:
        row = dict(status='not_completed')
        report['runs'].append(row)
        if run.get('status') != 'completed':
            continue
        try:
            result = run['result']
            evidence = result['evidence']
            row['status'] = 'source_mismatch'
            require(all(evidence.get(k) == v for k, v in expected.items()))
            row['status'] = 'invalid_receipt'
            require(re.fullmatch('[0-9a-f]{32}', run['id']))
            receipts = {('run', run['id']), ('request', text(evidence['request_id'])),
                        ('response', text(evidence['response_id']))}
            revision = None
            audit = evidence.get('embedded_prd_audit')
            if embedded or 'embedded_prd_audit' in evidence:
                row['status'] = 'incomplete_audit'
                require(coverage.audit_complete(result))
                revision = text(audit['skill_revision'])
                receipts.add(('request', text(audit['request_id'])))
                require(len(receipts) == 4)
                if revision in ('embedded-prd-coverage-review-10', coverage.AUDIT_REVISION):
                    review = audit['source_review']
                    units = {f"{clause['id']}.{n}": unit for clause in source['clauses']
                             for n, unit in enumerate(coverage.source_units(clause['text']), 1)}
                    require(units.keys() == review['links'].keys())
                    require(all(units[key].endswith(('：', ':')) for key, ids in review['links'].items()
                                if ids == 'context'))
                    if 'request_id' in review:
                        receipts.add(('request', text(review['request_id'])))
                        require(len(receipts) == 5)
                require(not any(audit.get(key) for key in (
                    'missing_rule_count', 'uncovered_rule_ids', 'unsupported_cases')))
            row['status'] = 'different_series'
            series = (text(evidence['prompt_version']), text(evidence['model']), text(evidence['requested_model']),
                      revision, evidence.get('delivery_references', []))
            require(guide is None or series[:2] == (guide['prompt_version'], guide['model']))
            require(baseline is None or series == baseline)
            row['status'] = 'duplicate_receipt'
            require(not receipts.intersection(seen))
            row['status'] = 'invalid_design'
            matches = case_matches(result, rules, expected['source_manifest'])
            # Design coverage is independent of automation eligibility and device readiness.
            gaps = [gap for gap in coverage.review_gaps(result)
                    if gap['code'] not in {'case_not_automated', 'script_not_ready', 'platform_not_ready'}]
            baseline = series
            seen.update(receipts)
            report['independent'] += 1
            row.update(case_rows=matches, design_gaps=len(gaps))
            for index, hits in enumerate(matches):
                if hits:
                    report['rule_hits'][index] += 1
            row['status'] = 'gaps' if gaps or not all(matches) else 'matched' if guide else 'inventory'
        except (KeyError, AttributeError, TypeError, ValueError):
            # Keep a rejected or interrupted round in the denominator, without leaking its content.
            continue
    if guide is None:
        status = 'inventory'
    elif report['independent'] < minimum or report['independent'] != len(snapshot['runs']):
        status = 'blocked'
    else:
        report['stable_rules'] = report['rule_hits'].count(report['independent'])
        status = 'matched' if all(row['status'] == 'matched' for row in report['runs']) else 'gaps'
    return dict(report, status=status)


def unique(pairs):
    require(len(pairs) == len(dict(pairs)))
    return dict(pairs)


def load(path):
    require(path.is_file())
    with path.open(encoding='utf-8') as stream:
        return json.load(stream, object_pairs_hook=unique, parse_constant=lambda _: require(False))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
                                     allow_abbrev=False)
    parser.add_argument('--snapshot', required=True, type=Path)
    parser.add_argument('--rules', type=Path)
    parser.add_argument('--minimum', type=int, default=3)
    parser.add_argument('--origin', choices=('export', 'simulation', 'unverified'), default='unverified')
    try:
        flags = [item.split('=', 1)[0] for item in sys.argv[1:] if item.startswith('--')]
        require(len(flags) == len(set(flags)))
        with redirect_stderr(StringIO()):
            args = parser.parse_args()
        with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            snapshot = load(args.snapshot)
            if args.origin == 'export':
                require(snapshot.get('ok') is True)
            report = evaluate(snapshot, load(args.rules) if args.rules else None, args.minimum)
    except SystemExit as exc:
        if exc.code == 0:
            return 0
    except (OSError, AttributeError, KeyError, ValueError, TypeError, RecursionError):
        pass
    else:
        print(json.dumps(dict(report, origin=args.origin, offline_only=True)))
        return 0 if args.origin == 'export' and report['status'] == 'matched' else 1
    print('{"status":"invalid_input"}')
    return 2


if __name__ == '__main__':
    raise SystemExit(main())
