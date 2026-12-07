import os
import stat
import io
import zipfile
from unittest.mock import Mock

import pytest
import click
from click.testing import CliRunner

from zotero_cli import common
from zotero_cli.cli import cli
from zotero_cli.backend import ZoteroBackend


def test_config_keeps_secrets_in_keyring_and_private_file(tmp_path, monkeypatch):
    monkeypatch.setattr(common.click, 'get_app_dir', lambda _: str(tmp_path))
    secrets = {}
    monkeypatch.setattr(common.keyring, 'set_password', lambda service, name, value: secrets.__setitem__(name, value))
    monkeypatch.setattr(common.keyring, 'get_password', lambda service, name: secrets.get(name))
    old = os.umask(0o022)
    try:
        common.save_config({'library_id': '123', 'api_key': 'synthetic-key', 'webdav_pass': 'synthetic-password'})
    finally:
        os.umask(old)
    config = tmp_path / 'config.ini'
    assert stat.S_IMODE(tmp_path.stat().st_mode) == 0o700
    assert stat.S_IMODE(config.stat().st_mode) == 0o600
    assert 'synthetic-key' not in config.read_text()
    assert 'synthetic-password' not in config.read_text()
    assert common.load_config()['zotcli.api_key'] == 'synthetic-key'


def test_plaintext_legacy_credentials_are_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(common.click, 'get_app_dir', lambda _: str(tmp_path))
    (tmp_path / 'config.ini').write_text('[zotcli]\napi_key = synthetic-key\n')
    with pytest.raises(ValueError, match='plaintext'):
        common.load_config()


def test_macos_rejects_non_keychain_backend(tmp_path, monkeypatch):
    monkeypatch.setattr(common.click, 'get_app_dir', lambda _: str(tmp_path))
    monkeypatch.setattr(common.sys, 'platform', 'darwin')
    monkeypatch.setattr(common.keyring, 'get_keyring', lambda: object())
    with pytest.raises(RuntimeError, match='Keychain'):
        common.save_config({'api_key': 'synthetic-key'})
    assert not (tmp_path / 'config.ini').exists()


def test_reconfiguration_failure_keeps_old_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr(common.click, 'get_app_dir', lambda _: str(tmp_path))
    secrets = {}
    monkeypatch.setattr(common.keyring, 'set_password', lambda service, name, value: secrets.__setitem__(name, value))
    monkeypatch.setattr(common.keyring, 'get_password', lambda service, name: secrets.get(name))
    monkeypatch.setattr(common.keyring, 'delete_password', lambda service, name: secrets.pop(name))
    common.save_config({'library_id': 'old', 'api_key': 'old-key', 'webdav_path': 'https://example.org/a%20b'})
    def fail_replace(*args):
        raise OSError('synthetic failure')
    monkeypatch.setattr(common.os, 'replace', fail_replace)
    with pytest.raises(OSError):
        common.save_config({'library_id': 'new', 'api_key': 'new-key'})
    cfg = common.load_config()
    assert cfg['zotcli.api_key'] == 'old-key'
    assert cfg['zotcli.library_id'] == 'old'
    assert cfg['zotcli.webdav_path'] == 'https://example.org/a%20b'
    assert list(secrets.values()) == ['old-key']


def test_http_webdav_rejected():
    with pytest.raises(ValueError, match='HTTPS'):
        ZoteroBackend.validate_webdav_url('http://example.com')


def test_webdav_userinfo_rejected():
    with pytest.raises(ValueError, match='credentials'):
        ZoteroBackend.validate_webdav_url('https://user:password@example.com')


def test_failed_note_update_makes_private_unique_backups(tmp_path, monkeypatch):
    monkeypatch.setattr('zotero_cli.backend.tempfile.tempdir', str(tmp_path))
    backend = object.__new__(ZoteroBackend)
    backend._zot = Mock()
    backend._zot.update_item.side_effect = RuntimeError('synthetic secret')
    backend._make_note_html = lambda _: 'html'
    for _ in range(2):
        note = {'data': {'note': {'text': 'private note', 'version': 1}}}
        with pytest.raises(click.ClickException, match='Backup:') as exc:
            backend.save_note(note)
        assert 'synthetic secret' not in str(exc.value)
    files = list(tmp_path.glob('zotcli-note-*.txt'))
    assert len(files) == 2
    assert all(p.read_text() == 'private note' for p in files)
    assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in files)


def test_failed_note_conversion_preserves_text(tmp_path, monkeypatch):
    monkeypatch.setattr('zotero_cli.backend.tempfile.tempdir', str(tmp_path))
    backend = object.__new__(ZoteroBackend)
    backend._zot = Mock()
    backend._make_note_html = Mock(side_effect=RuntimeError('conversion failed'))
    note = {'data': {'note': {'text': 'private draft', 'version': 1}}}
    with pytest.raises(click.ClickException):
        backend.save_note(note)
    assert [p.read_text() for p in tmp_path.glob('zotcli-note-*.txt')] == ['private draft']


def test_http_update_failure_preserves_text(tmp_path, monkeypatch):
    monkeypatch.setattr('zotero_cli.backend.tempfile.tempdir', str(tmp_path))
    backend = object.__new__(ZoteroBackend)
    backend._zot = Mock()
    backend._zot.update_item.return_value.raise_for_status.side_effect = RuntimeError('HTTP 412')
    backend._make_note_html = Mock(return_value='html')
    note = {'data': {'note': {'text': 'private draft', 'version': 1}}}
    with pytest.raises(click.ClickException):
        backend.save_note(note)
    assert [p.read_text() for p in tmp_path.glob('zotcli-note-*.txt')] == ['private draft']


