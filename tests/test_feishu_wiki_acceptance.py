import os
import unittest
from unittest.mock import patch

from task_server.services import feishu_wiki_acceptance as wiki


class WikiAcceptance(unittest.TestCase):
    def setUp(self):
        env = dict(MIDSCENE_FEISHU_DOCS_HOST='company.feishu.cn', FEISHU_DOCS_APP_ID='test',
                   FEISHU_DOCS_APP_SECRET='only-a-fixture')
        ctx = patch.dict(os.environ, env, clear=True)
        ctx.start()
        self.addCleanup(ctx.stop)
        self.url = 'https://company.feishu.cn/wiki/Abc123?from=copy'

    def test_reads_linked_document_and_preserves_paragraphs(self):
        with patch.object(wiki, '_api', side_effect=[
            {'tenant_access_token':'t'}, {'data':{'node':{'obj_type':'docx','obj_token':'D123'}}},
            {'data':{'content':'标题\n第一条\n\n第二条'}}]) as api:
            self.assertEqual(wiki.read_wiki_clauses({'link':self.url}), ['标题\n第一条\n第二条'])
            self.assertIn('token=Abc123', api.call_args_list[1].args[0])
            self.assertIn('/docx/v1/documents/D123/raw_content', api.call_args_list[2].args[0])

    def test_other_tenant_and_unavailable_content_never_become_requirements(self):
        with patch.object(wiki, '_api') as api:
            for url in ['https://other.feishu.cn/wiki/X','https://company.feishu.cn@other.example/wiki/X',
                        'http://company.feishu.cn/wiki/X']:
                with self.assertRaisesRegex(ValueError,'scope'):
                    wiki.read_wiki_clauses(url)
            api.assert_not_called()
        with self.assertRaisesRegex(ValueError,'limit'):
            wiki._clauses('中'*18001)
        with self.assertRaisesRegex(ValueError,'empty'):
            wiki._clauses('  ')

    def test_no_credentials_or_document_access(self):
        with patch.dict(os.environ, {'FEISHU_DOCS_APP_SECRET':''}), self.assertRaisesRegex(ValueError,'credentials'):
            wiki.read_wiki_clauses(self.url)
        with patch.object(wiki, '_api', side_effect=[{'tenant_access_token':'t'},
                {'data':{'node':{'obj_type':'sheet','obj_token':'ABC'}}}]), self.assertRaisesRegex(ValueError,'type'):
            wiki.read_wiki_clauses(self.url)

    def test_personal_identity_reads_only_approved_documents_without_bot_token(self):
        env = {'MIDSCENE_FEISHU_DOCS_IDENTITY':'user','MIDSCENE_FEISHU_DOCS_USER_DOCUMENTS':'wiki/Abc123'}
        with patch.dict(os.environ,env), patch.object(wiki,'_personal_get',create=True,side_effect=[
                {'data':{'node':{'obj_type':'docx','obj_token':'D123'}}}, {'data':{'content':'拼图正文'}}]) as get, patch.object(wiki,'_api') as bot:
            self.assertEqual(wiki.read_wiki_clauses(self.url),['拼图正文'])
            with self.assertRaisesRegex(ValueError,'scope'):
                wiki.read_wiki_clauses('https://company.feishu.cn/wiki/Other')
            self.assertEqual(get.call_count,2)
            bot.assert_not_called()

    def test_personal_login_failure_does_not_fall_back(self):
        env={'MIDSCENE_FEISHU_DOCS_IDENTITY':'user','MIDSCENE_FEISHU_DOCS_USER_DOCUMENTS':'wiki/Abc123'}
        with patch.dict(os.environ,env), patch.object(wiki,'_personal_get',create=True,side_effect=ValueError('prd_document_user_authorization_required')),patch.object(wiki,'_api') as bot:
            with self.assertRaisesRegex(ValueError,'user_authorization'):
                wiki.read_wiki_clauses(self.url)
            bot.assert_not_called()

    def test_cli_encodes_query_parameters_and_excludes_service_secrets(self):
        import subprocess
        import json
        with patch.object(wiki.subprocess,'run',return_value=subprocess.CompletedProcess([],0,b'{"ok":true,"identity":"user","data":{}}',b'')) as run:
            wiki._personal_get('/wiki/v2/spaces/get_node?token=Abc123')
            args = run.call_args.args[0]
            self.assertEqual(args[3],'/open-apis/wiki/v2/spaces/get_node')
            self.assertEqual(json.loads(args[args.index('--params')+1]),{'token':'Abc123'})
            self.assertEqual(args[args.index('--as')+1],'user')
            self.assertNotIn('FEISHU_DOCS_APP_SECRET',run.call_args.kwargs['env'])

    def test_cli_rejects_application_identity_in_personal_mode(self):
        import subprocess
        with patch.object(wiki.subprocess,'run',return_value=subprocess.CompletedProcess([],0,b'{"ok":true,"identity":"bot","data":{}}',b'')):
            with self.assertRaisesRegex(ValueError,'rejected'):
                wiki._personal_get('/docx/v1/documents/A/raw_content')


