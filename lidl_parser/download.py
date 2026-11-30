"""Download a flyer PDF from a URL into its own directory and check that it really is a PDF.

Only the Python standard library is used. The PDF is treated as untrusted: it is written to a
fresh directory named after its SHA-256, never executed, and only parsed afterwards.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

DEFAULT_ALLOWED_HOSTS = ("assets.leaflets.schwarz", "lidl.de")
MAX_BYTES = 300 * 1024 * 1024
USER_AGENT = "lidl-prospekt-parser/0.2 (+local use)"


class DownloadError(Exception):
    pass


def _host_allowed(host: str, allowed: tuple[str, ...]) -> bool:
    host = host.lower()
    return any(host == a or host.endswith("." + a) for a in allowed)


def safe_filename(url: str) -> str:
    name = (
        Path(urllib.parse.unquote(urllib.parse.urlparse(url).path)).name
        or "prospekt.pdf"
    )
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:150]
    if not name.lower().endswith(".pdf"):
        name += ".pdf"
    return name


def download_pdf(
    url: str,
    download_root: Path,
    allowed_hosts: tuple[str, ...] | None = DEFAULT_ALLOWED_HOSTS,
    timeout: float = 60.0,
    opener=urllib.request.urlopen,
) -> tuple[Path, dict]:
    """Return (path to the saved PDF, metadata). Raises DownloadError on any problem.

    The file ends up in `<download_root>/<sha256[:16]>/<name>.pdf`, next to `download.json`
    with URL, time, size, hash and content type. An existing identical file is reused.
    """
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        raise DownloadError(f"only https URLs are accepted: {url}")
    if allowed_hosts and not _host_allowed(parsed.hostname or "", allowed_hosts):
        raise DownloadError(
            f"host {parsed.hostname!r} is not in the allowed list {allowed_hosts}; "
            "use --allow-any-host to override"
        )
    req = urllib.request.Request(
        url, headers={"User-Agent": USER_AGENT, "Accept": "application/pdf"}
    )
    download_root.mkdir(parents=True, exist_ok=True)
    sha = hashlib.sha256()
    size = 0
    with tempfile.NamedTemporaryFile(
        dir=download_root, prefix=".part-", delete=False
    ) as tmp:
        tmp_path = Path(tmp.name)
        try:
            with opener(req, timeout=timeout) as resp:
                status = getattr(resp, "status", 200)
                if status != 200:
                    raise DownloadError(f"HTTP {status} for {url}")
                ctype = resp.headers.get("Content-Type", "") if resp.headers else ""
                final_url = resp.geturl() if hasattr(resp, "geturl") else url
                first = True
                while True:
                    chunk = resp.read(1 << 16)
                    if not chunk:
                        break
                    if first:
                        if not chunk.startswith(b"%PDF-"):
                            raise DownloadError(
                                f"response is not a PDF (starts with {chunk[:8]!r}, "
                                f"content-type {ctype!r})"
                            )
                        first = False
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise DownloadError(
                            f"file larger than {MAX_BYTES // (1024 * 1024)} MB"
                        )
                    sha.update(chunk)
                    tmp.write(chunk)
                if first:
                    raise DownloadError("empty response")
        except DownloadError:
            tmp_path.unlink(missing_ok=True)
            raise
        except OSError as e:  # URLError, timeouts, TLS problems
            tmp_path.unlink(missing_ok=True)
            raise DownloadError(f"download failed: {e}") from e
    digest = sha.hexdigest()
    target_dir = download_root / digest[:16]
    target_dir.mkdir(exist_ok=True)
    target = target_dir / safe_filename(url)
    if target.exists():
        tmp_path.unlink()
    else:
        shutil.move(str(tmp_path), target)
    meta = {
        "url": url,
        "final_url": final_url,
        "content_type": ctype,
        "bytes": size,
        "sha256": digest,
        "downloaded_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "file": target.name,
    }
    (target_dir / "download.json").write_text(
        json.dumps(meta, indent=2), encoding="utf-8"
    )
    return target, meta
