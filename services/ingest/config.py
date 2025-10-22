import os
from pathlib import Path
from urllib.parse import urlparse
from minio import Minio
from psycopg import connect

try:
    from dotenv import load_dotenv
    ROOT = Path(__file__).resolve().parents[2]
    load_dotenv(ROOT / ".env")
except Exception:
    pass

def _getenv(key, default=None, *, required=False):
    v = os.getenv(key, default)
    if required and (v is None or v == ""):
        raise RuntimeError(f"Missing required env var: {key}")
    return v

S3_BUCKET   = _getenv("S3_BUCKET", "corpus")
S3_ENDPOINT = _getenv("S3_ENDPOINT", "http://localhost:9000")
S3_ACCESS   = _getenv("S3_ACCESS_KEY", "minio")
S3_SECRET   = _getenv("S3_SECRET_KEY", "miniosecret")
SQL_URL     = _getenv("SQL_URL", "postgresql+psycopg://app:app@localhost:5432/app")
SQL_NATIVE  = SQL_URL.replace("postgresql+psycopg", "postgresql")
AGENT_ID    = _getenv("AGENT_ID", "00000000-0000-0000-0000-000000000001")

_minio = None

def minio_client():
    """Singleton MinIO client (recreate if you restart the process)."""
    global _minio
    if _minio is None:
        endpoint = S3_ENDPOINT.split("://", 1)[1]
        secure = S3_ENDPOINT.startswith("https")
        _minio = Minio(endpoint, access_key=S3_ACCESS, secret_key=S3_SECRET, secure=secure)
    return _minio

def ensure_bucket():
    m = minio_client()
    if not m.bucket_exists(S3_BUCKET):
        m.make_bucket(S3_BUCKET)

def db_connect():
    return connect(SQL_NATIVE)