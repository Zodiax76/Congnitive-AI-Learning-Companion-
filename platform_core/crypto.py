"""Encryption at rest with AES-256-GCM.

Keys are derived (HKDF-SHA256) from one master key: COMPANION_MASTER_KEY (base64), or
data/keys/master.key created on first run. Each purpose ("fields", "files") gets its own key.

- Text fields (private messages, chat history, explanations) are stored as "enc1:<base64>".
  Values without the prefix are returned unchanged, so data written before encryption still reads.
- Files (uploaded lectures) are encrypted in 1 MiB chunks. Each chunk is authenticated with its
  index and the total size, so chunks can't be reordered, dropped or truncated unnoticed, and any
  byte range can be decrypted without reading the whole file (needed for video seeking).
"""
import base64
import os
import struct
from typing import BinaryIO, Callable, Iterator

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from . import security

PREFIX = "enc1:"
MAGIC = b"CCENC1"
CHUNK = 1 << 20
HEADER = struct.Struct(">6sI8sQ")  # magic, chunk size, base nonce, plaintext size
TAG = 16

_keys: dict[str, bytes] = {}


class DecryptionError(Exception):
    pass


def key(purpose: str) -> bytes:
    if purpose not in _keys:
        master = security.secret_bytes("master", "COMPANION_MASTER_KEY")
        _keys[purpose] = HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                              info=f"cognitive-companion/{purpose}".encode()).derive(master)
    return _keys[purpose]


def reset():
    _keys.clear()


# ---------------------------------------------------------------- text fields

def encrypt_text(text: str, purpose: str = "fields") -> str:
    nonce = os.urandom(12)
    sealed = AESGCM(key(purpose)).encrypt(nonce, text.encode("utf-8"), purpose.encode())
    return PREFIX + base64.b64encode(nonce + sealed).decode()


def decrypt_text(value: str | None, purpose: str = "fields") -> str | None:
    if value is None or not value.startswith(PREFIX):
        return value
    raw = base64.b64decode(value[len(PREFIX):])
    try:
        return AESGCM(key(purpose)).decrypt(raw[:12], raw[12:], purpose.encode()).decode("utf-8")
    except Exception as exc:
        raise DecryptionError("stored value could not be decrypted (wrong master key?)") from exc


# ---------------------------------------------------------------- files

def _aad(index: int, size: int) -> bytes:
    return struct.pack(">IQ", index, size)


def encrypt_file(src: BinaryIO, dst: BinaryIO, size: int, purpose: str = "files") -> None:
    """Encrypt `size` bytes from src into dst (header + sealed chunks)."""
    aes, base = AESGCM(key(purpose)), os.urandom(8)
    dst.write(HEADER.pack(MAGIC, CHUNK, base, size))
    index = 0
    while True:
        block = src.read(CHUNK)
        if not block and index * CHUNK >= size and index > 0:
            break
        dst.write(aes.encrypt(base + struct.pack(">I", index), block, _aad(index, size)))
        index += 1
        if len(block) < CHUNK:
            break


def plaintext_size(read_at: Callable[[int, int], bytes]) -> int:
    magic, _chunk, _base, size = HEADER.unpack(read_at(0, HEADER.size))
    if magic != MAGIC:
        raise DecryptionError("not an encrypted Cognitive Companion file")
    return size


def decrypt_range(read_at: Callable[[int, int], bytes], start: int, end: int, purpose: str = "files") -> Iterator[bytes]:
    """Plaintext bytes [start, end] (inclusive), decrypting only the chunks involved."""
    magic, chunk, base, size = HEADER.unpack(read_at(0, HEADER.size))
    if magic != MAGIC:
        raise DecryptionError("not an encrypted Cognitive Companion file")
    if size == 0:
        return
    end = min(end, size - 1)
    aes = AESGCM(key(purpose))
    for index in range(start // chunk, end // chunk + 1):
        offset = HEADER.size + index * (chunk + TAG)
        sealed = read_at(offset, chunk + TAG)
        try:
            block = aes.decrypt(base + struct.pack(">I", index), sealed, _aad(index, size))
        except Exception as exc:
            raise DecryptionError(f"chunk {index} failed authentication") from exc
        lo = start - index * chunk if index == start // chunk else 0
        hi = end - index * chunk + 1 if index == end // chunk else len(block)
        yield block[lo:hi]
