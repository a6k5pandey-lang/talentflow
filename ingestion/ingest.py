"""
TalentFlow - Step 2: ingestion into the data lake.

How it works
------------
Exports from the HR systems are dropped into a "landing" area:

    landing/greenhouse/candidates.json
    landing/workday/workers.csv
    ...

For each file, this code:
  1. works out which system and table it belongs to from its path
  2. checks it (does it parse? does it have the columns we expect? is it empty?)
  3. copies it, unchanged, into the raw zone, partitioned by date:
         raw/source=greenhouse/table=candidates/ingest_date=2026-12-18/candidates.json
  4. writes a small manifest next to it (row count, SHA-256 checksum, timestamps)
     so you can always prove what was loaded and when
  5. moves anything that fails the checks to quarantine/ with the reason

The same code runs in two places:
  * on your laptop, against local folders (nothing to install on AWS)
  * in AWS Lambda, triggered automatically when a file lands in S3

Run locally:
    python ingestion/ingest.py --src data/raw --lake lake
"""

import argparse
import csv
import hashlib
import io
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

logger = logging.getLogger("talentflow.ingest")
logger.setLevel(logging.INFO)

# What we expect from each source. If a file is missing one of these columns,
# it's quarantined rather than silently loaded.
EXPECTED = {
    "greenhouse": {
        "candidates":   {"format": "json", "columns": {"id", "first_name", "last_name", "email_addresses", "source"}},
        "applications": {"format": "json", "columns": {"id", "candidate_id", "job_id", "applied_at", "status"}},
        "jobs":         {"format": "json", "columns": {"id", "name", "department", "opened_at"}},
        "scorecards":   {"format": "json", "columns": {"id", "application_id", "interview", "score"}},
        "offers":       {"format": "json", "columns": {"id", "application_id", "status"}},
    },
    "workday": {
        "workers":             {"format": "csv", "columns": {"employee_id", "greenhouse_candidate_id", "department",
                                                             "manager_id", "hire_date", "termination_date"}},
        "performance_reviews": {"format": "csv", "columns": {"employee_id", "review_cycle", "rating"}},
        "engagement_surveys":  {"format": "csv", "columns": {"employee_id", "survey_date", "engagement_score"}},
        "exit_surveys":        {"format": "csv", "columns": {"employee_id", "exit_date", "comment"}},
    },
}


class IngestError(Exception):
    """A file failed validation and should be quarantined."""


# ---------------------------------------------------------------- storage ---
# Two interchangeable back ends with the same three methods. The ingestion
# logic doesn't know or care which one it's using.

class LocalStorage:
    def __init__(self, root):
        self.root = Path(root)

    def read(self, key):
        return (self.root / key).read_bytes()

    def write(self, key, data, content_type=None):
        path = self.root / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def delete(self, key):
        (self.root / key).unlink(missing_ok=True)


class S3Storage:
    def __init__(self, bucket, client=None):
        import boto3                       # only needed when talking to AWS
        self.bucket = bucket
        self.s3 = client or boto3.client("s3")

    def read(self, key):
        return self.s3.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def write(self, key, data, content_type="application/octet-stream"):
        self.s3.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type,
                           ServerSideEncryption="AES256")

    def delete(self, key):
        self.s3.delete_object(Bucket=self.bucket, Key=key)


# ------------------------------------------------------------- validation ---

def parse_key(key):
    """'landing/greenhouse/candidates.json' -> ('greenhouse', 'candidates', 'candidates.json')"""
    parts = key.split("/")
    if len(parts) < 3 or parts[0] != "landing":
        raise IngestError(f"not a landing file: {key}")
    source, filename = parts[1], parts[-1]
    table = filename.rsplit(".", 1)[0]
    if source not in EXPECTED:
        raise IngestError(f"unknown source system '{source}'")
    if table not in EXPECTED[source]:
        raise IngestError(f"unknown table '{table}' for {source}")
    return source, table, filename


