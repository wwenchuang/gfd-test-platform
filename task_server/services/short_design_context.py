"""Scoped, read-only sources for risk discovery. No historical facts become acceptance rules."""
import re
import unicodedata

from . import delivery_knowledge as library
from .requirement_design import _material_bucket, authorized

TITLE = '【飞书需求标题】'
DESCRIPTION = '【飞书需求描述】'


def applies(source):
    ref = _material_bucket(source.get('requirement_ref'))
    clauses = source.get('clauses') or []
    return bool(ref and ref[1] == source.get('app') and source.get('material_scope') == 'description_only'
                and not source.get('prototypes') and not source.get('design_target')
                and clauses and clauses[0]['text'].startswith((TITLE, DESCRIPTION))
                and sum(len(c['text']) for c in clauses) <= 1200)


def terms(text):
    return set(library._signals(text)[0]) - {'适配', '优化', '新增', '测试', '需求', '功能', '支持', '流程', '展示'}


def _matches(query, text):
    if not terms(query).intersection(terms(text)):
        return False
    other = library._qualifiers(text)
    return all(not b or (a and b <= a) for a, b in zip(library._qualifiers(query), other))


def _history(owner, source, query):
    project, app, story = _material_bucket(source['requirement_ref'])
    with library.designs._db() as db:
        for hit in library._ranked(db, owner, project.split(':')[1], app, story, None, query):
            summary = library._text(hit['summary'], 480)
            if summary and _matches(query, hit['title'] + ' ' + summary):
                yield dict(kind='历史复测' if hit['kind']=='retest' else '已核验设计',
                           title=library._text(hit['title']), method=summary, ref=hit['id'])


def _baselines(app, query):
    from .ui_case_draft_service import _top3_examples
    for hit in _top3_examples(app, query):
        title = library._text(hit['title'])
        if title and _matches(query, title) and _matches(query, title + ' ' + hit['yaml_content']):
            yield dict(kind='同应用成功基线', title=title, method='仅复核相关场景的旧行为，不迁移执行脚本')


# Reviewed verification methods, not old product expectations. Keep source locators local.
_PATTERNS = (
    ('耗材', '设备耗材颜色面板', '用已知样品核对当前设备的耗材选项，比较前后切换，不假设本次有颜色面板。',
     'server-tasks/3D打印基线/设备耗材颜色面板.yaml'),
    ('耗材', '设备状态与耗材能力', '核对列表、当前设备和耗材归属，再检查状态。明确接口是否参与。',
     'docs/evidence/3d-api-core-flow-run-2026-09-03.md'),
    ('设备', '设备选择与记录核对', '先确认当前设备身份，再核对展示记录，排除误选其他设备。',
     'task_server/knowledge_sources/mobile-failures.json'),
)


def _methods(app, query):
    if app == 'com.kfb.model':
        for term, title, method, ref in _PATTERNS:
            if term in query:
                yield dict(kind='历史验证方法', title=title, method=method, ref=ref)


def _catalog(actor, app, query):
    """Only active, unambiguous, visible API projects. Never read bodies or send business requests."""
    from task_server.api_testing import access
    from task_server.api_testing.db import _session_factory
    from task_server.api_testing.models.project import ApiProject
    from task_server.api_testing.models.source import ApiSource, ApiSourceRevision, ApiSourceEndpoint
    from sqlalchemy import select
    access.require_permission(actor, 'api.view')
    with _session_factory()() as session:
        projects = session.execute(select(ApiProject.id, ApiProject.name, ApiProject.settings).where(
            access.project_predicate(actor), ApiProject.status == 'active')).all()
        ids = [p.id for p in projects if ((p.settings or {}).get('app_id') == app
               or (not (p.settings or {}).get('app_id') and app == 'com.kfb.model' and p.name == '3D家用'))]
        if len(ids) != 1:
            return {'status':'unbound', 'items':[]}
        stmt = (select(ApiSourceEndpoint.summary, ApiSourceRevision.revision_number,
                       ApiSourceEndpoint.stable_key)
                .join_from(ApiSourceEndpoint, ApiSourceRevision,
                           ApiSourceEndpoint.revision_id == ApiSourceRevision.id)
                .join(ApiSource, ApiSource.active_revision_id == ApiSourceRevision.id)
                .where(ApiSource.project_id == ids[0], ApiSource.status == 'active',
                       ApiSourceRevision.status == 'active', ApiSourceEndpoint.method == 'GET'))
        hits = []
        for name, version, key in session.execute(stmt):
            label = library._text(name, 100)
            if not label or not _matches(query, label) or re.search('删除|新增|修改|发送|点击|提交|清空|启动|取消', label):
                continue
            hits.append(dict(title=label, version=version, ref=key))
        hits.sort(key=lambda h:(-len(terms(query) & terms(h['title'])), len(h['title']), h['ref']))
        return {'status':'checked', 'items':hits[:5]}


def enrich(source, owner, username):
    if not applies(source) or not authorized(owner, username):
        return source
    text = unicodedata.normalize('NFKC', source['title'] + ' ' + ' '.join(
        c['text'].removeprefix(TITLE).removeprefix(DESCRIPTION) for c in source['clauses']))
    app = source['app']
    hints, unavailable = [], []
    for label, reader, args in [('历史设计', _history, (owner, source, text)),
                                ('成功基线', _baselines, (app, text)), ('验证方法', _methods, (app, text))]:
        try:
            hints.extend(list(reader(*args)))
        except Exception:
            unavailable.append(label)
    try:
        catalog = _catalog(username, app, text)
    except PermissionError:
        catalog = dict(status='restricted', items=[])
    except Exception:
        catalog = dict(status='unavailable', items=[])
    return dict(source, _short_context=dict(hints=hints, unavailable=unavailable, catalog=catalog))
