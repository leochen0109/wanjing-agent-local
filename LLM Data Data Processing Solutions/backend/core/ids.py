import hashlib
import time
import uuid


def new_id(prefix: str) -> str:
    return f"{prefix}_{time.strftime('%y%m%d')}{uuid.uuid4().hex[:8]}"


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def bucket(text: str, mod: int = 100) -> int:
    return int(sha(text), 16) % mod


def now() -> float:
    return time.time()
