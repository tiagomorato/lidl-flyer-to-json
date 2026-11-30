"""Download step, with a fake HTTP opener (no network)."""

import io
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lidl_parser.download import DownloadError, download_pdf, safe_filename

URL = "https://assets.leaflets.schwarz/leaflets/pdfs/01a21dc2-0dc2-7a76-926d-5b694a87ca92/Aktionsprospekt-07-12-2026-12-12-2026-00.pdf"


class FakeResp(io.BytesIO):
    def __init__(self, body, status=200, ctype="application/pdf"):
        super().__init__(body)
        self.status = status
        self.headers = {"Content-Type": ctype}

    def geturl(self):
        return URL


def opener_for(body, **kw):
    return lambda req, timeout: FakeResp(body, **kw)


def test_downloads_into_own_folder(tmp_path):
    body = b"%PDF-1.7\n" + b"x" * 200000
    path, meta = download_pdf(URL, tmp_path, opener=opener_for(body))
    assert path.name == "Aktionsprospekt-07-12-2026-12-12-2026-00.pdf"
    assert path.parent.parent == tmp_path and path.parent.name == meta["sha256"][:16]
    assert path.read_bytes() == body and meta["bytes"] == len(body)
    assert json.loads((path.parent / "download.json").read_text())["url"] == URL
    assert not list(tmp_path.glob(".part-*"))
    # second download of the same file reuses the folder
    path2, _ = download_pdf(URL, tmp_path, opener=opener_for(body))
    assert path2 == path


def test_rejects_html(tmp_path):
    with pytest.raises(DownloadError, match="not a PDF"):
        download_pdf(
            URL, tmp_path, opener=opener_for(b"<html>blocked</html>", ctype="text/html")
        )
    assert not list(tmp_path.rglob("*.pdf")) and not list(tmp_path.glob(".part-*"))


def test_rejects_http_and_foreign_hosts(tmp_path):
    with pytest.raises(DownloadError, match="https"):
        download_pdf(
            URL.replace("https", "http"), tmp_path, opener=opener_for(b"%PDF-")
        )
    with pytest.raises(DownloadError, match="not in the allowed list"):
        download_pdf("https://example.com/x.pdf", tmp_path, opener=opener_for(b"%PDF-"))
    p, _ = download_pdf(
        "https://example.com/x.pdf",
        tmp_path,
        allowed_hosts=None,
        opener=opener_for(b"%PDF-1.4"),
    )
    assert p.name == "x.pdf"


def test_safe_filename():
    assert (
        safe_filename("https://h/a/../evil name;rm.pdf") == "evil_name.pdf"
    )  # ";rm.pdf" is URL params, dropped
    assert safe_filename("https://h/") == "prospekt.pdf"