def test_zotero_partial_create_failure_preserves_text(tmp_path, monkeypatch):
    monkeypatch.setattr('zotero_cli.backend.tempfile.tempdir', str(tmp_path))
    backend = object.__new__(ZoteroBackend)
    backend.note_format = 'markdown'
    backend._zot = Mock()
    backend._zot.item_template.return_value = {}
    backend._zot.last_modified_version.return_value = 10
    backend._zot.create_items.return_value = {'failed': {'0': {'message': 'error'}}}
    backend._make_note_html = Mock(return_value='html')
    with pytest.raises(click.ClickException):
        backend.create_note('ABCD1234', 'private draft')
    assert [p.read_text() for p in tmp_path.glob('zotcli-note-*.txt')] == ['private draft']


def test_bad_attachment_path_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr('zotero_cli.backend.TEMP_DIR', tmp_path)
    backend = object.__new__(ZoteroBackend)
    backend.config = {'zotcli.sync_method': 'zotero'}
    with pytest.raises(ValueError, match='filename'):
        backend.get_attachment_path({'key': 'ABCD1234', 'data': {'linkMode': 'imported_file', 'filename': '../escape'}})


def test_webdav_download_is_bounded_and_atomic(tmp_path, monkeypatch):
    from zotero_cli import backend as module
    monkeypatch.setattr(module, 'TEMP_DIR', tmp_path)
    backend = object.__new__(ZoteroBackend)
    backend.config = {'zotcli.sync_method': 'webdav', 'zotcli.webdav_user': 'user',
                      'zotcli.webdav_pass': 'password', 'zotcli.webdav_path': 'https://example.org'}
    attachment = {'key': 'ABCD1234', 'data': {'linkMode': 'imported_file', 'filename': 'note.pdf'}}
    content = io.BytesIO()
    with zipfile.ZipFile(content, 'w') as zf:
        zf.writestr('note.pdf', b'hello')
    response = Mock()
    response.status_code = 200
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    response.iter_content.return_value = [content.getvalue()]
    monkeypatch.setattr(module.requests, 'get', lambda *args, **kwargs: response)
    monkeypatch.setattr(module, 'MAX_ARCHIVE_BYTES', 1)
    with pytest.raises(ValueError, match='size limit'):
        backend.get_attachment_path(attachment)
    assert not (tmp_path / 'ABCD1234' / 'note.pdf').exists()
    monkeypatch.setattr(module, 'MAX_ARCHIVE_BYTES', 1024)
    assert backend.get_attachment_path(attachment).read_bytes() == b'hello'


def test_local_attachment_cannot_escape_storage(tmp_path):
    backend = object.__new__(ZoteroBackend)
    backend.config = {'zotcli.sync_method': 'local'}
    backend.storage_dir = str(tmp_path)
    with pytest.raises(ValueError, match='filename'):
        backend.get_attachment_path({'key': 'ABCD1234', 'data': {'linkMode': 'imported_file', 'filename': '../escape'}})


def test_corrupt_webdav_archive_does_not_leave_cache(tmp_path, monkeypatch):
    from zotero_cli import backend as module
    monkeypatch.setattr(module, 'TEMP_DIR', tmp_path)
    backend = object.__new__(ZoteroBackend)
    backend.config = {'zotcli.sync_method': 'webdav', 'zotcli.webdav_user': 'user',
                      'zotcli.webdav_pass': 'password', 'zotcli.webdav_path': 'https://example.org'}
    attachment = {'key': 'ABCD1234', 'data': {'linkMode': 'imported_file', 'filename': 'note.pdf'}}
    content = io.BytesIO()
    with zipfile.ZipFile(content, 'w', compression=zipfile.ZIP_STORED) as zf:
        zf.writestr('note.pdf', b'hello')
    corrupted = content.getvalue().replace(b'hello', b'jello', 1)
    response = Mock()
    response.status_code = 200
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    response.iter_content.return_value = [corrupted]
    monkeypatch.setattr(module.requests, 'get', lambda *args, **kwargs: response)
    with pytest.raises(zipfile.BadZipFile):
        backend.get_attachment_path(attachment)
    assert list((tmp_path / 'ABCD1234').iterdir()) == []


def test_help_works_without_credentials():
    result = CliRunner().invoke(cli, ['--help'])
    assert result.exit_code == 0
    assert 'configure' in result.output


def test_python3_pandoc_round_trip():
    instance = object.__new__(ZoteroBackend)
    instance.note_format = 'markdown'
    note = {'format': 'markdown', 'text': '**hello**', 'version': 1}
    html = instance._make_note_html(note)
    assert '<strong>hello</strong>' in html
    assert instance._make_note({'data': {'note': html}, 'version': 1})['text'].strip() == '**hello**'


def test_visible_note_wins_over_stale_embedded_text():
    backend = object.__new__(ZoteroBackend)
    backend.note_format = 'markdown'
    html = backend._make_note_html({'format': 'markdown', 'text': 'old', 'version': 10})
    html = html.replace('<p>old</p>', '<p>new</p>')
    result = backend._make_note({'data': {'note': html}, 'version': 10})
    assert result['text'].strip() == 'new'
