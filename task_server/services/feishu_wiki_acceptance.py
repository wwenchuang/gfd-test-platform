"""Read current PRD text from the configured tenant's Feishu Wiki or Docs link."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from functools import partial
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile
from urllib.parse import parse_qsl, urlencode, urlsplit


def _api(path, *, token=None, body=None):
    conn = http.client.HTTPSConnection('open.feishu.cn', timeout=15)
    headers = {'Content-Type': 'application/json; charset=utf-8'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    try:
        conn.request('POST' if body else 'GET', '/open-apis' + path,
                     json.dumps(body).encode() if body else None, headers)
        response = conn.getresponse()
        if response.status in (401, 403):
            raise ValueError('prd_document_access_denied')
        if response.status != 200:
            raise ValueError('prd_document_api_unavailable')
        data = response.read(512_001)
        if len(data) > 512_000:
            raise ValueError('prd_document_size_limit')
        result = json.loads(data)
    except (OSError, http.client.HTTPException, UnicodeError, json.JSONDecodeError):
        raise ValueError('prd_document_api_unavailable') from None
    finally:
        conn.close()
    if not isinstance(result, dict) or result.get('code') != 0:
        raise ValueError('prd_document_request_rejected')
    return result


def _clauses(content, *, limit=20):
    if not isinstance(content, str) or not content.strip():
        raise ValueError('prd_document_empty')
    chunks = []
    for line in content.splitlines():
        line = line.strip()
        if not line:
            continue
        for start in range(0, len(line), 900):
            part = line[start:start + 900]
            if chunks and len(chunks[-1]) + len(part) + 1 <= 900:
                chunks[-1] += '\n' + part
            else:
                chunks.append(part)
            if len(chunks) > limit:
                raise ValueError('prd_document_size_limit')
    return chunks


CLI = '/opt/midscene-feishu-docs/lark-cli'
CLI_ENV = dict(HOME='/var/lib/midscene-feishu-docs', PATH='/usr/bin:/bin',
               LARKSUITE_CLI_NO_UPDATE_NOTIFIER='1', LARKSUITE_CLI_NO_SKILLS_NOTIFIER='1')
TOKEN = re.compile(r'[A-Za-z0-9]{1,128}')
MAX_IMAGE_BYTES = 2 * 1024 * 1024
MAX_ORIGINAL_BYTES = 12 * 1024 * 1024
MAX_ORIGINAL_PIXELS = 16_000_000
MAX_ORIGINAL_EDGE = 16_384
MAX_EMBEDDED = 12
# Per-source storage is distinct from a single model call or a workbook count.
MAX_PRD_IMAGES = 120
MAX_PRD_IMAGE_BYTES = 48 * 1024 * 1024
MAX_MATERIAL_CLAUSES = 100
MAX_BLOCK_PAGES = 40
MAX_BLOCK_PAGE_SIZE = 100
MAX_BLOCK_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class DocumentImage:
    caption: str
    png: bytes

    @property
    def sha256(self):
        return hashlib.sha256(self.png).hexdigest()


@dataclass(frozen=True)
class DocumentMaterial:
    clauses: list
    images: tuple = ()


def _cli(args, *, directory=None, timeout=35, file_limit=None):
    """The official CLI owns the user grant, its refresh and encrypted credentials."""
    command = [CLI, *args]
    if file_limit is not None:
        # Constrain only the media downloader, never the shared worker or other CLI operations.
        wrapper = ('import os, resource, sys; limit = int(sys.argv[1]); '
                   'resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit)); '
                   'os.execv(sys.argv[2], sys.argv[2:])')
        command = [sys.executable, '-I', '-c', wrapper, str(file_limit), *command]
    try:
        call = subprocess.run(command, env=CLI_ENV, cwd=directory,
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)
    except FileNotFoundError:
        raise ValueError('prd_document_user_client_missing') from None
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError('prd_document_api_unavailable') from None
    if call.returncode:
        error = (call.stderr + call.stdout)[:32768].lower()
        if any(word in error for word in (b'auth login', b'not logged in', b'token_missing', b'token_expired', b'config init')):
            raise ValueError('prd_document_user_authorization_required')
        if any(word in error for word in (b'permission', b'forbidden', b'access_denied', b'missing_scope', b'99991672')):
            raise ValueError('prd_document_access_denied')
        raise ValueError('prd_document_api_unavailable')
    return call.stdout


def _personal_get(path):
    target = urlsplit(path)
    args = ['api', 'GET', '/open-apis' + target.path, '--as', 'user', '--format', 'json']
    if target.query:
        args.extend(['--params', json.dumps(dict(parse_qsl(target.query, strict_parsing=True)))])
    output = _cli(args)
    if len(output) > 512000:
        raise ValueError('prd_document_size_limit')
    try:
        result = json.loads(output)
    except (ValueError, UnicodeError):
        raise ValueError('prd_document_request_rejected') from None
    if (not isinstance(result, dict) or result.get('ok') is not True
            or result.get('identity') != 'user' or not isinstance(result.get('data'),dict)):
        raise ValueError('prd_document_request_rejected')
    return result


def _app_token():
    app_id = os.environ.get('FEISHU_DOCS_APP_ID')
    secret = os.environ.get('FEISHU_DOCS_APP_SECRET')
    if not app_id or not secret:
        raise ValueError('prd_document_credentials_required')
    auth = _api('/auth/v3/tenant_access_token/internal',
                body={'app_id': app_id, 'app_secret': secret})
    token = auth.get('tenant_access_token')
    if not isinstance(token, str) or not token:
        raise ValueError('prd_document_token_missing')
    return token


_assigned_prd = ContextVar('assigned_prd', default=None)


def document_digest(link):
    # Do not persist a document URL or share access between simultaneous workers.
    return hashlib.sha256(link.strip().encode()).hexdigest()


@contextmanager
def assigned_document(digest):
    token = _assigned_prd.set(digest)
    try:
        yield
    finally:
        _assigned_prd.reset(token)


def wiki_reference(link):
    if isinstance(link, dict):
        link = link.get('link') or link.get('url')
    # urlsplit silently strips certain controls that can change the document id.
    if not isinstance(link, str) or re.search(r'[\x00-\x1f\x7f]', link):
        raise ValueError('prd_document_scope_link_invalid')
    try:
        url = urlsplit(link)
    except ValueError:
        raise ValueError('prd_document_scope_link_invalid') from None
    match = re.fullmatch(r'/(wiki|docx)/([A-Za-z0-9]+)/*', url.path)
    if url.scheme != 'https' or not re.fullmatch(r'[A-Za-z0-9.-]+', url.netloc) or not match:
        raise ValueError('prd_document_scope_link_invalid')
    host = os.environ.get('MIDSCENE_FEISHU_DOCS_HOST', '').lower()
    if not re.fullmatch(r'[a-z0-9-]+\.feishu\.cn', host):
        raise ValueError('prd_document_scope_host_unconfigured')
    if url.netloc.lower() != host:
        raise ValueError('prd_document_scope_host_mismatch')
    kind, document = match.groups()
    identity = os.environ.get('MIDSCENE_FEISHU_DOCS_IDENTITY', 'app')
    if identity == 'user':
        approved = set(os.environ.get('MIDSCENE_FEISHU_DOCS_USER_DOCUMENTS', '').split())
        if kind + '/' + document not in approved and document_digest(link) != _assigned_prd.get():
            raise ValueError('prd_document_out_of_scope')
    elif identity != 'app':
        raise ValueError('prd_document_identity_invalid')
    return identity, kind, document


def _document(link):
    identity, kind, document = wiki_reference(link)
    if identity == 'user':
        get = _personal_get
        media = _personal_image
    else:
        token = _app_token()
        get = partial(_api, token=token)
        media = partial(_app_image, access_token=token)
    if kind == 'wiki':
        result = get('/wiki/v2/spaces/get_node?token=' + document)
        node = (result.get('data') or {}).get('node') or {}
        document = node.get('obj_token')
        if node.get('obj_type') != 'docx' or not isinstance(document, str) or not TOKEN.fullmatch(document):
            raise ValueError('prd_document_type_unsupported')
    return document, get, media


def _plain_content(get, document):
    result = get('/docx/v1/documents/' + document + '/raw_content')
    return (result.get('data') or {}).get('content')


def read_wiki_clauses(link):
    document, get, _ = _document(link)
    return _clauses(_plain_content(get, document))


def _fit_png(clean, data, *, limit=MAX_IMAGE_BYTES, part=None):
    from PIL import Image, PngImagePlugin

    width, height = clean.size
    scale = min(1.0, 4096 / max(clean.size), (8_000_000 / (width * height)) ** 0.5)
    # Never crop, drop a figure, or make a long, narrow text column into a thumbnail.
    min_scale = max(0.25, min(0.5, 512 / min(clean.size)))
    fingerprint = PngImagePlugin.PngInfo()
    fingerprint.add_text('source_sha256', hashlib.sha256(data).hexdigest())
    if part:
        fingerprint.add_text('source_part', part)
    adapted = part is not None or scale < 1 or len(data) > limit
    for _ in range(5):
        if scale < min_scale:
            break
        size = (max(1, int(width * scale)), max(1, int(height * scale)))
        frame = clean if size == clean.size else clean.resize(size, Image.Resampling.LANCZOS)
        # Use the prototype importer's exact pixel mode and encoder for adjusted images.
        if adapted and frame.mode != 'RGBA':
            frame = frame.convert('RGBA')
        output = io.BytesIO()
        frame.save(output, format='PNG', pnginfo=fingerprint if adapted else None)
        length = output.tell()
        if length <= limit:
            return output.getvalue()
        if not adapted:
            adapted = True
            if frame.mode != 'RGBA':
                continue
        if scale == min_scale:
            break
        scale = max(min_scale, scale * (limit / length) ** 0.5 * 0.98)
    raise ValueError('prd_document_size_limit')


def _panorama(image, data):
    """Tile only unusually wide/long, single-frame document diagrams, with shared edges."""
    long, short = max(image.size), min(image.size)
    if long > 20_480 or short < 1024 or long < 2 * short or long * short > 32_000_000:
        raise OverflowError()
    count = (long + 3967) // 3968
    parts = []
    for i in range(count):
        start = max(0, i * long // count - 64)
        end = min(long, (i + 1) * long // count + 64)
        region = (start, 0, end, short) if image.width == long else (0, start, short, end)
        frame = image.crop(region).convert('RGBA')
        frame.info.clear()
        parts.append(_fit_png(frame, data, limit=MAX_IMAGE_BYTES // 2, part=f'{i+1}/{count}'))
    return tuple(parts)


def _clean_png(data, *, split_large=False):
    from PIL import Image

    if not 0 < len(data) <= MAX_ORIGINAL_BYTES:
        raise ValueError('prd_document_size_limit')
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in {'PNG', 'JPEG', 'WEBP', 'GIF'} or getattr(image, 'n_frames', 1) != 1:
                raise ValueError()
            if max(image.size) > MAX_ORIGINAL_EDGE or image.width * image.height > MAX_ORIGINAL_PIXELS:
                if split_large:
                    return _panorama(image, data)
                raise OverflowError()
            alpha = 'A' in image.getbands() or 'transparency' in image.info
            clean = image.convert('RGBA' if alpha else 'RGB')
            clean.info.clear()
    except (OverflowError, Image.DecompressionBombError):
        raise ValueError('prd_document_size_limit') from None
    except (ValueError, OSError):
        raise ValueError('prd_document_image_format') from None
    return _fit_png(clean, data)


_split_panorama = ContextVar('split_prd_panorama', default=False)


def _personal_image(token):
    with tempfile.TemporaryDirectory(prefix='midscene-prd-image-') as directory:
        destination = Path(directory) / 'asset.png'
        try:
            _cli(['docs', '+media-preview', '--token', token, '--output', './asset.png', '--as', 'user'],
                 directory=directory, file_limit=MAX_ORIGINAL_BYTES + 1)
        except ValueError:
            if destination.exists() and destination.lstat().st_size > MAX_ORIGINAL_BYTES:
                raise ValueError('prd_document_size_limit') from None
            raise
        try:
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(destination, flags), 'rb') as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ValueError('prd_document_image_format')
                return _clean_png(stream.read(MAX_ORIGINAL_BYTES + 1), split_large=_split_panorama.get())
        except OSError:
            raise ValueError('prd_document_image_unavailable') from None


def _app_image(token, *, access_token):
    conn = http.client.HTTPSConnection('open.feishu.cn', timeout=25)
    try:
        conn.request('GET', '/open-apis/drive/v1/medias/' + token + '/download',
                     headers={'Authorization': 'Bearer ' + access_token})
        response = conn.getresponse()
        if response.status in (401, 403):
            raise ValueError('prd_document_access_denied')
        if response.status != 200:
            raise ValueError('prd_document_image_unavailable')
        return _clean_png(response.read(MAX_ORIGINAL_BYTES + 1), split_large=_split_panorama.get())
    except (OSError, http.client.HTTPException):
        raise ValueError('prd_document_image_unavailable') from None
    finally:
        conn.close()


def _blocks(get, document):
    path = '/docx/v1/documents/' + document + '/blocks?'
    cursor = None
    existing = set()
    result = {}
    remaining = MAX_BLOCK_BYTES
    for _ in range(MAX_BLOCK_PAGES):
        # Keep each response under the existing 512 kB API/CLI read ceiling.
        params = {'page_size': MAX_BLOCK_PAGE_SIZE}
        if cursor:
            params['page_token'] = cursor
        page = get(path + urlencode(params)).get('data') or {}
        if not isinstance(page, dict) or type(page.get('has_more', False)) is not bool:
            raise ValueError('prd_document_blocks_invalid')
        items = page.get('items')
        if not isinstance(items, list) or not 1 <= len(items) <= MAX_BLOCK_PAGE_SIZE:
            raise ValueError('prd_document_blocks_invalid')
        remaining -= len(json.dumps(page, ensure_ascii=False, separators=(',', ':')).encode())
        if remaining < 0:
            raise ValueError('prd_document_size_limit')
        for block in items:
            identifier = block.get('block_id') if isinstance(block, dict) else None
            if not isinstance(identifier, str) or not identifier or identifier in result:
                raise ValueError('prd_document_blocks_invalid')
            result[identifier] = block
        if not page.get('has_more'):
            return result
        cursor = page.get('page_token')
        if not isinstance(cursor, str) or not re.fullmatch(r'[!-~]{1,4096}', cursor) or cursor in existing:
            raise ValueError('prd_document_blocks_invalid')
        existing.add(cursor)
    raise ValueError('prd_document_size_limit')


def _block_text(block):
    elements = (
        element for key, value in block.items()
        if (key.startswith('heading') or key in {'text', 'bullet', 'ordered', 'quote', 'todo'})
        and isinstance(value, dict)
        for element in value.get('elements', ())
    )
    return ''.join(element.get('text_run', {}).get('content', '') for element in elements).strip()


def _cell(value):
    if value is None:
        return ''
    if isinstance(value, (str, int, float)):
        return str(value).strip()
    if isinstance(value, list):
        return ''.join(_cell(part) for part in value)
    if isinstance(value, dict) and isinstance(value.get('text'), str):
        return value['text'].strip()
    raise ValueError('prd_document_embedded_sheet_invalid')


def _table_clauses(rows, label):
    # Preserve row numbers and empty cells so a test rule stays associated with its condition.
    subjects = {'模块', '场景', '条件', '功能', '操作', '测试场景', '规则项'}
    columns = {'规则', '具体规则', '产品规则', '生成规则', '展示内容与生成规则',
               '预期', '预期结果', '点击后的行为', '结果反馈', '图示', '图中示例', '示例', '说明', '备注'}
    first = tuple(cell for cell in rows[0] if cell) if rows else ()
    has_header = len(first) > 1 and first[0] in subjects and set(first[1:]) <= columns
    return [f'【PRD {label} 第 {index} 行】' + ' ｜ '.join(row)
            for index, row in enumerate(rows, 1)
            if any(row) and not (index == 1 and has_header)]


def _sheet(get, block):
    token = (block.get('sheet') or {}).get('token')
    match = re.fullmatch(r'([A-Za-z0-9]{1,128})_([A-Za-z0-9]{1,128})', token or '')
    if not match:
        raise ValueError('prd_document_embedded_sheet_invalid')
    workbook, sheet = match.groups()
    try:
        path = f'/sheets/v2/spreadsheets/{workbook}/values/{sheet}?valueRenderOption=FormattedValue'
        result = get(path).get('data') or {}
    except ValueError as error:
        raise ValueError('prd_document_embedded_sheet_' + str(error).removeprefix('prd_document_')) from None
    values = (result.get('valueRange') or {}).get('values')
    if not isinstance(values, list) or any(not isinstance(row, list) for row in values):
        raise ValueError('prd_document_embedded_sheet_invalid')
    return [[_cell(value) for value in row] for row in values]


_OFFICE_ID = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'
_SHEET_NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
_MAX_EXPORT_BYTES = 12 * 1024 * 1024  # an individual XML or embedded workbook
_MAX_PARENT_BYTES = 96 * 1024 * 1024  # image-heavy parent, no media entries extracted
_SHEET_AUTH_ERRORS = {'prd_document_embedded_sheet_access_denied',
                      'prd_document_embedded_sheet_user_authorization_required'}


def _archive_xml(archive, name):
    info = archive.getinfo(name)
    if info.file_size > _MAX_EXPORT_BYTES:
        raise ValueError('prd_document_embedded_sheet_export_size_limit')
    payload = archive.read(info)
    if re.search(rb'<!\s*(DOCTYPE|ENTITY)', payload, re.I):
        raise ValueError('prd_document_embedded_sheet_export_invalid')
    return ElementTree.fromstring(payload)


def _archive_relationships(archive, name):
    return {row.get('Id'): row.get('Target') for row in _archive_xml(archive, name)
            if row.get('TargetMode') != 'External'}


def _excel_rows(content):
    with ZipFile(io.BytesIO(content)) as book:
        sheets = _archive_xml(book, 'xl/workbook.xml').findall('s:sheets/s:sheet', _SHEET_NS)
        if len(sheets) != 1:
            raise ValueError('prd_document_embedded_sheet_export_ambiguous')
        refs = _archive_relationships(book, 'xl/_rels/workbook.xml.rels')
        target = refs.get(sheets[0].get(_OFFICE_ID), '')
        if not re.fullmatch(r'(?:/xl/)?worksheets/[A-Za-z0-9_.-]+\.xml', target):
            raise ValueError('prd_document_embedded_sheet_export_invalid')
        sheet = _archive_xml(book, target.lstrip('/') if target.startswith('/') else 'xl/' + target)
        strings = []
        if 'xl/sharedStrings.xml' in book.namelist():
            strings = [''.join(t.text or '' for t in entry.findall('.//s:t', _SHEET_NS))
                       for entry in _archive_xml(book, 'xl/sharedStrings.xml').findall('s:si', _SHEET_NS)]
        rows = []
        for row in sheet.findall('s:sheetData/s:row', _SHEET_NS):
            number = int(row.get('r', '0'))
            if not len(rows) < number <= 400:
                raise ValueError('prd_document_embedded_sheet_export_size_limit')
            values = []
            for cell in row.findall('s:c', _SHEET_NS):
                address = re.fullmatch(r'([A-Z]{1,3})([1-9]\d{0,2})', cell.get('r', ''))
                if not address or int(address[2]) != number:
                    raise ValueError('prd_document_embedded_sheet_export_invalid')
                column = 0
                for character in address[1]:
                    column = column * 26 + ord(character) - ord('A') + 1
                if not len(values) < column <= 100:
                    raise ValueError('prd_document_embedded_sheet_export_size_limit')
                value = cell.findtext('s:v', default='', namespaces=_SHEET_NS)
                kind = cell.get('t')
                if (kind in {'e', 'd'} or (cell.find('s:f', _SHEET_NS) is not None and not value)):
                    raise ValueError('prd_document_embedded_sheet_export_invalid')
                if kind == 's':
                    value = strings[int(value)]
                elif kind == 'inlineStr':
                    value = ''.join(t.text or '' for t in cell.findall('s:is//s:t', _SHEET_NS))
                elif kind == 'b':
                    value = 'TRUE' if value == '1' else 'FALSE'
                values.extend([''] * (column - len(values) - 1))
                values.append(value.strip())
            rows.extend([[] for _ in range(number - len(rows) - 1)])
            rows.append(values)
        return rows


def _exported_worksheet_rows(document):
    try:
        with ZipFile(io.BytesIO(document) if isinstance(document, bytes) else document) as word:
            refs = _archive_relationships(word, 'word/_rels/document.xml.rels')
            body = _archive_xml(word, 'word/document.xml')
            result = []
            for item in body.iter('{urn:schemas-microsoft-com:office:office}OLEObject'):
                name = refs.get(item.get(_OFFICE_ID), '')
                if not name.endswith('.xlsx'):
                    continue
                if not re.fullmatch(r'embeddings/[A-Za-z0-9_.-]+\.xlsx', name):
                    raise ValueError('prd_document_embedded_sheet_export_invalid')
                entry = word.getinfo('word/' + name)
                if entry.file_size > _MAX_EXPORT_BYTES or len(result) >= MAX_EMBEDDED:
                    raise ValueError('prd_document_embedded_sheet_export_size_limit')
                result.append(_excel_rows(word.read(entry)))
            return result
    except (BadZipFile, ElementTree.ParseError, KeyError, IndexError, TypeError, OSError):
        raise ValueError('prd_document_embedded_sheet_export_invalid') from None


def _personal_export_spreadsheets(document):
    # Export the already approved parent PRD. This request never exports a workbook by its own token.
    with tempfile.TemporaryDirectory(prefix='midscene-prd-export-') as directory:
        args = ['drive', '+export', '--token', document, '--doc-type', 'docx', '--file-extension', 'docx',
                '--file-name', 'material.docx', '--output-dir', '.', '--as', 'user']
        try:
            _cli(args, directory=directory, timeout=70, file_limit=_MAX_PARENT_BYTES + 1)
            path = Path(directory) / 'material.docx'
            flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
            with os.fdopen(os.open(path, flags), 'rb') as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    raise ValueError('prd_document_embedded_sheet_export_invalid')
                if os.fstat(stream.fileno()).st_size > _MAX_PARENT_BYTES:
                    raise ValueError('prd_document_embedded_sheet_export_size_limit')
                # Seek directly to document relationships and workbooks, never load parent media.
                return _exported_worksheet_rows(stream)
        except OSError:
            raise ValueError('prd_document_embedded_sheet_export_unavailable') from None


def read_wiki_material(link, *, large_prd=False):
    """Snapshot readable body text and embedded resources of one permitted document."""
    document, get, media = _document(link)
    plain = _plain_content(get, document)
    blocks = _blocks(get, document)
    roots = [block for block in blocks.values() if block.get('block_type') == 1]
    if len(roots) != 1:
        raise ValueError('prd_document_blocks_invalid')
    clauses = _clauses(plain, limit=MAX_MATERIAL_CLAUSES) if isinstance(plain, str) and plain.strip() else []
    sections, images, visited = [], [], set()
    heading = ''
    sheet_index = 0
    exported_sheets = None
    expected_sheet_count = sum(block.get('block_type') == 30 for block in blocks.values())
    image_limit = MAX_PRD_IMAGES if large_prd is True else MAX_EMBEDDED
    image_bytes = image_number = 0
    image_count = sum(block.get('block_type') == 27 for block in blocks.values())
    if expected_sheet_count > MAX_EMBEDDED or image_count > image_limit:
        raise ValueError('prd_document_size_limit')

    def sheet_rows(block, index):
        nonlocal exported_sheets
        if exported_sheets is None:
            try:
                return _sheet(get, block)
            except ValueError as original_error:
                if get is not _personal_get or str(original_error) not in _SHEET_AUTH_ERRORS:
                    raise
                try:
                    exported_sheets = _personal_export_spreadsheets(document)
                except ValueError as export_error:
                    if str(export_error) in {'prd_document_access_denied', 'prd_document_user_authorization_required'}:
                        raise original_error from None
                    raise
                if len(exported_sheets) != expected_sheet_count:
                    raise ValueError('prd_document_embedded_sheet_export_ambiguous')
        return exported_sheets[index]

    def children(block):
        for identifier in block.get('children', ()):
            if identifier not in blocks or identifier in visited:
                raise ValueError('prd_document_blocks_invalid')
            visited.add(identifier)
            yield blocks[identifier]

    def walk(block, depth=0, location=""):
        nonlocal heading, sheet_index, image_bytes, image_number
        if depth > 32:
            raise ValueError('prd_document_size_limit')
        kind = block.get('block_type')
        if type(kind) is int and 3 <= kind <= 11:
            heading = _block_text(block)[:160]
        if kind == 27:
            if len(images) >= image_limit:
                raise ValueError('prd_document_size_limit')
            token = (block.get('image') or {}).get('token')
            if not isinstance(token, str) or not TOKEN.fullmatch(token):
                raise ValueError('prd_document_embedded_image_invalid')
            try:
                scope = _split_panorama.set(large_prd is True)
                try:
                    output = media(token)
                finally:
                    _split_panorama.reset(scope)
                pieces = output if isinstance(output, tuple) and large_prd is True else (output,)
                if not pieces or any(not isinstance(p, bytes) or not 0 < len(p) <= MAX_IMAGE_BYTES for p in pieces):
                    raise ValueError('prd_document_size_limit')
            except ValueError as error:
                raise ValueError('prd_document_embedded_image_' + str(error).removeprefix('prd_document_')) from None
            image_bytes += sum(map(len, pieces))
            image_number += 1
            if image_bytes > MAX_PRD_IMAGE_BYTES or len(images) + len(pieces) > image_limit:
                raise ValueError('prd_document_size_limit')
            for part, png in enumerate(pieces, 1):
                caption = f'PRD 内嵌图片 {image_number}'
                if len(pieces) > 1:
                    caption += f'（分图 {part}/{len(pieces)}）'
                images.append(DocumentImage(f'{caption} · {heading or "正文"}{location}', png))
        elif kind == 30:
            rows = _table_clauses(sheet_rows(block, sheet_index), f'内嵌电子表格 · {heading or "正文"}')
            sheet_index += 1
            if not rows:
                raise ValueError('prd_document_embedded_sheet_empty')
            sections.extend(rows)
        elif kind == 31:
            table = block.get('table') or {}
            width = (table.get('property') or {}).get('column_size')
            cells = list(children(block))
            if type(width) is not int or not 1 <= width <= 100 or not cells or len(cells) % width:
                raise ValueError('prd_document_embedded_table_invalid')
            # Nested figures are still captured with their parent section.
            def cell_text(cell, pos, level=0):
                if level > 32:
                    raise ValueError('prd_document_size_limit')
                if cell.get('block_type') in (27, 30, 31):
                    suffix = ''
                    if large_prd is True and image_count > MAX_EMBEDDED:
                        suffix = f' · 文档表格第 {pos // width + 1} 行第 {pos % width + 1} 列'
                    walk(cell, depth + 1, suffix)
                    return ''
                return ' '.join(text for text in [_block_text(cell), *(
                    cell_text(child, pos, level + 1) for child in children(cell))] if text)
            values = [cell_text(cell, pos) for pos, cell in enumerate(cells)]
            rows = [values[offset:offset + width] for offset in range(0, len(values), width)]
            sections.extend(_table_clauses(rows, f'文档表格 · {heading or "正文"}'))
            return
        for child in children(block):
            walk(child, depth + 1, location)

    walk(roots[0])
    if len(visited) + 1 != len(blocks):
        raise ValueError('prd_document_blocks_invalid')
    # Preserve existing short-document source IDs. For larger tables pack only complete
    # labelled rows together. Do not mix prose with rows or discard duplicate-looking text.
    rows = []
    remaining = MAX_MATERIAL_CLAUSES * 900 - sum(map(len, clauses))
    for section in sections:
        # The source prefix, conditions and results must travel as one auditable row.
        if len(section) > 900:
            raise ValueError('prd_document_embedded_row_size_limit')
        row, = _clauses(section)
        remaining -= len(row)
        if remaining < 0:
            raise ValueError('prd_document_size_limit')
        rows.append(row)
    if len(clauses) + len(rows) <= 20:
        clauses.extend(rows)
    else:
        packed = []
        for row in rows:
            if packed and len(packed[-1]) + len(row) + 1 <= 900:
                packed[-1] += '\n' + row
            else:
                packed.append(row)
        clauses.extend(packed)
    if not clauses:
        raise ValueError('prd_document_empty')
    if len(clauses) > MAX_MATERIAL_CLAUSES:
        raise ValueError('prd_document_size_limit')
    return DocumentMaterial(clauses, tuple(images))
