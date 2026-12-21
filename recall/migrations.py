"""Offline, backup-first SQLite format upgrades for restore reconciliation."""

import sqlite3
from contextlib import closing
from pathlib import Path

V1 = """
CREATE TABLE jobs(
 reference TEXT PRIMARY KEY, tenant TEXT NOT NULL, audience TEXT NOT NULL, restore TEXT NOT NULL,
 packet BLOB NOT NULL, creator TEXT NOT NULL, opened INTEGER NOT NULL, state TEXT NOT NULL,
 reviewer TEXT, deadline INTEGER, operator TEXT, receipt BLOB,
 UNIQUE(tenant,audience,restore));
CREATE TABLE order_copy(ref TEXT REFERENCES jobs(reference), invoice TEXT, owner TEXT, fingerprint TEXT, PRIMARY KEY(ref,invoice));
CREATE TABLE search_copy(ref TEXT PRIMARY KEY REFERENCES jobs(reference),document BLOB NOT NULL);
CREATE TABLE applied(ref TEXT REFERENCES jobs(reference),store TEXT,actor TEXT NOT NULL,stamp INTEGER,PRIMARY KEY(ref,store));
PRAGMA user_version=1;
"""
UPGRADES = {
    2: (
        "CREATE TABLE heads(tenant TEXT,audience TEXT,reference TEXT REFERENCES jobs(reference),frozen INTEGER NOT NULL,anchor TEXT,confirmed TEXT REFERENCES jobs(reference),PRIMARY KEY(tenant,audience))",
        "UPDATE jobs SET state='archived'",
        "INSERT INTO heads SELECT tenant,audience,NULL,1,NULL,NULL FROM jobs GROUP BY tenant,audience",
        "CREATE INDEX states ON jobs(tenant,audience,state)",
    )
}
CURRENT = max(UPGRADES)
SCHEMA = (
    V1
    + "".join(sql + ";" for target in range(2, CURRENT + 1) for sql in UPGRADES[target])
    + f"PRAGMA user_version={CURRENT};"
)


def version(db: sqlite3.Connection) -> int:
    return int(db.execute("PRAGMA user_version").fetchone()[0])


def validate(db: sqlite3.Connection) -> None:
    if (
        db.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
        or db.execute("PRAGMA foreign_key_check").fetchone() is not None
        or db.execute("SELECT service FROM config").fetchone()[0] != "erasure-recall/v1"
    ):
        raise ValueError("incompatible database")


def upgrade(path: Path, backup: Path) -> int:
    """Use with service stopped. Lock out writers and back up via a separate reader."""
    from .service import open_db

    with closing(open_db(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        validate(db)
        original = version(db)
        if original == CURRENT:
            return original
        if not 1 <= original < CURRENT:
            raise ValueError("unsupported database version")
        backup.touch(mode=0o600, exist_ok=False)
        with closing(open_db(path)) as reader, closing(open_db(backup)) as dst:
            reader.backup(dst)
            validate(dst)
            if version(dst) != original:
                raise ValueError("invalid pre-upgrade backup")
            dst.execute("PRAGMA journal_mode=DELETE")
        for target in range(original + 1, CURRENT + 1):
            for statement in UPGRADES[target]:
                db.execute(statement)
            db.execute(f"PRAGMA user_version={target}")
        db.execute("DELETE FROM pending")
        validate(db)
        db.commit()
        return version(db)
