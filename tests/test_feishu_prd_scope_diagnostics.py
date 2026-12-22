"""PRD reference diagnostics never read a blocked document or change the allowlist."""
import os

import pytest

from task_server.services import feishu_wiki_acceptance as wiki


@pytest.fixture(autouse=True)
def isolated_reader(monkeypatch):
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_HOST', 'company.feishu.cn')
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_IDENTITY', 'user')
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_USER_DOCUMENTS', 'wiki/Approved docx/Other')

    def no_request(*args, **kwargs):
        pytest.fail('Reference verification must not make a remote request')

    for name in ('_personal_get', '_api', '_app_token'):
        monkeypatch.setattr(wiki, name, no_request)


@pytest.mark.parametrize('link', [
    None, {}, 'https://[bad/wiki/Approved', 'http://company.feishu.cn/wiki/Approved',
    'https://company.feishu.cn/wiki/', 'https://company.feishu.cn/sheets/Approved',
    'https://company.feishu.cn@other.feishu.cn/wiki/Approved',
    'https://company.feishu.cn:443/wiki/Approved', 'https://company.feishu.cn/wiki/Ap\nproved',
    'https://company.feishu.cn/docx/Abc%2F123',
])
def test_bad_reference_does_not_suggest_registering_a_document(link):
    with pytest.raises(ValueError, match='^prd_document_scope_link_invalid$'):
        wiki.read_wiki_clauses(link)


@pytest.mark.parametrize('identity', ['user', 'app'])
def test_wrong_tenant_is_not_a_missing_document(identity, monkeypatch):
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_IDENTITY', identity)
    with pytest.raises(ValueError, match='^prd_document_scope_host_mismatch$'):
        wiki.read_wiki_clauses({'link': 'https://other.feishu.cn/wiki/Approved?from=copy'})


@pytest.mark.parametrize('host', ['', 'company.other.org'])
def test_unconfigured_tenant_is_a_platform_issue(host, monkeypatch):
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_HOST', host)
    with pytest.raises(ValueError, match='^prd_document_scope_host_unconfigured$'):
        wiki.read_wiki_clauses('https://company.feishu.cn/wiki/Approved')


@pytest.mark.parametrize('reference', ['wiki/Other', 'docx/Approved', 'wiki/approved'])
def test_unapproved_personal_document_stays_blocked(reference):
    before = os.environ['MIDSCENE_FEISHU_DOCS_USER_DOCUMENTS']
    with pytest.raises(ValueError, match='^prd_document_out_of_scope$'):
        wiki.read_wiki_clauses({'url': 'https://company.feishu.cn/' + reference})
    assert os.environ['MIDSCENE_FEISHU_DOCS_USER_DOCUMENTS'] == before


def test_approved_link_and_app_identity_stay_supported(monkeypatch):
    assert wiki.wiki_reference({'link': 'https://COMPANY.feishu.cn/wiki/Approved/?from=copy'}) == (
        'user', 'wiki', 'Approved')
    assert wiki.wiki_reference({'url': 'https://company.feishu.cn/docx/Other'}) == ('user', 'docx', 'Other')
    monkeypatch.setenv('MIDSCENE_FEISHU_DOCS_IDENTITY', 'app')
    assert wiki.wiki_reference('https://company.feishu.cn/docx/Unlisted') == ('app', 'docx', 'Unlisted')
