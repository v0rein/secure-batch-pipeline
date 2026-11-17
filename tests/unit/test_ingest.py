import gzip
from datetime import date

import pytest
import requests
from botocore.exceptions import ClientError

from pipeline.ingest import IngestError, hourly_urls, ingest_day

DAY = date(2026, 11, 1)


class FakeS3:
    def __init__(self):
        self.objects = {}

    def head_object(self, Bucket, Key):
        if (Bucket, Key) not in self.objects:
            raise ClientError({"Error": {"Code": "404", "Message": "nf"}}, "HeadObject")
        return {}

    def put_object(self, Bucket, Key, Body):
        self.objects[(Bucket, Key)] = Body.read() if hasattr(Body, "read") else Body


def fake_fetch(payload, calls=None):
    def fetch(url):
        if calls is not None:
            calls.append(url)
        yield payload

    return fetch


def test_hourly_urls_format():
    assert hourly_urls(DAY, range(0, 2)) == [
        "https://data.gharchive.org/2026-11-01-0.json.gz",
        "https://data.gharchive.org/2026-11-01-1.json.gz",
    ]


def test_ingest_is_idempotent():
    s3, calls = FakeS3(), []
    fetch = fake_fetch(gzip.compress(b'{"a":1}\n'), calls)
    keys = ingest_day(DAY, range(9, 11), "raw", s3, fetch)
    assert all(s3.objects[("raw", k)] == gzip.compress(b'{"a":1}\n') for k in keys)
    assert keys == ["dt=2026-11-01/09.json.gz", "dt=2026-11-01/10.json.gz"]
    assert len(calls) == 2
    assert ingest_day(DAY, range(9, 11), "raw", s3, fetch) == keys
    assert len(calls) == 2


def test_404_raises():
    def fetch(url):
        raise requests.HTTPError("404 Client Error")
        yield

    with pytest.raises(IngestError, match="2026-11-01-0.json.gz"):
        ingest_day(DAY, range(0, 1), "raw", FakeS3(), fetch)


def test_truncated_gzip_rejected_not_uploaded():
    full = gzip.compress(b"x" * 10000)
    s3 = FakeS3()
    with pytest.raises(IngestError):
        ingest_day(DAY, range(0, 1), "raw", s3, fake_fetch(full[: len(full) // 2]))
    assert s3.objects == {}


def test_empty_gzip_ok():
    s3 = FakeS3()
    payload = gzip.compress(b"")
    ingest_day(DAY, range(0, 1), "raw", s3, fake_fetch(payload))
    assert s3.objects[("raw", "dt=2026-11-01/00.json.gz")] == payload


def test_zero_byte_body_rejected_not_uploaded():
    s3 = FakeS3()
    with pytest.raises(IngestError, match="empty response"):
        ingest_day(DAY, range(0, 1), "raw", s3, fake_fetch(b""))
    assert s3.objects == {}