def validate(data, source, table):
    """Check the file parses, isn't empty and has the expected columns. Returns the row count."""
    spec = EXPECTED[source][table]
    try:
        if spec["format"] == "json":
            rows = json.loads(data)
            if not isinstance(rows, list):
                raise IngestError("expected a JSON list of records")
            columns = set(rows[0]) if rows else set()
            n = len(rows)
        else:
            reader = csv.reader(io.StringIO(data.decode("utf-8")))
            columns = set(next(reader, []))
            n = sum(1 for _ in reader)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise IngestError(f"file doesn't parse as {spec['format']}: {e}") from e

    if n == 0:
        raise IngestError("file has no rows")
    missing = spec["columns"] - columns
    if missing:
        raise IngestError(f"missing expected columns: {sorted(missing)}")
    return n


# -------------------------------------------------------------- ingestion ---

def ingest_file(storage, key, ingest_date=None, remove_landing=False):
    """Validate one landing file and copy it into the raw zone. Returns a result dict."""
    now = datetime.now(timezone.utc)
    ingest_date = ingest_date or now.date().isoformat()
    data = storage.read(key)
    try:
        source, table, filename = parse_key(key)
        rows = validate(data, source, table)
    except IngestError as e:
        q_key = f"quarantine/ingest_date={ingest_date}/{key.split('/')[-1]}"
        storage.write(q_key, data)
        storage.write(q_key + ".error.json", json.dumps({"source_key": key, "error": str(e),
                                                         "at": now.isoformat()}).encode())
        logger.warning(json.dumps({"event": "quarantined", "key": key, "error": str(e)}))
        return {"key": key, "status": "quarantined", "error": str(e)}

    prefix = f"raw/source={source}/table={table}/ingest_date={ingest_date}"
    storage.write(f"{prefix}/{filename}", data)
    manifest = {
        "source": source, "table": table, "source_key": key,
        "raw_key": f"{prefix}/{filename}", "rows": rows, "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(), "ingested_at": now.isoformat(),
    }
    storage.write(f"{prefix}/_manifest.json", json.dumps(manifest, indent=2).encode(), "application/json")
    if remove_landing:
        storage.delete(key)
    logger.info(json.dumps({"event": "ingested", **manifest}))
    return {"key": key, "status": "ingested", "rows": rows, "raw_key": manifest["raw_key"]}


# ------------------------------------------------------------ AWS Lambda ---

def lambda_handler(event, context):
    """Runs when a file lands in s3://<bucket>/landing/... (S3 'ObjectCreated' trigger)."""
    from urllib.parse import unquote_plus
    results = []
    for record in event.get("Records", []):
        bucket = record["s3"]["bucket"]["name"]
        key = unquote_plus(record["s3"]["object"]["key"])
        results.append(ingest_file(S3Storage(bucket), key))
    failed = [r for r in results if r["status"] != "ingested"]
    return {"ingested": len(results) - len(failed), "quarantined": len(failed), "results": results}


# ------------------------------------------------------------- local run ---

def main():
    p = argparse.ArgumentParser(description="Load generated exports into a local data lake.")
    p.add_argument("--src", default="data/raw", help="folder with greenhouse/ and workday/ inside")
    p.add_argument("--lake", default="lake", help="local folder standing in for the S3 bucket")
    p.add_argument("--date", help="ingest date (YYYY-MM-DD), default today")
    args = p.parse_args()

    logging.basicConfig(level=logging.WARNING, stream=sys.stdout, format="%(message)s")
    logger.setLevel(logging.WARNING)              # keep local output tidy; Lambda logs everything
    lake = LocalStorage(args.lake)
    src = Path(args.src)

    # 1. Drop the exports into landing/, the same way a vendor export would arrive.
    keys = []
    for source in EXPECTED:
        for f in sorted((src / source).glob("*.*")):
            key = f"landing/{source}/{f.name}"
            lake.write(key, f.read_bytes())
            keys.append(key)

    # 2. Ingest each one.
    results = [ingest_file(lake, k, args.date, remove_landing=True) for k in keys]
    for r in results:
        detail = f"{r['rows']:>7,} rows -> {r['raw_key']}" if r["status"] == "ingested" else r["error"]
        print(f"{r['status']:>11}  {r['key']:<45} {detail}")
    ok = sum(r["status"] == "ingested" for r in results)
    print(f"\n{ok} ingested, {len(results) - ok} quarantined. Lake is in ./{args.lake}/")


if __name__ == "__main__":
    main()
