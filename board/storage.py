import re
import sqlite3
from contextlib import contextmanager

from catalog.terminals import BusinessError

_DEMO_SCHEMA = '''
CREATE TABLE IF NOT EXISTS classroom_flags (
    name TEXT PRIMARY KEY NOT NULL
)'''


def open_database(path):
    db = sqlite3.connect(path, isolation_level=None, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    return db


@contextmanager
def _transaction(db, begin):
    db.execute(begin)
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise


def read_transaction(db):
    return _transaction(db, 'BEGIN')


def write_transaction(db):
    return _transaction(db, 'BEGIN IMMEDIATE')


def ensure_schema(db, schemas):
    with write_transaction(db):
        for schema in (*schemas, _DEMO_SCHEMA):
            db.execute(schema)


def migrate_legacy_certificates(db, new_schema):
    """旧库的 certificates 表不含双路签件列，按新定义重建并保全原签件。"""
    with write_transaction(db):
        columns = {row['name'] for row in db.execute('PRAGMA table_info(certificates)')}
        if not columns or 'round_id' in columns:
            return
        db.execute('ALTER TABLE certificates RENAME TO certificates_legacy')
        db.execute(new_schema)
        db.execute('''
            INSERT INTO certificates (id, attempt_id, round_id, instruction_id, attempt_snapshot, round_snapshot)
            SELECT id, attempt_id, NULL, instruction_id, attempt_snapshot, NULL FROM certificates_legacy
            ''')
        db.execute('DROP TABLE certificates_legacy')


def has_demo_seed(db):
    return db.execute("SELECT 1 FROM classroom_flags WHERE name='demo_seed'").fetchone() is not None


def mark_demo_seed(db):
    db.execute("INSERT INTO classroom_flags VALUES ('demo_seed')")


def public_id(prefix, number):
    return f'{prefix}-{number}'


def record_id(value, prefix):
    if not isinstance(value, str) or re.fullmatch(rf'{prefix}-[1-9][0-9]{{0,18}}', value) is None:
        raise BusinessError(404, '查无此原号。')
    number = int(value[len(prefix) + 1:])
    if number > 2**63 - 1:
        raise BusinessError(404, '查无此原号。')
    return number
