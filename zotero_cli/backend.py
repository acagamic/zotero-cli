import codecs
import hashlib
import json
import logging
import os
import re
import sys
import tempfile
import time
import urllib
try:
    import urlparse
except ImportError:
    import urllib.parse as urlparse
try:
    urlencode = urllib.urlencode
except AttributeError:
    urlencode = urlparse.urlencode
import zipfile
try:
    from cStringIO import StringIO
except ImportError:
    # Python 3
    from io import BytesIO as StringIO


import click
import pypandoc
import requests
from pathlib import Path
from pyzotero.zotero import Zotero


from zotero_cli.common import APP_NAME, Item, load_config
from zotero_cli.index import SearchIndex

from io import open

IS_PY3 = sys.version_info > (2,)
TEMP_DIR = Path(tempfile.mkdtemp(prefix='zotcli'))
MAX_ARCHIVE_BYTES = 128 * 1024 * 1024
MAX_ATTACHMENT_BYTES = 512 * 1024 * 1024
DATA_PAT = re.compile(
    r'<div class="zotcli-note">.*?<p .*?title="([A-Za-z0-9+/=\n ]+)">.*?</div>',
    flags=re.DOTALL | re.MULTILINE)
CITEKEY_PAT = re.compile(r'^bibtex: (.*)$', flags=re.MULTILINE)
DATA_TMPL = """
    <div class="zotcli-note">
        <p xmlns="http://www.w3.org/1999/xhtml"
           id="zotcli-data" style="color: #cccccc;"
           xml:base="http://www.w3.org/1999/xhtml"
           title="{data}">
        (hidden zotcli data)
        </p>
    </div>
"""



def encode_blob(data):
    """ Encode a dictionary to a base64-encoded compressed binary blob.

    :param data:    data to encode into a blob
    :type data:     dict
    :returns:       The data as a compressed base64-encoded binary blob
    """
    blob_data = json.dumps(data).encode('utf8')
    for codec in ('zlib', 'base64'):
        blob_data = codecs.encode(blob_data, codec)
    return blob_data.replace(b'\n', b'')


def decode_blob(blob_data):
    """ Decode a base64-encoded, zlib-compressed binary blob to a dictionary.

    :param blob_data:   base64-encoded binary blob, contains zlib-compressed
                        JSON
    :type blob_data:    bytes
    :returns:           The original data as a dictionary
    """
    if IS_PY3:
        blob_data = blob_data.encode('utf8')
    for codec in ('base64', 'zlib'):
        blob_data = codecs.decode(blob_data, codec)
    return json.loads(blob_data.decode('utf8'))


