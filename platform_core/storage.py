"""Object storage for uploaded lectures, always encrypted at rest.

Backends: "local" (a folder, the default) or "s3" (any S3-compatible store such as MinIO, used in
the container deployment). Files are encrypted before they reach either backend, so the storage
operator never sees plaintext.
"""
import os
import shutil
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from . import config, crypto


class LocalStore:
    def __init__(self, root: Path):
        self.root = root
        root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root.resolve() not in path.parents:
            raise ValueError("invalid object key")
        return path

    def put_file(self, key: str, path: Path) -> None:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), target)

    def read_at(self, key: str, offset: int, length: int) -> bytes:
        with open(self._path(key), "rb") as f:
            f.seek(offset)
            return f.read(length)

    def exists(self, key: str) -> bool:
        return self._path(key).exists()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def describe(self) -> str:
        return f"local folder {self.root}"


class S3Store:
    def __init__(self, bucket: str, endpoint: str | None, access_key: str | None, secret_key: str | None,
                 region: str = "us-east-1"):
        import boto3

        self.bucket = bucket
        self.s3 = boto3.client("s3", endpoint_url=endpoint, aws_access_key_id=access_key,
                               aws_secret_access_key=secret_key, region_name=region)
        try:
            self.s3.head_bucket(Bucket=bucket)
        except Exception:
            self.s3.create_bucket(Bucket=bucket)

    def put_file(self, key: str, path: Path) -> None:
        self.s3.upload_file(str(path), self.bucket, key)
        os.unlink(path)

    def read_at(self, key: str, offset: int, length: int) -> bytes:
        response = self.s3.get_object(Bucket=self.bucket, Key=key, Range=f"bytes={offset}-{offset + length - 1}")
        return response["Body"].read()

    def exists(self, key: str) -> bool:
        try:
            self.s3.head_object(Bucket=self.bucket, Key=key)
            return True
        except Exception:
            return False

    def delete(self, key: str) -> None:
        self.s3.delete_object(Bucket=self.bucket, Key=key)

    def describe(self) -> str:
        return f"S3 bucket {self.bucket}"


class EncryptedFiles:
    """Encrypting front for a backend store."""

    def __init__(self, backend):
        self.backend = backend

    def save(self, key: str, plaintext_path: Path) -> None:
        size = plaintext_path.stat().st_size
        fd, sealed = tempfile.mkstemp(prefix="cc-enc-")
        with open(plaintext_path, "rb") as src, os.fdopen(fd, "wb") as dst:
            crypto.encrypt_file(src, dst, size)
        self.backend.put_file(key, Path(sealed))

    def _reader(self, key: str):
        return lambda offset, length: self.backend.read_at(key, offset, length)

    def size(self, key: str) -> int:
        return crypto.plaintext_size(self._reader(key))

    def read_range(self, key: str, start: int, end: int) -> Iterator[bytes]:
        return crypto.decrypt_range(self._reader(key), start, end)

    @contextmanager
    def decrypted_copy(self, key: str, suffix: str = ""):
        """A temporary plaintext copy (e.g. for Whisper), deleted afterwards."""
        fd, path = tempfile.mkstemp(prefix="cc-plain-", suffix=suffix)
        try:
            with os.fdopen(fd, "wb") as out:
                for block in self.read_range(key, 0, max(self.size(key) - 1, 0)):
                    out.write(block)
            yield Path(path)
        finally:
            Path(path).unlink(missing_ok=True)

    def exists(self, key: str) -> bool:
        return self.backend.exists(key)

    def delete(self, key: str) -> None:
        self.backend.delete(key)

    def describe(self) -> str:
        return self.backend.describe() + " (AES-256-GCM encrypted)"


_store = None
_store_lock = threading.Lock()


def store() -> EncryptedFiles:
    global _store
    if _store is not None:
        return _store
    with _store_lock:
        if _store is not None:
            return _store
        if config.env("COMPANION_STORAGE", "local") == "s3":
            backend = S3Store(config.env("COMPANION_S3_BUCKET", "companion-uploads"), config.env("COMPANION_S3_ENDPOINT"),
                              config.env("COMPANION_S3_ACCESS_KEY"), config.env("COMPANION_S3_SECRET_KEY"))
        else:
            backend = LocalStore(config.data_dir() / "objects")
        _store = EncryptedFiles(backend)
    return _store


def reset():
    global _store
    _store = None
