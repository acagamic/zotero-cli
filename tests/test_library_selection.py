from unittest.mock import Mock

import click
import pytest
import requests

from click.testing import CliRunner

from zotero_cli.cli import cli
from zotero_cli.backend import ZoteroBackend


def test_configure_discovers_and_selects_group(monkeypatch):
    from zotero_cli import cli as module
    calls = []
    def get(url, **kwargs):
        calls.append((url, kwargs))
        response = Mock(status_code=200, links={})
        if url.endswith('/keys/current'):
            response.json.return_value = {'userID': 42, 'username': 'Ada', 'access': {'user': {'library': True}}}
        else:
            response.json.return_value = [{'id': 88, 'data': {'name': 'Research group'}}]
        return response
    saved = []
    backend = Mock()
    backend.synchronize.return_value = 0
    monkeypatch.setattr(module.requests, 'get', get)
    monkeypatch.setattr(module, 'save_config', lambda config: saved.append(dict(config)))
    monkeypatch.setattr(module, 'ZoteroBackend', Mock(return_value=backend))
    monkeypatch.setattr(module.pypandoc, 'get_pandoc_formats', lambda: (['markdown'], []))
    result = CliRunner().invoke(cli, ['configure'], input='fake-secret\n1\n1\n0\n')
    assert result.exit_code == 0, result.output
    assert 'Research group' in result.output
    assert 'Ada' in result.output
    assert 'fake-secret' not in result.output
    assert saved[0]['library_id'] == '88'
    assert saved[0]['library_type'] == 'group'
    module.ZoteroBackend.assert_called_once_with('fake-secret', '88', 'group')
    assert all(kwargs['headers']['Zotero-API-Key'] == 'fake-secret' for _, kwargs in calls)
    assert all('fake-secret' not in url for url, _ in calls)
    assert all(kwargs['allow_redirects'] is False for _, kwargs in calls)


def test_backend_uses_configured_group_type(tmp_path, monkeypatch):
    from zotero_cli import backend as module
    monkeypatch.setattr(module.click, 'get_app_dir', lambda _: str(tmp_path))
    monkeypatch.setattr(module, 'load_config', lambda: {
        'zotcli.api_key': 'fake', 'zotcli.library_id': '88',
        'zotcli.library_type': 'group', 'zotcli.note_format': 'markdown',
    })
    factory = Mock()
    monkeypatch.setattr(module, 'Zotero', factory)
    ZoteroBackend()
    assert factory.call_args.kwargs['library_type'] == 'group'


def test_library_pagination_and_safe_names(monkeypatch):
    from zotero_cli import cli as module
    def get(url, **kwargs):
        response = Mock(status_code=200, links={})
        if url.endswith('/keys/current'):
            response.json.return_value = {'userID': 42, 'username': 'Ada', 'access': {'user': {'library': True}}}
        elif 'start=100' in url:
            response.json.return_value = [{'id': 90, 'data': {'name': 'Second'}}]
        else:
            response.json.return_value = [{'id': 88, 'data': {'name': '\x1b[31mGroup'}}]
            response.links = {'next': {'url': 'https://api.zotero.org/users/42/groups?start=100'}}
        return response
    monkeypatch.setattr(module.requests, 'get', get)
    libraries = module.discover_libraries('fake-secret')
    assert [value for value, _ in libraries] == [('user', '42'), ('group', '88'), ('group', '90')]
    assert '\x1b' not in libraries[1][1]


def test_pagination_never_sends_key_to_other_host(monkeypatch):
    from zotero_cli import cli as module
    calls = []
    def get(url, **kwargs):
        calls.append(url)
        response = Mock(status_code=200, links={})
        if url.endswith('/keys/current'):
            response.json.return_value = {'userID': 42, 'username': 'Ada', 'access': {'user': {'library': True}}}
        else:
            response.json.return_value = []
            response.links = {'next': {'url': 'https://evil.example/users/42/groups'}}
        return response
    monkeypatch.setattr(module.requests, 'get', get)
    with pytest.raises(click.ClickException, match='pagination'):
        module.discover_libraries('fake-secret')
    assert calls == ['https://api.zotero.org/keys/current', 'https://api.zotero.org/users/42/groups']


def test_discovery_errors_do_not_disclose_key(monkeypatch):
    from zotero_cli import cli as module
    def get(*args, **kwargs):
        raise requests.ConnectionError('fake-secret')
    monkeypatch.setattr(module.requests, 'get', get)
    result = CliRunner().invoke(cli, ['configure'], input='fake-secret\n')
    assert result.exit_code != 0
    assert 'fake-secret' not in result.output
    assert 'fake-secret' not in str(result.exception)


def test_group_only_key_and_failed_auth(monkeypatch):
    from zotero_cli import cli as module
    def get(url, **kwargs):
        response = Mock(status_code=200, links={})
        response.json.return_value = ({'userID': 42, 'access': {}} if url.endswith('/keys/current')
                                      else [{'id': 88, 'data': {'name': 'Group'}}])
        return response
    monkeypatch.setattr(module.requests, 'get', get)
    assert module.discover_libraries('fake-secret')[0][0] == ('group', '88')
    monkeypatch.setattr(module.requests, 'get', lambda *a, **kw: Mock(status_code=403))
    with pytest.raises(click.ClickException, match='HTTP 403'):
        module.discover_libraries('fake-secret')


def test_legacy_config_defaults_to_personal_library(tmp_path, monkeypatch):
    from zotero_cli import backend as module
    monkeypatch.setattr(module.click, 'get_app_dir', lambda _: str(tmp_path))
    monkeypatch.setattr(module, 'load_config', lambda: {'zotcli.api_key': 'fake',
                        'zotcli.library_id': '42', 'zotcli.note_format': 'markdown'})
    factory = Mock()
    monkeypatch.setattr(module, 'Zotero', factory)
    ZoteroBackend()
    assert factory.call_args.kwargs['library_type'] == 'user'
