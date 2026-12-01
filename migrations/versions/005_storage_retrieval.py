"""Cloud capacity preferences and local retrieval indexes."""
from alembic import op

revision = "005"
down_revision = "004"


def upgrade():
    for sql in (
        "CREATE TABLE capacity_preferences (id INTEGER PRIMARY KEY CHECK (id=1), enabled INTEGER NOT NULL DEFAULT 1, warn_percent INTEGER NOT NULL DEFAULT 85, min_gib REAL NOT NULL DEFAULT 2)",
        "INSERT INTO capacity_preferences(id) VALUES(1)",
        "CREATE TABLE capacity_history (checked INTEGER PRIMARY KEY, total INTEGER NOT NULL, used INTEGER NOT NULL, available INTEGER NOT NULL, reserve INTEGER NOT NULL)",
        "ALTER TABLE workspace_entries ADD COLUMN printer_id TEXT",
        "ALTER TABLE workspace_entries ADD COLUMN evidence TEXT",
        "CREATE INDEX ix_samples_device_time ON samples(device,ts)",
        "CREATE INDEX ix_entries_printer ON workspace_entries(printer_id,id)",
        "CREATE VIRTUAL TABLE journal_search USING fts5(body, content='workspace_entries',content_rowid='id',tokenize='unicode61')",
        "INSERT INTO journal_search(journal_search) VALUES('rebuild')",
        """CREATE TRIGGER entries_ai AFTER INSERT ON workspace_entries BEGIN
           INSERT INTO journal_search(rowid,body) VALUES(new.id,new.body); END""",
        """CREATE TRIGGER entries_ad AFTER DELETE ON workspace_entries BEGIN
           INSERT INTO journal_search(journal_search,rowid,body) VALUES('delete',old.id,old.body); END""",
        """CREATE TRIGGER entries_au AFTER UPDATE OF body ON workspace_entries BEGIN
           INSERT INTO journal_search(journal_search,rowid,body) VALUES('delete',old.id,old.body);
           INSERT INTO journal_search(rowid,body) VALUES(new.id,new.body); END""",
        "CREATE TABLE guide_chunks (id INTEGER PRIMARY KEY, slug TEXT UNIQUE NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL, body TEXT NOT NULL, embedding BLOB, model TEXT)",
        "CREATE VIRTUAL TABLE guide_search USING fts5(title,body,content='guide_chunks',content_rowid='id')",
    ):
        op.execute(sql)


def downgrade():
    for sql in ("DROP TABLE guide_search","DROP TABLE guide_chunks","DROP TRIGGER entries_ai","DROP TRIGGER entries_ad",
                "DROP TRIGGER entries_au","DROP TABLE journal_search","DROP INDEX ix_entries_printer",
                "DROP INDEX ix_samples_device_time","ALTER TABLE workspace_entries DROP COLUMN evidence","ALTER TABLE workspace_entries DROP COLUMN printer_id",
                "DROP TABLE capacity_history","DROP TABLE capacity_preferences"):
        op.execute(sql)