class EmbeddedPRDTest(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {
            'MIDSCENE_FEISHU_DOCS_HOST': 'company.feishu.cn',
            'MIDSCENE_FEISHU_DOCS_IDENTITY': 'user',
            'MIDSCENE_FEISHU_DOCS_USER_DOCUMENTS': 'wiki/Approved',
        })
        self.env.start()
        self.addCleanup(self.env.stop)

    def read(self, *, deny_sheet=False, exported_rows=()):
        pages = {
            '/wiki/v2/spaces/get_node?token=Approved': {'node': {'obj_type': 'docx', 'obj_token': 'Doc'}},
            '/docx/v1/documents/Doc/raw_content': {'content': '活动规则\n弹窗触达规则\n按自然周计数'},
            '/docx/v1/documents/Doc/blocks?page_size=100': {
                'items': [
                    {'block_id': 'Root', 'block_type': 1, 'children': ['Heading', 'Sheet', 'Image']},
                    {'block_id': 'Heading', 'block_type': 3, 'heading1': {
                        'elements': [{'text_run': {'content': '弹窗触达规则'}}],
                    }},
                    {'block_id': 'Sheet', 'block_type': 30, 'sheet': {'token': 'Book_Tab'}},
                ],
                'has_more': True, 'page_token': 'next',
            },
            '/docx/v1/documents/Doc/blocks?page_size=100&page_token=next': {
                'items': [{'block_id': 'Image', 'block_type': 27, 'image': {'token': 'Photo'}}],
                'has_more': False,
            },
            '/sheets/v2/spreadsheets/Book/values/Tab?valueRenderOption=FormattedValue': {
                'valueRange': {'values': [['条件', '预期'], ['自然周成功打印 7 个', '活动期间仅弹窗一次']]},
            },
        }

        def get(path):
            if deny_sheet and path.startswith('/sheets/'):
                raise ValueError('prd_document_access_denied')
            return {'data': pages[path]}

        def export(document):
            self.assertEqual(document, 'Doc')
            if not exported_rows:
                raise ValueError('prd_document_access_denied')
            return exported_rows

        with patch.object(wiki, '_personal_get', side_effect=get), patch.object(
                wiki, '_personal_image', return_value=b'image-bytes') as image, patch.object(
                wiki, '_personal_export_spreadsheets', create=True, side_effect=export):
            result = wiki.read_wiki_material('https://company.feishu.cn/wiki/Approved')
        if result.images:
            image.assert_called_once_with('Photo')
        return result

    def test_sheet_and_image_are_materials_from_the_approved_document(self):
        result = self.read()
        self.assertIn('活动期间仅弹窗一次', '\n'.join(result.clauses))
        self.assertEqual(len(result.images), 1)
        self.assertIn('弹窗触达规则', result.images[0].caption)
        self.assertEqual(result.images[0].png, b'image-bytes')

    def test_unreadable_sheet_cannot_be_counted_as_read_prd(self):
        with self.assertRaisesRegex(ValueError, 'prd_document_embedded_sheet_access_denied'):
            self.read(deny_sheet=True)

    def test_parent_document_export_restores_verified_worksheet_without_sheet_scope(self):
        seen = self.read(deny_sheet=True, exported_rows=[[['当周首次达到 7 个', '只触达一次']]])
        self.assertIn('当周首次达到 7 个 ｜ 只触达一次', '\n'.join(seen.clauses))
        self.assertEqual(len(seen.images), 1)

    def test_export_reads_the_ole_workbook_in_document_order(self):
        from io import BytesIO
        from zipfile import ZipFile

        office_rel = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
        package_rel = 'http://schemas.openxmlformats.org/package/2006/relationships'
        spreadsheet = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
        workbook_bytes = BytesIO()
        with ZipFile(workbook_bytes, 'w') as x:
            x.writestr('xl/workbook.xml', f'<workbook xmlns="{spreadsheet}" xmlns:r="{office_rel}">'
                       '<sheets><sheet name="触达" r:id="sheet1"/></sheets></workbook>')
            x.writestr('xl/_rels/workbook.xml.rels', f'<Relationships xmlns="{package_rel}">'
                       '<Relationship Id="sheet1" Target="worksheets/sheet1.xml"/></Relationships>')
            x.writestr('xl/worksheets/sheet1.xml', f'<worksheet xmlns="{spreadsheet}"><sheetData>'
                       '<row r="1"><c r="A1" t="inlineStr"><is><t>达标</t></is></c>'
                       '<c r="C1"><v>7</v></c></row></sheetData></worksheet>')
        document_bytes = BytesIO()
        with ZipFile(document_bytes, 'w') as doc:
            doc.writestr('word/document.xml', f'<doc xmlns:r="{office_rel}" xmlns:o="urn:schemas-microsoft-com:office:office">'
                         '<o:OLEObject r:id="embed"/></doc>')
            doc.writestr('word/_rels/document.xml.rels', f'<Relationships xmlns="{package_rel}">'
                         '<Relationship Id="embed" Target="embeddings/Worksheet.xlsx"/></Relationships>')
            doc.writestr('word/embeddings/Worksheet.xlsx', workbook_bytes.getvalue())
        self.assertEqual(wiki._exported_worksheet_rows(document_bytes.getvalue()), [[['达标', '', '7']]])

    def test_sheet_header_is_context_and_not_a_business_rule(self):
        for header in (['模块', '具体规则'], ['场景', '产品规则', '图示'],
                       ['操作', '点击后的行为', '结果反馈'],
                       ['模块', '展示内容与生成规则', '图中示例', '', '']):
            rows = [header, ['活动时段', '到月底截止']]
            self.assertEqual(wiki._table_clauses(rows, '电子表格'), [
                '【PRD 电子表格 第 2 行】活动时段 ｜ 到月底截止',
            ])
        self.assertEqual(wiki._table_clauses([['条件', '到月底截止']], '电子表格'), [
            '【PRD 电子表格 第 1 行】条件 ｜ 到月底截止',
        ])
