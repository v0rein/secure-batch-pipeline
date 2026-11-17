import gzip
import os
import tempfile
import zlib
from datetime import date

import requests
from botocore.exceptions import ClientError

URL = "https://data.gharchive.org/{day}-{hour}.json.gz"


class IngestError(Exception):
    pass


def hourly_urls(day: date, hours: range) -> list[str]:
    return [URL.format(day=day.isoformat(), hour=h) for h in hours]


def requests_get_stream(url: str, chunk_size: int = 1 << 20):
    with requests.get(url, stream=True, timeout=(10, 60)) as r:
        r.raise_for_status()
        yield from r.iter_content(chunk_size)


def _exists(s3, bucket: str, key: str) -> bool:
    try:
        s3.head_object(Bucket=bucket, Key=key)
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
            return False
        raise


def ingest_day(day: date, hours: range, bucket: str, s3, fetch=requests_get_stream) -> list[str]:
    keys = []
    for hour, url in zip(hours, hourly_urls(day, hours)):
        key = f"dt={day.isoformat()}/{hour:02d}.json.gz"
        keys.append(key)
        if _exists(s3, bucket, key):
            continue
        fd, path = tempfile.mkstemp(suffix=".json.gz")
        try:
            with os.fdopen(fd, "wb") as f:
                for chunk in fetch(url):
                    f.write(chunk)
            if os.path.getsize(path) == 0:
                raise IngestError(f"empty response from {url}")
            try:
                with gzip.open(path, "rb") as g:
                    while g.read(1 << 20):
                        pass
            except (EOFError, OSError, zlib.error) as e:
                raise IngestError(f"corrupt or truncated gzip from {url}: {e}") from e
            with open(path, "rb") as f:
                s3.put_object(Bucket=bucket, Key=key, Body=f)
        except requests.RequestException as e:
            raise IngestError(f"fetch failed for {url}: {e}") from e
        finally:
            os.unlink(path)
    return keys
