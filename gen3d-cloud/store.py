"""Object storage for Gen3D Cloud.

STORE_BACKEND=local|s3 (default local).
- LocalStore (default): files under ./data (GEN3D_DATA_DIR), signed URL
  = local path + HMAC-SHA256 token + expiry.
- S3Store: env S3_ENDPOINT, S3_BUCKET, S3_ACCESS_KEY, S3_SECRET_KEY.
  boto3 is optional — if it is missing, S3Store raises a clear error
  on use, never at import.
"""
import hashlib
import hmac
import os
import time
from abc import ABC, abstractmethod
from pathlib import Path

import backend_path  # noqa: F401  (repo layout; harmless if backend absent)
from backend_path import GEN3D_DATA_DIR

_STORE_SECRET = os.environ.get("GEN3D_STORE_SECRET", "dev-secret-change-me")


class ObjectStore(ABC):
    @abstractmethod
    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        """Store bytes under key; returns the stored key."""

    @abstractmethod
    def get(self, key: str) -> bytes:
        """Return bytes for key; raises KeyError if missing."""

    @abstractmethod
    def signed_url(self, key: str, expires_s: int = 3600) -> str:
        """A time-limited URL for key."""


def _sign(key: str, expiry: int) -> str:
    msg = f"{key}:{expiry}".encode()
    return hmac.new(_STORE_SECRET.encode(), msg, hashlib.sha256).hexdigest()[:32]


class LocalStore(ObjectStore):
    """Filesystem store. Signed URL = local path + sha token + expiry."""

    def __init__(self, root: Path | str | None = None):
        self.root = Path(root) if root else GEN3D_DATA_DIR
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        safe = key.replace("/", "_").replace("\\", "_")
        if safe in ("", ".", ".."):
            raise ValueError(f"bad store key: {key!r}")
        return self.root / safe

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        self._path(key).write_bytes(data)
        return key

    def get(self, key: str) -> bytes:
        p = self._path(key)
        if not p.is_file():
            raise KeyError(key)
        return p.read_bytes()

    def signed_url(self, key: str, expires_s: int = 3600) -> str:
        expiry = int(time.time()) + int(expires_s)
        token = _sign(key, expiry)
        return f"file://{self._path(key)}?expires={expiry}&token={token}"

    def verify_token(self, key: str, expiry: int, token: str) -> bool:
        if int(time.time()) > expiry:
            return False
        return hmac.compare_digest(_sign(key, expiry), token)


class S3Store(ObjectStore):
    """S3-compatible store. boto3 is imported lazily; missing boto3
    raises a clear error on first use, not at import time."""

    def __init__(self, endpoint: str | None = None, bucket: str | None = None,
                 access_key: str | None = None, secret_key: str | None = None):
        self.endpoint = endpoint or os.environ.get("S3_ENDPOINT")
        self.bucket = bucket or os.environ.get("S3_BUCKET")
        self.access_key = access_key or os.environ.get("S3_ACCESS_KEY")
        self.secret_key = secret_key or os.environ.get("S3_SECRET_KEY")
        self._client = None

    def _client_or_raise(self):
        if self._client is not None:
            return self._client
        try:
            import boto3
        except ImportError as e:
            raise RuntimeError(
                "S3Store needs boto3 (pip install boto3) or STORE_BACKEND=local"
            ) from e
        if not self.bucket:
            raise RuntimeError("S3Store needs S3_BUCKET set")
        self._client = boto3.client(
            "s3",
            endpoint_url=self.endpoint or None,
            aws_access_key_id=self.access_key or None,
            aws_secret_access_key=self.secret_key or None,
        )
        return self._client

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        self._client_or_raise().put_object(
            Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)
        return key

    def get(self, key: str) -> bytes:
        obj = self._client_or_raise().get_object(Bucket=self.bucket, Key=key)
        return obj["Body"].read()

    def signed_url(self, key: str, expires_s: int = 3600) -> str:
        client = self._client_or_raise()
        try:
            return client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": key},
                ExpiresIn=int(expires_s),
            )
        except Exception:
            # Fallback token-style URL if presigning is unavailable.
            expiry = int(time.time()) + int(expires_s)
            token = _sign(key, expiry)
            base = (self.endpoint or "").rstrip("/")
            return f"{base}/{self.bucket}/{key}?expires={expiry}&token={token}"


def get_store() -> ObjectStore:
    backend = os.environ.get("STORE_BACKEND", "local").strip().lower()
    if backend == "s3":
        return S3Store()
    if backend != "local":
        raise ValueError(f"unknown STORE_BACKEND: {backend!r} (expected local|s3)")
    return LocalStore()
