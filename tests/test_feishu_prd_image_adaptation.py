"""Only the PRD reader may adapt a large original. Downstream limits remain unchanged."""
import hashlib
import io
from pathlib import Path
import random
from unittest.mock import Mock

import pytest
from PIL import Image, PngImagePlugin

from task_server.services import feishu_wiki_acceptance as wiki


def encode(image, **options):
    output = io.BytesIO()
    image.save(output, format='PNG', **options)
    return output.getvalue()


def test_ordinary_images_preserve_existing_digest_and_drop_untrusted_metadata():
    clean = Image.new('RGB', (260, 72), '#00acff')
    spoofed = PngImagePlugin.PngInfo()
    spoofed.add_text('source_sha256', 'not-a-digest')
    spoofed.add_text('Comment', 'do not retain')
    assert wiki._clean_png(encode(clean, pnginfo=spoofed)) == encode(clean)


def test_large_file_fits_losslessly_and_preserves_original_fingerprint():
    clean = Image.new('RGBA', (1024, 544), (250, 100, 80, 100))
    raw = encode(clean, compress_level=0)
    assert len(raw) > 2 * 1024 * 1024
    png = wiki._clean_png(raw)
    assert len(png) <= wiki.MAX_IMAGE_BYTES == 2 * 1024 * 1024
    with Image.open(io.BytesIO(png)) as decoded:
        assert decoded.size == clean.size and decoded.tobytes() == clean.tobytes()
        assert decoded.info == {'source_sha256': hashlib.sha256(raw).hexdigest()}


def test_high_entropy_image_is_resized_proportionally_and_bound_to_original():
    pixels = random.Random(9).randbytes(1152 * 768 * 3)
    original = Image.frombytes('RGB', (1152, 768), pixels)
    raw = encode(original)
    png = wiki._clean_png(raw)
    assert len(png) <= wiki.MAX_IMAGE_BYTES
    with Image.open(io.BytesIO(png)) as frame:
        assert 768 <= frame.width < 1152
        assert abs(frame.height * 1.5 - frame.width) <= 1
        assert frame.info['source_sha256'] == hashlib.sha256(raw).hexdigest()
    assert wiki._clean_png(raw) == png
    variant = encode(original, compress_level=0)
    assert variant != raw and wiki._clean_png(variant) != png


def test_small_input_that_expands_beyond_limit_is_still_supported():
    raw = encode(Image.frombytes('L', (1152, 768), random.Random(15).randbytes(1152 * 768)))
    assert len(raw) < wiki.MAX_IMAGE_BYTES
    # RGB conversion expands this grayscale input well beyond its source size.
    assert len(encode(Image.open(io.BytesIO(raw)).convert('RGB'))) > wiki.MAX_IMAGE_BYTES
    png = wiki._clean_png(raw)
    assert len(png) <= wiki.MAX_IMAGE_BYTES


def test_long_design_keeps_the_whole_frame_including_transparency():
    original = Image.new('RGBA', (1120, 5600), 'red')
    original.paste((0, 0, 0, 0), (0, 5400, 1120, 5600))
    raw = encode(original)
    with Image.open(io.BytesIO(wiki._clean_png(raw))) as frame:
        assert frame.height == 4096 and abs(frame.width - 4096 / 5) < 1
        assert frame.getpixel((0, 0)) == (255, 0, 0, 255)
        assert frame.getpixel((0, 4095))[3] == 0


def test_extreme_dimensions_and_unreadable_resize_are_rejected():
    for size in [(4001, 4000), (16500, 1), (700, 16000)]:
        with pytest.raises(ValueError, match='^prd_document_size_limit$'):
            wiki._clean_png(encode(Image.new('L', size)))


def test_animation_and_invalid_format_are_not_accepted():
    stream = io.BytesIO()
    Image.new('RGB', (12, 12), 'red').save(stream, 'GIF', save_all=True,
                                            append_images=[Image.new('RGB', (12, 12), 'blue')])
    for raw in (stream.getvalue(), b'not a PNG'):
        with pytest.raises(ValueError, match='^prd_document_image_format$'):
            wiki._clean_png(raw)


@pytest.mark.parametrize('overflow', [True, False])
def test_personal_download_is_capped_before_decoding_and_no_file_remains(monkeypatch, overflow):
    paths = []
    raw = encode(Image.new('RGB', (1024, 700)), compress_level=0)

    def download(args, *, directory, **options):
        destination = Path(directory) / 'asset.png'
        paths.append(destination)
        destination.write_bytes(raw)
        if overflow:
            with destination.open('ab') as f:
                f.truncate(12 * 1024 * 1024 + 1)

    monkeypatch.setattr(wiki, '_cli', download)
    if overflow:
        with pytest.raises(ValueError, match='^prd_document_size_limit$'):
            wiki._personal_image('Allowed')
    else:
        assert len(wiki._personal_image('Allowed')) <= wiki.MAX_IMAGE_BYTES
    assert paths and not paths[0].exists()


