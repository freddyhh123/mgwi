import os
from urllib.parse import urlparse
from minio import Minio
from psycopg import connect as _pg_connect

# env
SQL_URL = os.getenv("SQL_URL", "postgresql+psycopg://app:app@localhost:5432/app")
SQL_NATIVE = SQL_URL.replace("postgresql+psycopg", "postgresql")

S3_ENDPOINT = os.getenv("S3_ENDPOINT", "http://localhost:9000")
S3_ACCESS_KEY = os.getenv("S3_ACCESS_KEY", "minio")
S3_SECRET_KEY = os.getenv("S3_SECRET_KEY", "miniosecret")
S3_BUCKET = os.getenv("S3_BUCKET", "corpus")

QDRANT_URL = os.getenv("QDRANT_URL", "http://localhost:6333")
QDRANT_COLLECTION = os.getenv("QDRANT_COLLECTION", "docs")

AGENT_ID = os.getenv("AGENT_ID", "00000000-0000-0000-0000-000000000001")

# minio singleton
_minio = None
def minio_client():
    global _minio
    if _minio is None:
        endpoint = S3_ENDPOINT.split("://", 1)[1]
        secure = S3_ENDPOINT.startswith("https")
        _minio = Minio(endpoint, access_key=S3_ACCESS_KEY, secret_key=S3_SECRET_KEY, secure=secure)
    return _minio

def ensure_bucket():
    m = minio_client()
    if not m.bucket_exists(S3_BUCKET):
        m.make_bucket(S3_BUCKET)

def db_connect():
    return _pg_connect(SQL_NATIVE)
