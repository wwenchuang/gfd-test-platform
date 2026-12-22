"""Lossless at-rest encoding for private HTML. Artifact identity always uses the original bytes."""
import hashlib
import os
from pathlib import Path
import struct
import threading
import zlib

_MAGIC = b'\0UIZLIB1'
_HEADER = struct.Struct('>8sI')
_LIMIT = 80 * 1024 * 1024
_SLOT = threading.Lock()
_SWITCH = Path(__file__).with_name('.ui-report-compression-enabled')


def enabled():
    setting = os.environ.get('TASK_UI_REPORT_COMPRESSION')
    if setting is not None:
        return setting == '1'
    try:
        return _SWITCH.is_file()
    except OSError:
        return False


def pack_html(data):
    # No queue or extra CPU under contention. This runs before opening a write transaction.
    if not (65536 <= len(data) <= _LIMIT) or not enabled() or not _SLOT.acquire(False):
        return data
    try:
        bits = zlib.compress(data, 2)
        if len(bits) + _HEADER.size >= len(data) * .95:
            return data
        return _HEADER.pack(_MAGIC, len(data)) + bits
    except (zlib.error, MemoryError):
        return data
    finally:
        _SLOT.release()


def _matches(data, artifact_id):
    digest = hashlib.sha256(b'html\0')
    digest.update(data)
    return digest.hexdigest() == artifact_id


def unpack_html(data, artifact_id, *, limit=None):
    """Read either generation, including original uploads resembling the envelope.

    A caller's byte limit applies to decoded data. Never parse a partial stream,
    accept trailing data, or interpret nested user-supplied bytes as another envelope.
    """
    if not data.startswith(_MAGIC) or _matches(data, artifact_id):
        return None if limit is not None and len(data) > limit else data
    if len(data) < _HEADER.size:
        raise ValueError('artifact_corrupt')
    size = _HEADER.unpack_from(data)[1]
    if not 0 < size <= _LIMIT:
        raise ValueError('artifact_corrupt')
    if limit is not None and size > limit:
        return None
    stream = zlib.decompressobj()
    try:
        raw = stream.decompress(memoryview(data)[_HEADER.size:], size + 1)
    except zlib.error as exc:
        raise ValueError('artifact_corrupt') from exc
    if (not stream.eof or stream.unused_data or stream.unconsumed_tail or
            len(raw) != size or not _matches(raw, artifact_id)):
        raise ValueError('artifact_corrupt')
    return raw
