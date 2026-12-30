import pytest
from task_server.services import requirement_visual as visual

def test_page_lists_business_frames_and_repeated_names():
    page={'id':'1:1','type':'CANVAS','children':[
        {'id':'2:1','type':'FRAME','name':'入口','absoluteBoundingBox':{'width':390,'height':844},
         'children':[{'type':'TEXT','characters':'华容道'}]},
        {'id':'2:2','type':'FRAME','name':'入口','absoluteBoundingBox':{'width':1194,'height':834}},
        {'id':'2:3','type':'FRAME','name':'隐藏','visible':False,'absoluteBoundingBox':{'width':390,'height':844}}]}
    frames=visual.frame_choices(page)
    assert [f['id'] for f in frames]==['2:1','2:2']
    assert frames[1]['width']==1194

def test_link_must_be_official():
    with pytest.raises(ValueError):visual.target('https://other.example/design/abc?node-id=2-3')
    assert visual.target('https://www.figma.com/design/abc?node-id=2-3')==('abc','2:3')

def test_history_keeps_private_evidence(tmp_path,monkeypatch):
    monkeypatch.setattr(visual.design,'_root',lambda:tmp_path)
    key=visual.save('one',{'scope':'scope','job':'first'},b'fig',b'live')
    assert visual.result('one',key)['scope']=='scope'
    assert visual.recent('two','scope')==[]
    with pytest.raises(visual.design.Missing):visual.result('two',key)

def test_report_ignores_javascript_containing_fake_dump(tmp_path,monkeypatch):
    import json
    monkeypatch.setattr(visual.config,'REPORT_DIR',str(tmp_path))
    dump={'executions':[{'tasks':[{'subType':'Assert','uiContext':{'screenshot':{'id':'sample'}},'param':{'dataDemand':'首页可见'}}]}]}
    (tmp_path/'own.html').write_text("""<script>let template='<script type="midscene_web_dump"'+n+'>';</script>"""
            +'<script type="midscene_web_dump" data-group-id="a">'+json.dumps(dump)+'</script>')
    assert visual.report_steps({'report_url':'/reports/own.html'})==[{'id':'sample','label':'首页可见'}]


