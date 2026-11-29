#!/usr/bin/env python3
"""Fingerprint original PostgreSQL columns before/after candidate migrations.

Only aggregate hashes/counts/column names are written. Actual row contents and
credentials are never logged. Run via mac_intelligence_lab.py exec.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

import psycopg
from psycopg import sql


def connect():
    value = os.environ.get("DATABASE_URL", "")
    url = urlsplit(value)
    if (os.environ.get("STL_CANDIDATE") != "mac-intelligence-20261117"
            or (url.hostname, url.port, url.path) != ("127.0.0.1", 15433, "/stl_candidate")):
        raise RuntimeError("This check accepts only the isolated candidate database")
    return psycopg.connect(value)


def definitions(conn):
    result = {}
    rows = conn.execute("""SELECT table_name, column_name FROM information_schema.columns
        WHERE table_schema='public' ORDER BY table_name, ordinal_position""")
    for table, column in rows:
        if table.startswith(("accounts_", "catalog_", "reading_", "ingestion_", "distribution_")):
            result.setdefault(table, []).append(column)
    return result


def fingerprint(conn, table, columns):
    names = sql.SQL(",").join(sql.Identifier(name) for name in columns)
    order = sql.Identifier("id") if "id" in columns else names
    query = sql.SQL("SELECT row_to_json(r)::text FROM (SELECT {} FROM {} ORDER BY {}) AS r").format(
        names, sql.Identifier(table), order)
    count, digest = 0, hashlib.sha256()
    with conn.cursor(name="migration_fingerprint") as cursor:
        cursor.itersize = 250
        cursor.execute(query)
        for (text,) in cursor:
            digest.update(text.encode("utf-8"))
            digest.update(b"\n")
            count += 1
    return {"count": count, "sha256": digest.hexdigest(), "columns": columns}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["record", "compare"])
    parser.add_argument("baseline", type=Path)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    previous = json.loads(args.baseline.read_text()) if args.action == "compare" else None
    with connect() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        conn.execute("SET TIME ZONE 'UTC'")
        columns = {key: row["columns"] for key, row in previous.items()} if previous else definitions(conn)
        current = {table: fingerprint(conn, table, names) for table, names in columns.items()}
    if args.action == "record":
        with args.baseline.open("x", encoding="utf-8") as out:
            os.chmod(args.baseline, 0o600)
            json.dump(current, out, indent=2)
        report = {"recorded_tables": len(current), "rows": sum(v["count"] for v in current.values())}
    else:
        differences = [table for table in previous if current[table] != previous[table]]
        report = {"original_tables": len(previous), "original_rows": sum(v["count"] for v in previous.values()),
                  "changed_tables": differences, "passed": not differences}
    if args.report:
        args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report))
    if report.get("passed") is False:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
