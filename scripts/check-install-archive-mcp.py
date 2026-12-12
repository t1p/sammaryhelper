#!/usr/bin/env python3
"""Локальная проверка установщика; живые конфиги не меняются."""
import importlib.util
import json
from pathlib import Path
import tempfile
import tomllib

spec = importlib.util.spec_from_file_location('installer', Path(__file__).with_name('install-archive-mcp.py'))
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
entry = m.build_server_entry(repo_root=Path('/repo'), python_bin=Path('/python'), accounts='prod:1')
assert entry['env']['TG_ARCHIVE_CHATS_FILE'] == '/repo/lazgram_sync/chats.json'
assert 'TG_ARCHIVE_DB_PASSWORD' not in entry['env']
assert entry['env']['LAZGRAM_PROFILE'] == 'prod'
assert entry['env']['TG_ARCHIVE_CACHE_ACCOUNT_KEY'] == 'igor'
with tempfile.TemporaryDirectory() as folder:
    for suffix in ('json', 'toml'):
        path = Path(folder) / ('config.' + suffix)
        if suffix == 'json':
            path.write_text(json.dumps({'other': 42, 'mcpServers': {'lazgram': {'command': 'keep'}}}))
            load = lambda: json.loads(path.read_text())
            key = 'mcpServers'
        else:
            path.write_text('# keep comment\nother = 42\n[mcp_servers.lazgram]\ncommand = "keep"\n')
            load = lambda: tomllib.loads(path.read_text())
            key = 'mcp_servers'
        initial = path.read_bytes()
        def write(**options):
            m.write_target('test', [path], entry, dry_run=options.get('dry_run', False), create=False, uninstall=options.get('uninstall', False))
        write(dry_run=True)
        assert path.read_bytes() == initial
        write()
        current = load()
        assert current['other'] == 42 and current[key]['lazgram'] == {'command': 'keep'}
        assert current[key]['tg-archive'] == entry
        backups = list(path.parent.glob(path.name + '.bak-*'))
        assert len(backups) == 1 and backups[0].read_bytes() == initial
        assert path.stat().st_mode & 0o777 == 0o600
        installed = path.read_bytes()
        write()
        assert path.read_bytes() == installed
        assert len(list(path.parent.glob(path.name + '.bak-*'))) == 1
        write(uninstall=True)
        assert 'tg-archive' not in load()[key] and load()[key]['lazgram']['command'] == 'keep'
        if suffix == 'toml':
            assert '# keep comment' in path.read_text()
    broken = Path(folder)/'broken.json'
    broken.write_text('{broken')
    try:
        m.write_target('test', [broken], entry, dry_run=False, create=False, uninstall=False)
    except ValueError:
        pass
    else:
        raise AssertionError('invalid JSON accepted')
    assert broken.read_text() == '{broken'
print('PASS: JSON/TOML dry-run/install/idempotence/uninstall/backup/0600/lazgram preservation/invalid input')