def test_launch_identifies_edition_across_steps(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(visual.config, 'REPORT_DIR', str(tmp_path))
    def action(action_type, param, sid):
        return {'subType': action_type, 'param': param, 'uiContext': {'screenshot': {'id': sid}}}
    dump = {'executions': [
        {'tasks': [action('Launch', {'uri': 'com.kfb.model'}, 'launch')]},
        {'tasks': [action('Assert', {'prompt': '拼图'}, 'phone'),
                   action('Launch', {'uri': 'com.kfb.model.hd'}, 'hd-launch'),
                   action('Assert', {}, 'hd'), action('Launch', {'uri': 'other.app'}, 'other')]}]}
    (tmp_path / 'editions.html').write_text('<script type="midscene_web_dump">' + json.dumps(dump) + '</script>')
    rows = visual.report_steps({'report_url': '/reports/editions.html'})
    assert [row.get('app_edition') for row in rows] == ['手机版','手机版','HD 平板版','HD 平板版', None]


def test_mismatched_figma_is_rejected_before_export():
    hd = visual.design_edition('mTqhy1AQBFFZiELl01ww8b')
    phone = visual.design_edition('2jTQVOVDORiU3yQlQQBsoJ')
    assert hd == 'HD 平板版' and phone == '手机版'
    for design, app in [(hd, phone), (phone, hd)]:
        with pytest.raises(ValueError, match='请选择同一端'):
            visual.check_editions(design, app)
    visual.check_editions(phone, phone)
    assert visual.design_edition('unregistered') is None


def test_compare_rejects_hd_file_for_phone_job_before_model(monkeypatch):
    from contextlib import nullcontext
    monkeypatch.setattr(visual.design, '_db', lambda: nullcontext(None))
    monkeypatch.setattr(visual.design, '_source', lambda *args: (None, {'title':'拼图'}))
    monkeypatch.setattr(visual, 'job_record', lambda *args: {})
    monkeypatch.setattr(visual, 'report_steps', lambda *args: ({'app_edition':'手机版'}, b'screenshot'))
    monkeypatch.setattr(visual, 'boards', lambda *args: pytest.fail('should stop before exporting a board'))
    with pytest.raises(ValueError, match='设计稿为HD 平板版，此步骤执行的是手机版'):
        visual.compare('owner', 'user', {'source':'s','environment':'正式','job':'j','step':'s',
                                        'link':'https://www.figma.com/design/mTqhy1AQBFFZiELl01ww8b/'})


def test_apple_launch_and_dump_isolation(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(visual.config, 'REPORT_DIR', str(tmp_path))

    def shot(sid):
        return {'subType': 'Assert', 'uiContext': {'screenshot': {'id': sid}}}

    def launch(bundle):
        return {'subType': 'Launch', 'param': {'uri': bundle}}

    def dump(*actions):
        return '<script type="midscene_web_dump">' + json.dumps({'executions': [{'tasks': actions}]}) + '</script>'

    (tmp_path / 'nps.html').write_text(
        dump(launch('com.kfb.3d'), shot('iPhone'), shot('shared')) +
        dump(shot('unknown'), launch('com.kfb.3dhd'), shot('iPad'), shot('shared')))
    job = {'report_url': '/reports/nps.html'}
    rows = visual.report_steps(job)
    assert {r['id']: r.get('app_edition') for r in rows} == {
        'iPhone': '手机版', 'unknown': None, 'iPad': 'HD 平板版', 'shared': None}
    assert visual.report_steps(dict(job, target_package='com.kfb.3dhd'))[0].get('app_edition') is None


def test_mixed_figma_file_scopes_each_frame(monkeypatch):
    def frame(idx, name):
        return {'type': 'FRAME', 'name': name, 'id': f'1:{idx}', 'absoluteBoundingBox': {'width': 800, 'height': 900}}

    page = {'type': 'CANVAS', 'name': '问卷（App、Pad）', 'children': [
        {'type': 'SECTION', 'name': '平板', 'children': [frame(1, '弹窗'), frame(2, 'iPhone')]},
        frame(3, '手机版'), frame(4, '入口')]}
    monkeypatch.setattr(visual.figma, 'figma_api_json', lambda *a: {'document': page, 'version': 'rev'})
    actual = visual.boards('https://www.figma.com/design/shared')['boards']
    assert [b['design_edition'] for b in actual] == ['HD 平板版', None, '手机版', None]
    registered = visual.boards('https://www.figma.com/design/2jTQVOVDORiU3yQlQQBsoJ')['boards']
    assert registered[0]['design_edition'] is None


@pytest.mark.parametrize('board_app', [None, 'HD 平板版'])
def test_server_rejects_unverified_or_conflicting_board_even_if_client_claims_match(monkeypatch, board_app):
    from contextlib import nullcontext
    monkeypatch.setattr(visual.design, '_db', lambda: nullcontext(None))
    monkeypatch.setattr(visual.design, '_source', lambda *args: (None, {'title': '首页'}))
    monkeypatch.setattr(visual, 'job_record', lambda *args: {})
    monkeypatch.setattr(visual, 'report_steps', lambda *args: ({'app_edition': '手机版'}, b'shot'))
    board = {'id': '1:2', 'design_edition': board_app}
    monkeypatch.setattr(visual, 'boards', lambda *a: {'file': 'abc', 'version': 'one', 'boards': [board]})
    monkeypatch.setattr(visual.figma, 'figma_api_json', lambda *a: pytest.fail('exported an unverified pair'))
    with pytest.raises(ValueError, match='端'):
        visual.compare('owner', 'user', {'source': 's', 'environment': '测试', 'job': 'j', 'step': 's',
                       'link': 'https://www.figma.com/design/abc/', 'version': 'one', 'board': '1:2',
                       'design_edition': '手机版'})


def test_unidentified_step_or_board_never_passes():
    for pair in [(None, None), ('手机版', None), (None, 'HD 平板版')]:
        with pytest.raises(ValueError, match='端'):
            visual.check_editions(*pair)


def test_mixed_page_has_no_default_edition_for_unlabelled_frames():
    page = {'type': 'CANVAS', 'name': 'NPS（APP、Pad）', 'children': [
        {'type': 'FRAME', 'name': label, 'id': str(idx), 'absoluteBoundingBox': {'width': 390, 'height': 844}}
        for idx, label in enumerate(('弹窗', '手机版', '平板版', '手机和平板'))]}
    boards = visual.frame_choices(page, '2jTQVOVDORiU3yQlQQBsoJ')
    assert [row['design_edition'] for row in boards] == [None, '手机版', None, None]


def test_comparison_evidence_persists_board_scope(tmp_path, monkeypatch):
    from contextlib import nullcontext
    import io
    from PIL import Image
    image = io.BytesIO()
    Image.new('RGB', (200, 300)).save(image, 'PNG')
    blob = image.getvalue()
    monkeypatch.setattr(visual.design, '_root', lambda: tmp_path)
    monkeypatch.setattr(visual.design, '_db', lambda: nullcontext(None))
    monkeypatch.setattr(visual.design, '_source', lambda *a: (None, {'title': '问卷'}))
    monkeypatch.setattr(visual, 'job_record', lambda *a: {'job_id': 'j', 'report_url': '/reports/own.html'})
    monkeypatch.setattr(visual, 'report_steps', lambda *a: ({'id': 's', 'app_edition': 'HD 平板版'}, blob))
    monkeypatch.setattr(visual.figma, 'figma_api_json', lambda path, opts: (
        {'images': {'1:2': 'https://example.invalid/board'}} if path.startswith('/images/') else
        {'version': 'one', 'document': {'id': '1:2', 'name': 'iPad问卷', 'type': 'FRAME',
                                       'absoluteBoundingBox': {'width': 200, 'height': 300}}}))
    monkeypatch.setattr(visual.figma, '_urlopen_bytes', lambda *a, **kw: blob)
    monkeypatch.setattr(visual.model, 'dashscope_vl_model', lambda: 'test')
    monkeypatch.setattr(visual.model, '_call', lambda *a, **kw: (
        dict(matches=['问卷标题'], differences=[], unverified=[]), {}, 'offline'))
    key = visual.compare('owner', 'user', {'source': 's', 'environment': '测试', 'job': 'j', 'step': 's',
                         'link': 'https://www.figma.com/design/shared/', 'version': 'one', 'board': '1:2'})['id']
    assert visual.result('owner', key, images=True)['design_edition'] == 'HD 平板版'
    assert visual.recent('owner', 's')[0]['design_edition'] == 'HD 平板版'
