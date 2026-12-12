#!/usr/bin/env python3
"""Явный baseline public: новые PK допустимы, исчезновение исходных — ошибка."""
import argparse
import copy
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
TABLES = {'dialogs': 'id', 'messages': 'id, dialog_id', 'topics': 'id, dialog_id'}
SQL = "BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY;\nSELECT json_build_object(\n  'object', json_build_object('cluster', (SELECT system_identifier::text FROM pg_control_system()),\n    'database', current_database(), 'database_oid', (SELECT oid::text FROM pg_database WHERE datname=current_database()), 'schema', 'public'),\n  'captured_at', statement_timestamp(), 'tables', json_build_object(%s));\nCOMMIT;" % ','.join(("'%s', (SELECT json_build_object('count', count(*), 'keys', coalesce(json_agg(json_build_array(%s)), '[]'::json)) FROM public.%s)" % (table, keys, table) for table, keys in TABLES.items()))

def snapshot():
    result = subprocess.run(['sudo', '-u', 'postgres', 'psql', '-X', '-qAt', '-v', 'ON_ERROR_STOP=1', '-d', 'telegram_summarizer', '-c', SQL], capture_output=True, text=True, check=True)
    return json.loads(result.stdout)

def validate(data):
    obj = data['object']
    if not set(obj) == {'cluster', 'database', 'database_oid', 'schema'}:
        raise ValueError('неполный объект baseline')
    if not all((isinstance(v, str) and v for v in obj.values())):
        raise ValueError('невалидный объект')
    if not (obj['database'] == 'telegram_summarizer' and obj['schema'] == 'public'):
        raise ValueError('другой объект')
    if not datetime.fromisoformat(data['captured_at']).tzinfo is not None:
        raise ValueError('время без часового пояса')
    if not set(data['tables']) == set(TABLES):
        raise ValueError('неполный список таблиц')
    for table, columns in TABLES.items():
        entry = data['tables'][table]
        keys = entry['keys']
        if not (type(entry['count']) is int and entry['count'] >= 0):
            raise ValueError('невалидный count')
        if not (isinstance(keys, list) and len(keys) == entry['count']):
            raise ValueError('count не совпадает с PK')
        if not all((isinstance(k, list) and len(k) == len(columns.split(',')) and all((type(v) is int for v in k)) for k in keys)):
            raise ValueError('невалидный PK')
        if not len({tuple(k) for k in keys}) == len(keys):
            raise ValueError('повтор PK')

def compare(before, after):
    validate(before)
    validate(after)
    if not before['object'] == after['object']:
        raise ValueError('объект БД отличается от baseline')
    for table in TABLES:
        old, new = (before['tables'][table], after['tables'][table])
        if not new['count'] >= old['count']:
            raise ValueError(f'{table}: count уменьшился')
        missing = set(map(tuple, old['keys'])) - set(map(tuple, new['keys']))
        if not not missing:
            raise ValueError(f'{table}: исчезло {len(missing)} исходных PK')

def self_test():
    base = {'object': {'cluster': '1', 'database': 'telegram_summarizer', 'database_oid': '2', 'schema': 'public'}, 'captured_at': '2026-12-11T08:00:00+00:00', 'tables': {t: {'count': 1, 'keys': [[1] if t == 'dialogs' else [1, 2]]} for t in TABLES}}
    compare(base, base)
    grown = copy.deepcopy(base)
    grown['tables']['messages'] = {'count': 2, 'keys': [[1, 2], [2, 2]]}
    compare(base, grown)
    for changed in (None, 'missing', 'count', 'pk', 'object'):
        bad = copy.deepcopy(base)
        if changed is None:
            bad = {}
        elif changed == 'missing':
            del bad['tables']['messages']
        elif changed == 'count':
            bad['tables']['messages'] = {'count': 0, 'keys': []}
        elif changed == 'pk':
            bad['tables']['messages']['keys'] = [[9, 2]]
        else:
            bad['object']['cluster'] = 'other'
        try:
            compare(base, bad)
        except (AssertionError, KeyError, TypeError, ValueError):
            continue
        raise AssertionError(f'пропущена ошибка: {changed}')
    print('self-test: PASS (рост, падение, удаление PK, неверный объект/baseline)')

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', type=Path, help='явно снять baseline; существующий файл не перезаписывается')
    parser.add_argument('--baseline', default=os.environ.get('TG_ARCHIVE_BASELINE'))
    parser.add_argument('--self-test', action='store_true')
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if args.capture:
        data = snapshot()
        validate(data)
        with args.capture.open('x', encoding='utf-8') as stream:
            os.chmod(args.capture, 384)
            json.dump(data, stream)
        print(f"baseline: {args.capture}; {data['object']}; {data['captured_at']}")
        return
    if not args.baseline:
        raise ValueError('задайте TG_ARCHIVE_BASELINE: автоматическое создание запрещено')
    before = json.loads(Path(args.baseline).read_text())
    validate(before)
    after = snapshot()
    compare(before, after)
    print(f"baseline: {args.baseline}; {before['object']}; {before['captured_at']}")
    for table in TABLES:
        print(f"{table}: baseline={before['tables'][table]['count']}, now={after['tables'][table]['count']}; исходные PK сохранены")
if __name__ == '__main__':
    try:
        main()
    except (AssertionError, KeyError, TypeError, ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f'FAIL: {error}')
        raise SystemExit(1)
