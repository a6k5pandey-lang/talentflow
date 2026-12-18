"""Run with:  python -m pytest tests -v"""
import json
import sys
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ingestion"))
from ingest import LocalStorage, ingest_file, lambda_handler  # noqa: E402

GOOD_JSON = json.dumps([{"id": 1, "first_name": "A", "last_name": "B",
                         "email_addresses": [], "source": {"public_name": "Referral"}}]).encode()
GOOD_CSV = (b"employee_id,greenhouse_candidate_id,department,manager_id,hire_date,termination_date\n"
            b"E1,300001,Data,E0,2024-01-01,\n")


def test_good_file_lands_in_raw_zone_with_manifest(tmp_path):
    lake = LocalStorage(tmp_path)
    lake.write("landing/greenhouse/candidates.json", GOOD_JSON)
    r = ingest_file(lake, "landing/greenhouse/candidates.json", ingest_date="2026-12-18")
    assert r["status"] == "ingested" and r["rows"] == 1
    prefix = tmp_path / "raw/source=greenhouse/table=candidates/ingest_date=2026-12-18"
    assert (prefix / "candidates.json").read_bytes() == GOOD_JSON          # copied unchanged
    manifest = json.loads((prefix / "_manifest.json").read_text())
    assert manifest["rows"] == 1 and len(manifest["sha256"]) == 64


def test_csv_rows_are_counted(tmp_path):
    lake = LocalStorage(tmp_path)
    lake.write("landing/workday/workers.csv", GOOD_CSV)
    assert ingest_file(lake, "landing/workday/workers.csv")["rows"] == 1


@pytest.mark.parametrize("key,data,reason", [
    ("landing/workday/workers.csv", b"employee_id,department\nE1,Data\n", "missing expected columns"),
    ("landing/greenhouse/candidates.json", b"[]", "no rows"),
    ("landing/greenhouse/candidates.json", b"{not json", "doesn't parse"),
    ("landing/greenhouse/salaries.json", GOOD_JSON, "unknown table"),
    ("landing/bamboohr/workers.csv", GOOD_CSV, "unknown source"),
])
def test_bad_files_are_quarantined_not_loaded(tmp_path, key, data, reason):
    lake = LocalStorage(tmp_path)
    lake.write(key, data)
    r = ingest_file(lake, key, ingest_date="2026-12-18")
    assert r["status"] == "quarantined" and reason in r["error"]
    assert not (tmp_path / "raw").exists()
    assert list((tmp_path / "quarantine").rglob("*.error.json"))


@mock_aws
def test_lambda_handler_with_fake_s3():
    s3 = boto3.client("s3", region_name="eu-west-2")
    s3.create_bucket(Bucket="talentflow-test",
                     CreateBucketConfiguration={"LocationConstraint": "eu-west-2"})
    s3.put_object(Bucket="talentflow-test", Key="landing/workday/workers.csv", Body=GOOD_CSV)
    event = {"Records": [{"s3": {"bucket": {"name": "talentflow-test"},
                                 "object": {"key": "landing/workday/workers.csv"}}}]}
    out = lambda_handler(event, None)
    assert out == {"ingested": 1, "quarantined": 0, "results": out["results"]}
    keys = [o["Key"] for o in s3.list_objects_v2(Bucket="talentflow-test")["Contents"]]
    assert any(k.startswith("raw/source=workday/table=workers/") and k.endswith("workers.csv") for k in keys)
    assert any(k.endswith("_manifest.json") for k in keys)
