"""Verify pinned model artifacts. Only explicit setup is allowed to go online."""
import hashlib
import shutil
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def _matches(path, digest):
    if not path.is_file():
        return False
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == digest


def ensure_file(path, digest, url, download=False):
    if _matches(path, digest):
        return
    if not download:
        raise RuntimeError(f"Missing or invalid {path.name}. Run setup again.")
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(path.suffix + ".part")
    offset = part.stat().st_size if part.exists() else 0
    if offset and _matches(part, digest):
        part.replace(path)
        return
    print(f"Downloading {path.name} ...", flush=True)
    # Resume interrupted downloads. Some mirrors ignore Range and send 200.
    headers = {"Range": f"bytes={offset}-"} if offset else {}
    try:
        with urlopen(Request(url, headers=headers), timeout=90) as response:
            mode = "ab" if response.status == 206 else "wb"
            with part.open(mode) as f:
                shutil.copyfileobj(response, f, length=1024 * 1024)
    except HTTPError as exc:
        if exc.code != 416 or not offset:
            raise
        part.unlink()
        return ensure_file(path, digest, url, download=True)
    if not _matches(part, digest):
        part.unlink()
        raise RuntimeError(f"SHA256 mismatch for {path.name}. Run setup again.")
    part.replace(path)
