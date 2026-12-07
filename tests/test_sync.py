from types import SimpleNamespace
from unittest.mock import patch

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
