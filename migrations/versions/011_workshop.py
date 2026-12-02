"""Permanent print runs, workshop inventory, control receipts and diagnostic evidence."""

from alembic import op

revision = "011"
down_revision = "010"


def upgrade():
    op.execute("""CREATE TABLE print_runs(
        id INTEGER PRIMARY KEY, device TEXT NOT NULL REFERENCES devices(id), started REAL NOT NULL,
        ended REAL, updated REAL NOT NULL, task TEXT, filename TEXT, state TEXT NOT NULL,
        progress REAL, notes TEXT NOT NULL DEFAULT '', photo BLOB, resonance TEXT)""")
    op.execute(
        "CREATE UNIQUE INDEX one_active_run ON print_runs(device) WHERE ended IS NULL"
    )
    op.execute("CREATE INDEX runs_device ON print_runs(device,id DESC)")
    op.execute(
        "CREATE TABLE run_cursor(id INTEGER PRIMARY KEY, report INTEGER NOT NULL)"
    )
    op.execute("INSERT INTO run_cursor VALUES(1,0)")
    op.execute("""CREATE TABLE run_trace(run INTEGER NOT NULL, minute INTEGER NOT NULL, nozzle REAL, bed REAL,
        PRIMARY KEY(run,minute))""")
    op.execute(
        """CREATE TABLE run_events(id INTEGER PRIMARY KEY, run INTEGER NOT NULL, ts REAL NOT NULL, detail TEXT NOT NULL)"""
    )
    op.execute("""CREATE TABLE workshop_spools(id INTEGER PRIMARY KEY, name TEXT NOT NULL, material TEXT NOT NULL,
        colour TEXT NOT NULL, grams REAL NOT NULL, price_kg REAL NOT NULL, device TEXT, slot TEXT,
        UNIQUE(device,slot))""")
    op.execute("""CREATE TABLE spool_use(run INTEGER NOT NULL, spool INTEGER NOT NULL, grams REAL NOT NULL,
        cost REAL NOT NULL, PRIMARY KEY(run,spool))""")
    op.execute(
        """CREATE TABLE plates(transfer TEXT PRIMARY KEY, device TEXT NOT NULL, preview TEXT NOT NULL)"""
    )
    op.execute("""CREATE TABLE printer_actions(id INTEGER PRIMARY KEY, device TEXT NOT NULL, action TEXT NOT NULL,
        created REAL NOT NULL, state TEXT NOT NULL, run INTEGER, plate TEXT, task TEXT, filename TEXT, start_data TEXT)""")
    op.execute(
        """CREATE UNIQUE INDEX pending_action ON printer_actions(device) WHERE state IN ('queued','claimed')"""
    )
    op.execute("""CREATE TABLE workshop_rules(device TEXT PRIMARY KEY, autopause INTEGER NOT NULL DEFAULT 0,
        events INTEGER NOT NULL DEFAULT 0, detector INTEGER NOT NULL DEFAULT 0, first_layer INTEGER NOT NULL DEFAULT 0)""")
    op.execute(
        "ALTER TABLE workshop_rules ADD COLUMN timelapse INTEGER NOT NULL DEFAULT 0"
    )
    op.execute(
        "CREATE TABLE slice_jobs(id TEXT PRIMARY KEY,device TEXT NOT NULL,name TEXT NOT NULL,created REAL NOT NULL,state TEXT NOT NULL,plate TEXT)"
    )
    op.execute(
        "CREATE TABLE run_spools(run INTEGER NOT NULL,tool INTEGER NOT NULL,spool INTEGER NOT NULL,grams REAL,price REAL,PRIMARY KEY(run,tool))"
    )
    op.execute("""CREATE TABLE visual_checks(id INTEGER PRIMARY KEY, run INTEGER NOT NULL, ts REAL NOT NULL,
        source TEXT NOT NULL, result TEXT NOT NULL, score REAL, jpeg BLOB)""")
    op.execute(
        """CREATE TABLE run_model_cost(call_id INTEGER PRIMARY KEY, device TEXT NOT NULL, ts REAL NOT NULL)"""
    )


def downgrade():
    for name in (
        "run_spools",
        "slice_jobs",
        "run_model_cost",
        "visual_checks",
        "workshop_rules",
        "printer_actions",
        "plates",
        "spool_use",
        "workshop_spools",
        "run_events",
        "run_trace",
        "run_cursor",
        "print_runs",
    ):
        op.execute("DROP TABLE " + name)