class ZoteroBackend(object):
    @staticmethod
    def validate_webdav_url(url):
        parsed = urlparse.urlsplit(url)
        if parsed.scheme.lower() != 'https' or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError('WebDAV URL must use HTTPS and must not contain credentials.')


    def __init__(self, api_key=None, library_id=None, library_type=None,
                 autosync=False):
        """ Service class for communicating with the Zotero API.

        This is mainly a thin wrapper around :py:class:`pyzotero.zotero.Zotero`
        that handles things like transparent HTML<->[edit-formt] conversion.

        :param api_key:     API key for the Zotero API, will be loaded from
                            the configuration if not specified
        :param library_id:  Zotero library ID the API key is valid for, will
                            be loaded from the configuration if not specified
        :param library_type: Type of the library, can be 'user' or 'group'
        """
        self._logger = logging.getLogger()
        self.config = load_config()
        self.note_format = self.config['zotcli.note_format']
        self.storage_dir = self.config.get('zotcli.storage_dir')

        api_key = api_key or self.config.get('zotcli.api_key')
        library_id = library_id or self.config.get('zotcli.library_id')
        library_type = library_type or self.config.get('zotcli.library_type', 'user')
        if library_type not in ('user', 'group'):
            raise ValueError('Invalid Zotero library type.')

        if not api_key or not library_id:
            raise ValueError(
                "Please set your API key and library ID by running "
                "`zotcli configure` or pass them as command-line options.")
        identity = hashlib.sha256(('{}:{}'.format(library_type, library_id)).encode('utf-8')).hexdigest()
        idx_path = os.path.join(click.get_app_dir(APP_NAME), 'index-{}.sqlite'.format(identity))
        self._zot = Zotero(library_id=library_id, api_key=api_key,
                           library_type=library_type)
        self._index = SearchIndex(idx_path)
        sync_interval = self.config.get('zotcli.sync_interval', 300)
        since_last_sync = int(time.time()) - self._index.last_modified
        if autosync and since_last_sync >= int(sync_interval):
            click.echo("{} seconds since last sync, synchronizing."
                       .format(since_last_sync))
            num_updated = self.synchronize()
            click.echo("Updated {} items".format(num_updated))

    def synchronize(self):
        """ Update the local index to the latest library version. """
        new_items = tuple(self.items(since=0))
        version = int(self._zot.request.headers.get('last-modified-version'))
        self._index.index(new_items, version)
        return len(new_items)

    def search(self, query, limit=None):
        """ Search the local index for items.

        :param query:   A sqlite FTS4 query
        :param limit:   Maximum number of items to return
        :returns:       Generator that yields matching items.
        """
        return self._index.search(query, limit=limit)

    def items(self, query=None, limit=None, recursive=False, since=0):
        """ Get a list of all items in the library matching the arguments.

        :param query:   Filter items by this query string (targets author and
                        title fields)
        :type query:    str/unicode
        :param limit:   Limit maximum number of returned items
        :type limit:    int
        :param recursive: Include non-toplevel items (attachments, notes, etc)
                          in output
        :type recursive: bool
        :returns:       Generator that yields items
        """
        if limit is None:
            limit = 100
        query_args = {'since': since}
        if query:
            query_args['q'] = query
        if limit:
            query_args['limit'] = limit
        query_fn = self._zot.items if recursive else self._zot.top
        # NOTE: Normally we'd use the makeiter method of Zotero, but it seems
        #       to be broken at the moment, thus we call .follow ourselves
        items = query_fn(**query_args)
        last_url = self._zot.links.get('last')
        if last_url:
            while self._zot.links['self'] != last_url:
                items.extend(self._zot.follow())
        for it in items:
            matches = CITEKEY_PAT.finditer(it['data'].get('extra', ''))
            citekey = next((m.group(1) for m in matches), None)
            yield Item(key=it['data']['key'],
                       creator=it['meta'].get('creatorSummary'),
                       title=it['data'].get('title', "Untitled"),
                       abstract=it['data'].get('abstractNote'),
                       date=it['data'].get('date'),
                       citekey=citekey)

    def notes(self, item_id):
        """ Get a list of all notes for a given item.

        :param item_id:     ID/key of the item to get notes for
        :returns:           Notes for item
        """
        notes = self._zot.children(item_id, itemType="note")
        for note in notes:
            note['data']['note'] = self._make_note(note)
            yield note

    def attachments(self, item_id):
        """ Get a list of all attachments for a given item.

        If a zotero profile directory is specified in the configuration,
        a resolved local file path will be included, if the file exists.

        :param item_id:     ID/key of the item to get attachments for
        :returns:           Attachments for item
        """
        attachments = self._zot.children(item_id, itemType="attachment")
        if self.storage_dir:
            for att in attachments:
                if not att['data']['linkMode'].startswith("imported"):
                    continue
                key, filename = self.validate_attachment(att)
                storage = Path(self.storage_dir).resolve()
                root = (storage / key).resolve()
                fpath = (root / filename).resolve()
                if root.parent != storage or fpath.parent != root or not fpath.is_file():
                    continue
                att['data']['path'] = str(fpath)
        return attachments

    @staticmethod
    def validate_attachment(attachment):
        filename = attachment['data']['filename']
        key = attachment['key']
        if not filename or filename in ('.', '..') or os.path.basename(filename) != filename or '\\' in filename:
            raise ValueError('Invalid attachment filename')
        if not re.fullmatch(r'[A-Z0-9]{8}', key):
            raise ValueError('Invalid attachment key')
        return key, filename

    def get_attachment_path(self, attachment):
        if not attachment['data']['linkMode'].startswith("imported"):
            raise ValueError(
                "Attachment is not stored on server, cannot download!")
        key, filename = self.validate_attachment(attachment)
        storage_method = self.config['zotcli.sync_method']
        if storage_method == 'local':
            storage = Path(self.storage_dir).resolve()
            root = (storage / key).resolve()
            path = (root / filename).resolve()
            if root.parent != storage or path.parent != root or not path.is_file():
                raise ValueError('Invalid local attachment path')
            return path
        attachment_dir = TEMP_DIR/attachment['key']
        attachment_dir.mkdir(mode=0o700, exist_ok=True)
        out_path = attachment_dir/filename
        if out_path.exists():
            return out_path
        if storage_method == 'zotero':
            self._zot.dump(attachment['key'], filename=filename, path=str(attachment_dir))
            if not out_path.is_file():
                raise ValueError('Downloaded attachment is unavailable; snapshots are not supported')
            return out_path
        elif storage_method == 'webdav':
            user = self.config['zotcli.webdav_user']
            password = self.config['zotcli.webdav_pass']
            location = self.config['zotcli.webdav_path']
            self.validate_webdav_url(location)
            zip_url = "{}/zotero/{}.zip".format(
                location, attachment['key'])
            with requests.get(zip_url, auth=(user, password), timeout=30, allow_redirects=False, stream=True) as resp:
                if 300 <= resp.status_code < 400:
                    raise ValueError('WebDAV redirects are not allowed')
                resp.raise_for_status()
                with tempfile.TemporaryFile(dir=attachment_dir) as archive:
                    size = 0
                    for chunk in resp.iter_content(chunk_size=65536):
                        size += len(chunk)
                        if size > MAX_ARCHIVE_BYTES:
                            raise ValueError('WebDAV download exceeds size limit')
                        archive.write(chunk)
                    archive.seek(0)
                    with zipfile.ZipFile(archive) as zf:
                        matches = [item for item in zf.infolist() if item.filename == filename]
                        if len(matches) != 1 or matches[0].file_size > MAX_ATTACHMENT_BYTES:
                            raise ValueError('Invalid or oversized WebDAV attachment')
                        fd, tmp = tempfile.mkstemp(dir=attachment_dir, prefix='.download-')
                        try:
                            with os.fdopen(fd, 'wb') as target, zf.open(matches[0]) as source:
                                remaining = MAX_ATTACHMENT_BYTES
                                while True:
                                    chunk = source.read(min(65536, remaining + 1))
                                    if not chunk:
                                        break
                                    remaining -= len(chunk)
                                    if remaining < 0:
                                        raise ValueError('WebDAV attachment exceeds size limit')
                                    target.write(chunk)
                            os.replace(tmp, out_path)
                        finally:
                            if os.path.exists(tmp):
                                os.unlink(tmp)
        else:
            raise ValueError('Unsupported attachment storage method')
        return out_path

    def _make_note(self, note_data):
        """ Converts a note from HTML to the configured markup.

        If the note was previously edited with zotcli, the original markup
        will be restored. If it was edited with the Zotero UI, it will be
        converted from the HTML via pandoc.

        :param note_html:       HTML of the note
        :param note_version:    Library version the note was last edited
        :returns:               Dictionary with markup, format and version
        """
        note_html = note_data['data']['note']
        note_version = note_data['version']
        if "title=\"b'" in note_html:
            # Fix for badly formatted notes from an earlier version (see #26)
            note_html = re.sub(r'title="b\'(.*?)\'"', r'title="\1"', note_html)
            note_html = note_html.replace("\\n", "")
        # Visible server HTML is authoritative. Embedded legacy text may be stale.
        note_html = DATA_PAT.sub('', note_html)
        return {
            'format': self.note_format,
            'text': pypandoc.convert_text(note_html, self.note_format, format='html'),
            'version': note_version,
        }

    def _make_note_html(self, note_data):
        """ Converts the note's text to HTML and adds a dummy element that
            holds the original markup.

        :param note_data:   dict with text, format and version of the note
        :returns:           Note as HTML
        """
        extra_data = DATA_TMPL.format(
            data=encode_blob(note_data).decode('utf8'))
        html = pypandoc.convert_text(note_data['text'], 'html',
                                format=note_data['format'])
        return html + extra_data

    def create_note(self, item_id, note_text):
        """ Create a new note for a given item.

        :param item_id:     ID/key of the item to create the note for
        :param note_text:   Text of the note
        """
        try:
            note = self._zot.item_template('note')
            note_data = {'format': self.note_format,
                         'text': note_text,
                         'version': self._zot.last_modified_version(limit=1)+2}
            note['note'] = self._make_note_html(note_data)
            response = self._zot.create_items([note], item_id)
            if response.get('failed') or '0' not in response.get('successful', {}):
                raise ValueError('Zotero did not confirm note creation')
        except Exception:
            fd, backup = tempfile.mkstemp(prefix='zotcli-note-', suffix='.txt')
            with os.fdopen(fd, "w", encoding='utf-8') as fp:
                fp.write(note_text)
            raise click.ClickException('Could not create note. Backup: {}'.format(backup)) from None

    def save_note(self, note):
        """ Update an existing note.

        :param note:        The updated note
        """
        raw_data = note['data']['note']
        try:
            raw_data['version'] += 1
            note['data']['note'] = self._make_note_html(raw_data)
            self._zot.update_item(note).raise_for_status()
        except Exception:
            fd, backup = tempfile.mkstemp(prefix='zotcli-note-', suffix='.txt')
            with os.fdopen(fd, "w", encoding='utf-8') as fp:
                fp.write(raw_data['text'])
            raise click.ClickException('Could not update note. Backup: {}'.format(backup)) from None
