from types import SimpleNamespace
from unittest.mock import patch
import httpx2

from pyzotero.zotero import Zotero

from zotero_cli.backend import ZoteroBackend


def test_sync_and_search_with_mock_zotero_api(tmp_path, monkeypatch):
    monkeypatch.setattr('zotero_cli.backend.click.get_app_dir', lambda _: str(tmp_path))
    monkeypatch.setattr('zotero_cli.backend.load_config', lambda: {
        'zotcli.api_key': 'synthetic', 'zotcli.library_id': '123',
        'zotcli.note_format': 'markdown', 'zotcli.sync_method': 'local',
    })

    class FakeZotero:
        def __init__(self, **kwargs):
            self.links = {}
            self.request = SimpleNamespace(headers={'last-modified-version': '7'})

        def top(self, **kwargs):
            return [{'data': {'key': 'ABCD1234', 'title': 'Deep Learning',
                              'abstractNote': 'Synthetic abstract'},
                     'meta': {'creatorSummary': 'Example'}}]

    monkeypatch.setattr('zotero_cli.backend.Zotero', FakeZotero)
    backend = ZoteroBackend()
    assert backend.synchronize() == 1
    results = list(backend.search('Deep'))
    assert len(results) == 1
    assert results[0].key == 'ABCD1234'
    assert backend._index.library_version == 7
    other = ZoteroBackend(library_id='456')
    assert list(other.search('Deep')) == []
    backend._zot.top = lambda **kwargs: []
    assert backend.synchronize() == 0
    assert list(backend.search('Deep')) == []


def test_sync_follows_next_link_even_when_last_url_differs(tmp_path, monkeypatch):
    monkeypatch.setattr('zotero_cli.backend.click.get_app_dir', lambda _: str(tmp_path))
    monkeypatch.setattr('zotero_cli.backend.load_config', lambda: {
        'zotcli.api_key': 'synthetic', 'zotcli.library_id': '123',
        'zotcli.note_format': 'markdown', 'zotcli.sync_method': 'local',
    })
    calls = []
    def handle(request):
        calls.append(str(request.url))
        page = len(calls)
        item = {'data': {'key': 'ABCD123' + str(page), 'title': 'Page ' + str(page)}, 'meta': {}}
        headers = {'last-modified-version': '7'}
        if page == 1:
            headers['link'] = '<https://api.zotero.org/users/123/items/top?start=100>; rel="next", <https://api.zotero.org/users/123/items/top?start=100>; rel="last"'
        return httpx2.Response(200, headers=headers, json=[item], request=request)
    client = httpx2.Client(transport=httpx2.MockTransport(handle))
    monkeypatch.setattr('zotero_cli.backend.Zotero', lambda **kw: Zotero(client=client, **kw))
    backend = ZoteroBackend()
    assert backend.synchronize() == 2
    assert len(calls) == 2
    assert {item.key for item in backend.search('Page')} == {'ABCD1231', 'ABCD1232'}


def test_sync_follows_next_when_last_link_missing(tmp_path, monkeypatch):
    monkeypatch.setattr('zotero_cli.backend.click.get_app_dir', lambda _: str(tmp_path))
    monkeypatch.setattr('zotero_cli.backend.load_config', lambda: {
        'zotcli.api_key': 'synthetic', 'zotcli.library_id': '123',
        'zotcli.note_format': 'markdown', 'zotcli.sync_method': 'local',
    })
    calls = []
    def handle(request):
        calls.append(str(request.url))
        page = len(calls)
        item = {'data': {'key': 'EFGH123' + str(page), 'title': 'Page ' + str(page)}, 'meta': {}}
        headers = {'last-modified-version': '7'}
        if page == 1:
            headers['link'] = '<https://api.zotero.org/users/123/items/top?start=100>; rel="next"'
        return httpx2.Response(200, headers=headers, json=[item], request=request)
    client = httpx2.Client(transport=httpx2.MockTransport(handle))
    monkeypatch.setattr('zotero_cli.backend.Zotero', lambda **kw: Zotero(client=client, **kw))
    backend = ZoteroBackend()
    assert backend.synchronize() == 2
    assert len(calls) == 2
