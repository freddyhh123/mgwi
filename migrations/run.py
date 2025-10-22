import os, psycopg
from pathlib import Path

SQL_NATIVE = os.getenv("SQL_URL","postgresql+psycopg://app:app@localhost:5432/app").replace("+psycopg",
                                                                               "")
MIG_DIR = Path(__file__).parent

sql_files = sorted([p for p in MIG_DIR.glob("*.sql")])
with psycopg.connect(SQL_NATIVE) as conn:
    # Run each migration in its own autocommit context so a single failing
    # statement doesn't abort the whole run. Some migrations are idempotent
    # and may 'already exist' when re-run; we skip those.
    conn.autocommit = True
    with conn.cursor() as cur:
        for f in sql_files:
            print(f"Applying migration: {f.name}")
            sql = f.read_text()
            try:
                cur.execute(sql)
            except Exception as e:
                msg = str(e).lower()
                if 'already exists' in msg or 'duplicate' in msg:
                    print(f" - Skipping (already exists): {e}")
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    continue
                # ensure we clear the failed transaction before bubbling up
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise