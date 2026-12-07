import os
import sys
import tempfile
import uuid
import keyring
try:
    import configparser
except ImportError:
    import ConfigParser as configparser
try:
    UNICODE_EXISTS = bool(type(unicode))
except NameError:
    unicode = lambda s: str(s)
from collections import namedtuple

import click

APP_NAME = "zotcli"
SECRET_FIELDS = ('api_key', 'webdav_pass')


def _check_keyring():
    if sys.platform == 'darwin':
        from keyring.backends.macOS import Keyring
        if not isinstance(keyring.get_keyring(), Keyring):
            raise RuntimeError('macOS Keychain backend is required')

Item = namedtuple("Item", ("key", "creator", "title", "abstract", "date", "citekey"))


def _get_config_path():
    return os.path.join(click.get_app_dir(APP_NAME), 'config.ini')


def load_config():
    """ Load configuration from application directory.

    :returns:           Configuration
    :rtype:             (flat) dict
    """
    cfg_path = _get_config_path()
    if not os.path.exists(cfg_path):
        raise ValueError("Could not find configuration file. Please run "
                         "`zotcli configure` to perform the first-time "
                         "setup.")
    os.chmod(os.path.dirname(cfg_path), 0o700)
    parser = configparser.RawConfigParser()
    parser.read([cfg_path])
    if parser.has_section('zotcli') and any(parser.has_option('zotcli', name) for name in SECRET_FIELDS):
        raise ValueError('Legacy configuration contains plaintext credentials. Revoke them, remove the secrets, and run zotcli configure.')
    _check_keyring()
    rv = {}
    for section in parser.sections():
        for key, value in parser.items(section):
            rv['%s.%s' % (section, key)] = value
    for name in SECRET_FIELDS:
        reference = rv.pop('zotcli.' + name + '_reference', None)
        value = keyring.get_password(APP_NAME, reference or name) if reference or not rv.get('zotcli.credential_set') else None
        if value:
            rv['zotcli.' + name] = value
    return rv


def save_config(cfgdata):
    """ Save configuration to application directory.

    :param cfgdata: Configuration
    :type cfgdata:  (flat) dict
    """
    cfg_path = _get_config_path()
    cfg_dir = os.path.dirname(cfg_path)
    _check_keyring()
    os.makedirs(cfg_dir, mode=0o700, exist_ok=True)
    os.chmod(cfg_dir, 0o700)
    cfg = configparser.RawConfigParser()
    cfg.add_section("zotcli")
    cfg.set('zotcli', 'credential_set', '1')
    secrets = {}
    for key, value in cfgdata.items():
        if key in SECRET_FIELDS:
            reference = key + '-' + uuid.uuid4().hex
            secrets[reference] = str(value)
            cfg.set('zotcli', key + '_reference', reference)
        else:
            cfg.set("zotcli", key, str(value))
    fd, temporary = tempfile.mkstemp(prefix='.config-', dir=cfg_dir)
    written = []
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as fp:
            cfg.write(fp)
        for reference, value in secrets.items():
            keyring.set_password(APP_NAME, reference, value)
            written.append(reference)
        os.replace(temporary, cfg_path)
    except Exception:
        for reference in written:
            try:
                keyring.delete_password(APP_NAME, reference)
            except Exception:
                pass
        raise
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
