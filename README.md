# zotero-cli

A command-line client for Zotero. This project is a security-focused fork of [jbaiter/zotero-cli](https://github.com/jbaiter/zotero-cli). It retains the original MIT licence and history.

**Status:** The fork has local tests, but its current Zotero API integration has not yet been verified against a live account. Back up your library before you test note edits.

## Requirements

- Python 3.9 or newer
- [Pandoc](https://pandoc.org/installing.html), available on your PATH
- A supported system keyring, such as macOS Keychain
- A Zotero API key

On macOS, install Pandoc with `brew install pandoc`. Install this fork in an isolated environment:

```sh
uv tool install 'git+https://github.com/acagamic/zotero-cli.git@security-modernization'
```

## Configure

Create a key at <https://www.zotero.org/settings/keys/new>. Give it only the permissions you need. A read-only key supports search and reading. Note creation and editing require write access. Do not paste the key into shell commands or share it in chat.

```sh
zotcli configure
```

The CLI hides the key and WebDAV password prompts. It stores those secrets in your configured system keyring, not in the configuration file. After you enter the API key, select your personal library or a group library from the list. The CLI retrieves the library ID for you. WebDAV requires HTTPS and does not follow redirects. Configuration also builds a local index, so it contacts Zotero and stores library metadata locally.

The original version stored credentials in plaintext. If you used it, revoke the old Zotero key and any exposed WebDAV password. Remove the old secrets from the configuration file before use. This fork rejects legacy plaintext configuration instead of silently importing it. The configuration file location depends on your operating system; on macOS, look under `~/Library/Application Support/zotcli/`.

## Commands

```sh
zotcli --help
zotcli sync
zotcli query "deep learning"
zotcli read "deep learning"
zotcli add-note "deep learning"
zotcli edit-note ITEMKEY
zotcli export-note ITEMKEY
```

Set `VISUAL` to choose your editor. Notes use Pandoc for conversion. The `read --with-note`, `add-note`, and `edit-note` commands can change your Zotero library. If a note upload fails, the CLI writes a private, uniquely named temporary backup and reports its location. Remove that file when you no longer need it.

## Development

```sh
uv venv --python 3.12
uv pip install --python .venv/bin/python -e . pytest
.venv/bin/python -m pytest
```

Tests use synthetic data. They do not verify a real Zotero account, WebDAV server, or Keychain interaction.
