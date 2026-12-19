"""Offline #15 reference model. SQLite owns the entire synthetic namespace.

A database indexing Android paths cannot serialize third-party filesystem
changes. Run equivalent conflicts against each proposed device backend.
"""
from contextlib import closing
from dataclasses import astuple, dataclass, replace
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4


@dataclass(frozen=True)
class Intent:
    # Versions represent opaque, non-reusable identity tokens from confirmation.
    parent: str
    parent_version: int
    name: str
    version: int
    destination: tuple[str, int, str] | None = None  # None means delete

    def digest(self):
        return sha256(json.dumps(astuple(self)).encode()).hexdigest()


def apply(db, intent):
    parents = [(intent.parent, intent.parent_version)]
    if intent.destination:
        parents.append(intent.destination[:2])
    for parent in parents:
        if not db.execute('SELECT 1 FROM parents WHERE name=? AND version=?', parent).fetchone():
            return False
    source = intent.parent, intent.name, intent.version
    if intent.destination is None:
        return db.execute('DELETE FROM files WHERE parent=? AND name=? AND version=?', source).rowcount
    target, _, name = intent.destination
    # Unique (parent, name) rejects collisions within the writer transaction.
    return db.execute('UPDATE OR IGNORE files SET parent=?, name=? '
                      'WHERE parent=? AND name=? AND version=?', (target, name, *source)).rowcount


def commit(store, ticket, intent):
    with closing(sqlite3.connect(store)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        receipt = db.execute('SELECT digest, result FROM receipts WHERE ticket=?', (ticket,)).fetchone()
        if receipt:
            if receipt[0] != intent.digest():
                raise ValueError('ticket bound to another intent')
            return receipt[1]
        result = 'committed' if apply(db, intent) else 'conflict'
        db.execute('INSERT INTO receipts VALUES (?,?,?)', (ticket, intent.digest(), result))
        return result


def prepare(journal, intent):
    ticket = uuid4().hex
    with closing(sqlite3.connect(journal)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS pending(slot INTEGER PRIMARY KEY, ticket, digest)')
        db.execute('INSERT INTO pending VALUES (1,?,?)', (ticket, intent.digest()))
    return ticket


def recover(journal, store):
    # Reopen both databases. Never retry a mutation to discover its result.
    with closing(sqlite3.connect(journal)) as db, db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT ticket, digest FROM pending').fetchone()
        if not row:
            return 'idle'
        with closing(sqlite3.connect(store)) as backend:
            receipt = backend.execute('SELECT result FROM receipts WHERE ticket=? AND digest=?', row).fetchone()
        if not receipt or receipt[0] not in ('committed', 'conflict'):
            return 'unknown'
        db.execute('DELETE FROM pending WHERE slot=1')
        return receipt[0]


class ConditionalMutationTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.store = Path(scratch.name) / 'namespace.db'
        self.journal = Path(scratch.name) / 'client.db'
        self.db = sqlite3.connect(self.store, isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE parents(name TEXT PRIMARY KEY, version INTEGER UNIQUE);
            CREATE TABLE files(parent TEXT, name TEXT, version INTEGER UNIQUE, data BLOB,
                               PRIMARY KEY(parent, name));
            CREATE TABLE receipts(ticket TEXT PRIMARY KEY, digest TEXT, result TEXT);
            INSERT INTO parents VALUES ('A',1), ('B',2);
            INSERT INTO files VALUES ('A','item',3,X'01'), ('B','occupied',4,X'02');
        """)
        self.delete = Intent('A', 1, 'item', 3)
        self.rename = replace(self.delete, destination=('A', 1, 'renamed'))
        self.move = replace(self.delete, destination=('B', 2, 'item'))

    def files(self):
        return self.db.execute('SELECT * FROM files ORDER BY version').fetchall()

    def conflict(self, intent):
        before = self.files()
        ticket = prepare(self.journal, intent)
        self.assertEqual(commit(self.store, ticket, intent), 'conflict')
        self.assertEqual(recover(self.journal, self.store), 'conflict')
        self.assertEqual(self.files(), before)

    def test_same_name_same_bytes_replacement(self):
        self.db.execute('UPDATE files SET version=5 WHERE version=3')
        for intent in (self.delete, self.rename, self.move):
            self.conflict(intent)

    def test_parent_replaced_with_same_children(self):
        self.db.execute("UPDATE parents SET version=6 WHERE name='A'")
        for intent in (self.delete, self.rename, self.move):
            self.conflict(intent)

    def test_destination_parent_replaced(self):
        self.db.execute("UPDATE parents SET version=6 WHERE name='B'")
        self.conflict(self.move)

    def test_destination_created_after_confirmation(self):
        self.db.execute("INSERT INTO files VALUES ('A','renamed',5,X'03'), ('B','item',6,X'04')")
        for intent in (self.rename, self.move):
            self.conflict(intent)

    def test_successful_rename_and_move(self):
        for intent, name in [(self.rename, ('A', 'renamed')),
                             (replace(self.move, name='renamed'), ('B', 'item'))]:
            ticket = prepare(self.journal, intent)
            self.assertEqual(commit(self.store, ticket, intent), 'committed')
            self.assertEqual(recover(self.journal, self.store), 'committed')
            self.assertEqual(self.files()[0], (*name, 3, b'\x01'))

    def test_no_receipt_blocks_another_request_after_restart(self):
        prepare(self.journal, self.delete)
        self.assertEqual(recover(self.journal, self.store), 'unknown')
        with self.assertRaises(sqlite3.IntegrityError):
            prepare(self.journal, self.rename)
        self.assertEqual(len(self.files()), 2)

    def test_lost_reply_does_not_delete_a_later_replacement(self):
        ticket = prepare(self.journal, self.delete)
        commit(self.store, ticket, self.delete)  # Drop the reply.
        self.db.execute("INSERT INTO files VALUES ('A','item',5,X'01')")
        before = self.files()
        self.assertEqual(recover(self.journal, self.store), 'committed')
        self.assertEqual(recover(self.journal, self.store), 'idle')
        self.assertEqual(commit(self.store, ticket, self.delete), 'committed')
        with self.assertRaises(ValueError):
            commit(self.store, ticket, self.rename)
        self.assertEqual(self.files(), before)


if __name__ == '__main__':
    unittest.main()
