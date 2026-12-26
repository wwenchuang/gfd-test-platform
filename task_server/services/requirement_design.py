"""Frozen PRD/prototype inputs and private, review-pending AI design runs."""
import base64
from contextlib import closing, contextmanager
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import threading
import time
import uuid

from task_server import identity
from task_server.background_jobs import acquire_heavy_workload_slot, release_heavy_workload_slot

CATALOG = '@sample'
MAX_IMAGE = 2 * 1024 * 1024


class Busy(Exception):
    pass


class Missing(Exception):
    pass


def authorized(owner, username):
    profile = identity.get_access_profile(username) if username else None
    if not profile or profile.get('user_id') != owner or profile.get('status') != 'active' or profile.get('must_change_password'):
        return False
    return profile.get('is_superuser') or (
        {'platform.configure','ui.view'}.issubset(profile.get('permissions') or [])
        and (profile.get('scope') or {}).get('ui_apps') == '*')


def _root():
    return identity.default_db_path().parent


def _digest(data):
    return hashlib.sha256(data).hexdigest()


@contextmanager
def _db():
    root = _root()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = root / 'requirement-design.sqlite3'
    os.close(os.open(path, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
    with closing(sqlite3.connect(path, timeout=8)) as db:
        db.row_factory = sqlite3.Row
        db.executescript("""
          CREATE TABLE IF NOT EXISTS sources(owner TEXT, id TEXT, meta TEXT NOT NULL,
            created REAL NOT NULL, PRIMARY KEY(owner,id));
          CREATE TABLE IF NOT EXISTS images(owner TEXT, source TEXT, id TEXT,
            image BLOB NOT NULL, PRIMARY KEY(owner,source,id));
          CREATE TABLE IF NOT EXISTS designs(id TEXT PRIMARY KEY, owner TEXT NOT NULL,
            source TEXT NOT NULL, request TEXT NOT NULL, status TEXT NOT NULL,
            created REAL NOT NULL, finished REAL, result TEXT, error TEXT,
            UNIQUE(owner,request));
        """)
        with db:
            yield db


def _source_id(meta):
    if meta.get('figma_refs') and meta.get('requirement_ref') and meta.get('material_scope') != 'refreshed':
        # An unrelated frame edit changes the Figma file version, but identical bound
        # frames and PRD content reuse the first immutable snapshot and its provenance.
        meta = {**meta, 'figma_refs':[{k:r[k] for k in ('file_key','node_id')} for r in meta['figma_refs']]}
    return _digest(json.dumps(meta, ensure_ascii=False, sort_keys=True, separators=(',',':')).encode())


def _material_bucket(ref):
    """Only trusted Feishu snapshots have a requirement scope. Manual imports share one quota."""
    if not isinstance(ref, dict):
        return None
    source, app, story = (ref.get(k) for k in ('source', 'app_id', 'requirement_id'))
    if (isinstance(source, str) and re.fullmatch(r'feishu-project:[A-Za-z0-9_-]{1,80}', source)
            and isinstance(app, str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', app)
            and isinstance(story, str) and re.fullmatch(r'[1-9][0-9]{0,19}', story)):
        return source, app, story
    return None


def _verified_section(meta):
    """Only a scoped, ordered mobile selection can expand the ordinary frame limit."""
    from . import feishu_wiki_acceptance as wiki, requirement_design_model as model

    if not isinstance(meta, dict):
        return False
    selection = meta.get('figma_section')
    ref = meta.get('requirement_ref')
    bucket = _material_bucket(ref)
    if (not bucket or bucket[1] != meta.get('app') or meta.get('source_type') != 'excerpt'
            or not isinstance(ref.get('revision'), str) or not ref['revision'].strip()
            or 'design_target' in meta or 'desktop_canvas' in meta
            or meta.get('material_scope') not in (None, 'refreshed')
            or not isinstance(selection, dict) or set(selection) != {'file_key', 'canvas', 'frames', 'version'}):
        return False
    key, canvas, frames, version = (selection[k] for k in ('file_key', 'canvas', 'frames', 'version'))
    if (not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9]{1,100}', key)
            or not isinstance(canvas, str) or not re.fullmatch(r'[0-9]+:[0-9]+', canvas)
            or not isinstance(version, str) or not version.strip()
            or not isinstance(frames, list) or not model.MAX_PROTOTYPES < len(frames) <= model.MAX_SECTION_FRAMES
            or any(not isinstance(n, str) or not re.fullmatch(r'[0-9]+:[0-9]+', n) for n in frames)
            or canvas in frames or len(set(frames)) != len(frames)):
        return False
    if meta.get('figma_refs') != [dict(file_key=key, node_id=n, version=version) for n in frames]:
        return False
    entries = meta.get('prototypes')
    return (isinstance(entries, list) and 0 <= len(entries) - len(frames) <= wiki.MAX_PRD_IMAGES
            and all(isinstance(e, dict) and e.get('id') == f'V{i}' and e.get('file') == f'prototype-{i}.png'
                    and e.get('kind') == ('prd_image' if i > len(frames) else None)
                    for i, e in enumerate(entries, 1)))


def _validate_large_snapshot(meta, images):
    """Fail closed before either a new insert or an idempotent readback."""
    from . import feishu_wiki_acceptance as wiki, requirement_design_model as model

    entries = meta.get('prototypes') or []
    count = len(entries)
    if (not isinstance(entries, list) or count != len(images)
            or count > getattr(model, 'MAX_SOURCE_PROTOTYPES', model.MAX_PROTOTYPES)):
        raise ValueError('prd_document_size_limit')
    bucket = _material_bucket(meta.get('requirement_ref'))
    if not bucket or bucket[1] != meta.get('app') or meta.get('source_type') != 'excerpt':
        raise ValueError('prd_document_out_of_scope')
    refs = meta.get('figma_refs', [])
    if not isinstance(refs, list):
        raise ValueError('prd_document_out_of_scope')
    frames = len(refs)
    if 'figma_section' in meta:
        if not _verified_section(meta):
            raise ValueError('prd_document_out_of_scope')
    elif frames > model.MAX_PROTOTYPES or not 1 <= count - frames <= wiki.MAX_PRD_IMAGES:
        raise ValueError('prd_document_size_limit')
    total = 0
    for index, entry in enumerate(entries, 1):
        vid = 'V' + str(index)
        blob = images.get(vid)
        if not isinstance(blob, bytes) or not 0 < len(blob) <= MAX_IMAGE:
            raise ValueError('prd_document_embedded_image_size_limit')
        total += len(blob)
        if total > wiki.MAX_PRD_IMAGE_BYTES:
            raise ValueError('prd_document_size_limit')
        if (not isinstance(entry, dict) or entry.get('id') != vid
                or entry.get('file') != f'prototype-{index}.png'
                or entry.get('kind') != ('prd_image' if index > frames else None)
                or entry.get('sha256') != _digest(blob)):
            raise ValueError('prd_document_embedded_image_invalid')


def _store(owner, meta, images, *, refreshed=False):
    from .feishu_wiki_acceptance import MAX_EMBEDDED

    if 'figma_section' in meta or max(len(images), len(meta.get('prototypes') or ())) > MAX_EMBEDDED:
        _validate_large_snapshot(meta, images)
    sid = _source_id(meta)
    with _db() as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM sources WHERE owner=? AND id=?',(owner,sid)).fetchone():
            return sid
        if not refreshed:
            scope = _material_bucket(meta.get('requirement_ref'))
            count = 0
            for stored, in db.execute('SELECT meta FROM sources WHERE owner=?', (owner,)):
                if _material_bucket(json.loads(stored).get('requirement_ref')) == scope:
                    count += 1
                    if count >= 32:
                        raise ValueError('此需求已达到材料存储上限' if scope else '此账号已达到材料存储上限')
        db.execute('INSERT INTO sources VALUES (?,?,?,?)',(owner,sid,json.dumps(meta,ensure_ascii=False),time.time()))
        db.executemany('INSERT INTO images VALUES (?,?,?,?)',[(owner,sid,k,b) for k,b in images.items()])
    return sid


def _sample_id():
    directory = _root() / 'requirement-design-materials'
    path = directory / 'source.json'
    if not path.is_file():
        return None
    source = json.loads(path.read_text('utf-8'))
    meta = {k:source[k] for k in ('title','app','version','prd_file_sha256','clauses','prototypes')}
    meta['source_type'] = 'curated'
    sid = _source_id(meta)
    with _db() as db:
        if db.execute('SELECT 1 FROM sources WHERE owner=? AND id=?',(CATALOG,sid)).fetchone():
            return sid
    images = {}
    for ref in meta['prototypes']:
        filename = ref['file']
        if Path(filename).name != filename or not filename.endswith('.png'):
            raise ValueError('原型文件名异常')
        data = (directory / filename).read_bytes()
        if len(data) > 3*1024*1024 or _digest(data) != ref['sha256']:
            raise ValueError('原型源文件校验失败')
        images[ref['id']] = data
    return _store(CATALOG,meta,images)


def _text(value, limit):
    if not isinstance(value,str) or not 0 < len(value.strip()) <= limit:
        raise ValueError('文本为空或超出长度限制')
    return value.strip()


def clean_prototype_png(encoded):
    from PIL import Image
    if not isinstance(encoded,str) or len(encoded)>4*((MAX_IMAGE+2)//3):
        raise ValueError('原型图片超过 2 MiB')
    try:
        content = base64.b64decode(encoded,validate=True)
        with Image.open(io.BytesIO(content)) as img:
            if img.format != 'PNG' or max(img.size)>4096 or img.width*img.height>8_000_000 or getattr(img,'n_frames',1)!=1:
                raise ValueError()
            img.load()
            clean=img.convert('RGBA')
            clean.info.clear()
            out=io.BytesIO()
            clean.save(out, format='PNG')
            data=out.getvalue()
            if len(data)>MAX_IMAGE:
                raise ValueError()
    except (ValueError, OSError, Image.DecompressionBombError) as e:
        raise ValueError('请使用 2 MiB 内、单幅且可正常解码的 PNG 原型') from e
    return data


def import_source(owner, body):
    if not isinstance(body,dict) or set(body) != {'title','app','version','clauses','image_base64'}:
        raise ValueError('需要需求标题、应用、版本、条款和一张 PNG 原型')
    meta = {k:_text(body[k],n) for k,n in [('title',160),('app',128),('version',100)]}
    items = body['clauses']
    if not isinstance(items,list) or not 1 <= len(items) <= 20:
        raise ValueError('请填写 1 至 20 条 PRD 条款')
    clauses = [_text(v,900) for v in items]
    data = clean_prototype_png(body['image_base64'])
    meta.update(source_type='excerpt',prd_file_sha256=_digest('\n'.join(clauses).encode()),
                clauses=[dict(id='P'+str(i),text=v) for i,v in enumerate(clauses,1)],
                prototypes=[dict(id='V1',file='prototype.png',caption='上传的原型图',sha256=_digest(data))])
    return _store(owner,meta,{'V1':data})


def _source(db, owner, sid):
    row = db.execute('SELECT owner,meta FROM sources WHERE id=? AND owner IN (?,?) ORDER BY owner=? DESC LIMIT 1',
                     (sid,owner,CATALOG,owner)).fetchone()
    if row is None:
        raise Missing()
    return row['owner'],dict(json.loads(row['meta']), id=sid)


def _run(row, source=None):
    view = {k:row[k] for k in ('id','status','created','finished','error')}
    view['review']='pending'
    if row['result']:
        view['result']=json.loads(row['result'])
        if source:
            from .requirement_coverage import flag_open_expectations
            from . import mobile_linebox_cases as linebox
            if linebox.reviewed_source(source) is not source:
                linebox.apply_reviewed_design(view['result'])
            flag_open_expectations(view['result'], source)
    return view


def _lock():
    fd=os.open(_root() / '.requirement-design.lock',os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def _reconcile(db):
    db.execute("UPDATE designs SET status='failed',finished=?,error=? WHERE status='running'",
               (time.time(),'服务重启中断本次生成，可重新生成'))


def _published_run_ids():
    path = _root() / 'requirement-design-materials' / 'published-runs.json'
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return []
            raw = stream.read(2049)
        if len(raw) > 2048:
            return []
        ids = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return []
    if not isinstance(ids, list) or len(ids) > 20:
        return []
    if any(not isinstance(rid, str) or not re.fullmatch('[0-9a-f]{32}', rid) for rid in ids):
        return []
    return list(dict.fromkeys(ids))


def _published_runs(db, source_owner, source):
    if source_owner != CATALOG or source.get('source_type') != 'curated':
        return []
    sid = source['id']
    if _source_id({k: v for k, v in source.items() if k != 'id'}) != sid:
        return []
    ids = _published_run_ids()
    if not ids:
        return []
    # A run resolves its author's private source before the catalog. Exclude any ambiguity.
    slots = ','.join('?' for _ in ids)
    rows = db.execute(f"""
        SELECT d.* FROM designs AS d
        WHERE d.source=? AND d.id IN ({slots}) AND d.status='completed'
          AND d.finished IS NOT NULL AND d.error IS NULL AND d.result IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM sources AS s
                          WHERE s.id=d.source AND s.owner=d.owner AND s.owner!=?)
        """, (sid, *ids, CATALOG))
    published = []
    for row in rows:
        try:
            from .mobile_linebox_cases import SOURCE
            run = _run(row, source if source['id'] == SOURCE else None)
        except (ValueError, TypeError, RecursionError):
            continue
        if run['review'] == 'pending' and isinstance(run.get('result'), dict):
            published.append(dict(run, published=True))
    return published


def overview(owner, sid=None):
    example = _sample_id()
    with _db() as db:
        lock=_lock()
        if lock is not None:
            try:
                _reconcile(db)
                db.commit()
            finally:
                os.close(lock)
        choices = db.execute('SELECT id,meta,created FROM sources WHERE owner IN (?,?) ORDER BY created DESC,id',
                             (owner, CATALOG)).fetchall()
        sources = []
        for row in choices:
            meta = json.loads(row['meta'])
            requirement = (meta.get('requirement_ref') or {}).get('requirement_id')
            sources.append(dict(id=row['id'], title=meta['title'], version=meta['version'], created=row['created'],
                                requirement_id=requirement, frame_count=len(meta.get('figma_refs') or [])))
        selected=sid or example or (sources[0]['id'] if sources else None)
        if not selected:
            return dict(source=None,sources=[],runs=[])
        source_owner,source=_source(db,owner,selected)
        rows=db.execute('SELECT * FROM designs WHERE owner=? AND source=? ORDER BY created DESC LIMIT 20',(owner,selected))
        runs = {row['id']: _run(row,source) for row in rows}
        for run in runs.values():
            candidate = run.get('result') or {}
            if (candidate.get('evidence') or {}).get('scenario_review'):
                from .short_design import safety_notes
                run['scenario_warnings'] = safety_notes(source, candidate)
        for published in _published_runs(db, source_owner, source):
            runs[published['id']] = published
        from .mobile_linebox_cases import reviewed_source
        return dict(source=reviewed_source(source),sources=sources,runs=sorted(runs.values(), key=lambda run: run['created'], reverse=True))


def completed_design(owner, sid, rid):
    """Load one owned or explicitly shared design using the same catalog policy as the workbench."""
    with _db() as db:
        source_owner, source = _source(db, owner, sid)
        row = db.execute(
            "SELECT * FROM designs WHERE id=? AND source=? AND owner=? AND status='completed'",
            (rid, sid, owner),
        ).fetchone()
        if row is not None:
            return source, _run(row,source)
        for run in _published_runs(db, source_owner, source):
            if run['id'] == rid:
                return source, run
    raise Missing()


def prototype(owner, sid, vid):
    with _db() as db:
        source_owner,_=_source(db,owner,sid)
        row=db.execute('SELECT image FROM images WHERE owner=? AND source=? AND id=?',(source_owner,sid,vid)).fetchone()
        if row is None:
            raise Missing()
        return row[0]


def _generate(owner, username, sid, rid, lock):
    result=None
    error='生成未完成，请稍后重试'
    try:
        from task_server.services.requirement_design_model import generate
        with _db() as db:
            source_owner,source=_source(db,owner,sid)
            blobs=dict(db.execute('SELECT id,image FROM images WHERE owner=? AND source=?',(source_owner,sid)))
        if not authorized(owner,username):
            raise PermissionError()
        if source_owner == owner and source.get('requirement_ref'):
            try:
                from . import delivery_knowledge
                history = delivery_knowledge.references(owner, source)
                if history:
                    # Ephemeral, separate from the source ID, acceptance inventory and audit evidence.
                    source = dict(source, _delivery_references=history)
            except Exception:
                print("DELIVERY_KNOWLEDGE lookup_unavailable", flush=True)
            from .short_design_context import enrich
            source = enrich(source, owner, username)
        with tempfile.TemporaryDirectory(prefix='requirement-design-') as temp:
            directory=Path(temp)
            for image in source['prototypes']:
                file=directory/image['file']
                file.write_bytes(blobs[image['id']])
            if source_owner == owner and source.get('material_scope') == 'refreshed':
                from . import requirement_design_revision
                candidate = requirement_design_revision.generate(owner, source, rid, directory)
            else:
                candidate=generate(source,directory)
            from .requirement_scripts import recover_passed_smoke
            if not candidate.get('evidence', {}).get('scenario_review'):
                recover_passed_smoke(owner, source, candidate)
            from .requirement_coverage import flag_open_expectations
            flag_open_expectations(candidate, source)
        if not authorized(owner,username):
            raise PermissionError()
        result=json.dumps(candidate,ensure_ascii=False)
        error=None
    except PermissionError:
        error='账号或材料访问权限已变化'
    except Exception as exc:
        # Only share short, enumerated machine codes. Raw upstream text can contain source material.
        code=str(getattr(exc,'code','') or str(exc))
        if re.fullmatch('[a-z][a-z0-9_]{2,64}',code):
            error='生成失败（'+code+'）'
    finally:
        try:
            with _db() as db:
                db.execute("UPDATE designs SET status=?,finished=?,result=?,error=? WHERE id=? AND status='running'",
                           ('completed' if result else 'failed',time.time(),result,error,rid))
        finally:
            release_heavy_workload_slot('sync')
            os.close(lock)


def start(owner, username, sid, request_id, *, wait=False):
    if not re.fullmatch('[a-f0-9]{64}',sid) or not re.fullmatch('[a-f0-9]{32}',request_id):
        raise ValueError('材料或请求编号无效')
    with _db() as db:
        _source(db,owner,sid)
        def existing():
            row=db.execute('SELECT * FROM designs WHERE owner=? AND request=?',(owner,request_id)).fetchone()
            if row and row['source'] != sid:
                raise ValueError('请求编号属于另一个需求')
            return _run(row) if row else None
        # Serialize claims through the row insert so a simultaneous retry sees its run.
        db.execute('BEGIN IMMEDIATE')
        prior=existing()
        if prior and prior['status'] != 'running':
            return prior
        lock=_lock()
        if lock is None:
            if prior:
                return prior
            raise Busy()
        claimed=False
        try:
            _reconcile(db)
            prior=existing()
            if prior:
                return prior
            if not acquire_heavy_workload_slot('sync',blocking=False):
                db.commit()  # Preserve orphan recovery even when no new work can start.
                raise Busy()
            claimed=True
            rid=uuid.uuid4().hex
            db.execute('INSERT INTO designs (id,owner,source,request,status,created) VALUES (?,?,?,?,?,?)',
                       (rid,owner,sid,request_id,'running',time.time()))
            db.commit()
            try:
                from .requirement_design_progress import bind_worker
                target = bind_worker(_generate) if wait else _generate
                worker=threading.Thread(target=target,args=(owner,username,sid,rid,lock),daemon=True)
                worker.start()
            except Exception:
                db.execute("UPDATE designs SET status='failed',finished=?,error=? WHERE id=? AND status='running'",
                           (time.time(),'生成线程未能启动，可重新生成',rid))
                db.commit()
                return existing()
            claimed=False
            lock=None
            if wait:
                # A oneshot sync service must retain its model worker until the result is durable.
                worker.join()
            return existing()
        finally:
            if claimed:
                release_heavy_workload_slot('sync')
            if lock is not None:
                os.close(lock)