def test_personal_cli_limits_child_file_growth(monkeypatch):
    run = Mock(return_value=Mock(returncode=0, stdout=b''))
    monkeypatch.setattr(wiki.subprocess, 'run', run)
    with pytest.raises(ValueError, match='prd_document_image_unavailable'):
        wiki._personal_image('Allowed')
    cmd = run.call_args.args[0]
    assert 'RLIMIT_FSIZE' in ' '.join(cmd) and str(12 * 1024 * 1024 + 1) in cmd
    assert cmd[cmd.index(wiki.CLI) + 1:][:2] == ['docs', '+media-preview']


def test_app_download_is_bounded_and_rejects_truncation(monkeypatch):
    response = Mock(status=200)
    response.read.return_value = b'x' * (12 * 1024 * 1024 + 1)
    connection = Mock()
    connection.getresponse.return_value = response
    monkeypatch.setattr(wiki.http.client, 'HTTPSConnection', lambda *args, **kwargs: connection)
    with pytest.raises(ValueError, match='^prd_document_size_limit$'):
        wiki._app_image('Allowed', access_token='Example')
    response.read.assert_called_once_with(12 * 1024 * 1024 + 1)
    connection.close.assert_called_once()


def test_document_keeps_all_images_or_blocks_when_any_is_unreadable(monkeypatch):
    def get(path):
        if path.endswith('raw_content'):
            return {'data': {'content': '需求'}}
        return {'data': {'items': [
            {'block_id': 'root', 'block_type': 1, 'children': ['a', 'b']},
            {'block_id': 'a', 'block_type': 27, 'image': {'token': 'A'}},
            {'block_id': 'b', 'block_type': 27, 'image': {'token': 'B'}},
        ]}}
    raw = {'A': encode(Image.new('RGB', (1024, 700)), compress_level=0),
           'B': encode(Image.new('RGB', (400, 100)))}
    monkeypatch.setattr(wiki, '_document', lambda link: ('Doc', get, lambda token: wiki._clean_png(raw[token])))
    material = wiki.read_wiki_material('approved')
    assert len(material.images) == 2
    assert all(item.sha256 == hashlib.sha256(item.png).hexdigest() for item in material.images)
    raw['B'] = b'broken'
    with pytest.raises(ValueError, match='^prd_document_embedded_image_image_format$'):
        wiki.read_wiki_material('approved')


def test_adapted_frame_roundtrips_through_prototype_import_and_model_digest(tmp_path):
    import base64
    from task_server.services import requirement_design, requirement_design_model

    raw = encode(Image.frombytes('RGB', (1152, 768), random.Random(9).randbytes(1152 * 768 * 3)))
    png = wiki._clean_png(raw)
    entry = {'file': 'prototype-1.png', 'sha256': hashlib.sha256(png).hexdigest()}
    (tmp_path / entry['file']).write_bytes(png)
    digest, content = requirement_design_model._image(tmp_path, entry)
    assert digest == entry['sha256']
    assert base64.b64decode(content['image_url']['url'].split(',')[1]) == png
    imported = requirement_design.clean_prototype_png(base64.b64encode(png).decode('ascii'))
    assert len(imported) <= wiki.MAX_IMAGE_BYTES
    with Image.open(io.BytesIO(imported)) as frame, Image.open(io.BytesIO(png)) as original:
        assert frame.tobytes() == original.convert('RGBA').tobytes()
    (tmp_path / entry['file']).write_bytes(imported)
    with pytest.raises(ValueError, match='prototype_digest_mismatch'):
        requirement_design_model._image(tmp_path, entry)


def test_large_prd_tiled_figure_is_complete_and_keeps_original_index(monkeypatch):
    raw = encode(Image.new('L', (16800, 1024), 99))
    with pytest.raises(ValueError,match='prd_document_size_limit'):
        wiki._clean_png(raw)
    def get(path):
        if path.endswith('raw_content'):
            return {'data': {'content': '正文'}}
        return {'data': {'items': [
            {'block_id':'root', 'block_type':1, 'children':['a','b']},
            {'block_id':'a', 'block_type':27, 'image':{'token':'A'}},
            {'block_id':'b', 'block_type':27, 'image':{'token':'B'}}]}}
    def read(token):
        if token=='A':
            return wiki._clean_png(raw,split_large=wiki._split_panorama.get())
        return encode(Image.new('L',(64,64)))
    monkeypatch.setattr(wiki,'_document',lambda link:('Doc',get,read))
    result=wiki.read_wiki_material('approved',large_prd=True)
    assert len(result.images)==6 and result.images[-1].caption.startswith('PRD 内嵌图片 2 ·')
    assert not wiki._split_panorama.get()
    total=0
    for i,part in enumerate(result.images[:-1],1):
        assert f'1（分图 {i}/5）' in part.caption
        with Image.open(io.BytesIO(part.png)) as frame:
            assert frame.info['source_sha256']==hashlib.sha256(raw).hexdigest()
            assert frame.info['source_part']==f'{i}/5'
            total+=frame.width
    assert total==16800 + 4*128
    with pytest.raises(ValueError,match='prd_document_embedded_image_size_limit'):
        wiki.read_wiki_material('approved')
    assert not wiki._split_panorama.get()


def test_large_prd_keeps_input_and_decoded_size_guards():
    for size in [(20001, 1700), (20500, 1024), (17500, 10), (4100, 4100)]:
        with pytest.raises(ValueError,match='prd_document_size_limit'):
            wiki._clean_png(encode(Image.new('L',size)),split_large=True)
