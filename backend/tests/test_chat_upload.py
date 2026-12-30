"""Let's Talk file upload: what works, and that every refusal says why (so an employee is not left with a bare "Upload failed")."""
import asyncio
import io
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile

import app.api.strategy_chat as chat_api


def _file(name: str, data: bytes) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=name)


def _upload(env, name, data, user=None):
    user = user or SimpleNamespace(id="emp-uid", uid="emp-uid", email=env.emp)
    return asyncio.run(chat_api.upload_and_analyze(file=_file(name, data), organization_id=env.org, current_user=user))


@pytest.fixture
def world(offline_db, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)  # the upload folder is relative
    from app.core.config import settings
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")  # no AI reading unless a test turns it on, and never a real call
    monkeypatch.setattr(settings, "EMBEDDINGS_PROVIDER", "none")
    async def no_analysis(**kw):
        return None
    import app.core.file_processor as fp
    monkeypatch.setattr(fp, "_run_deep_analysis", no_analysis)
    return offline_db


def _pdf(text: str) -> bytes:
    import fitz
    doc = fitz.open()
    page = doc.new_page()
    if text:
        page.insert_text((72, 72), text)
    out = doc.tobytes()
    doc.close()
    return out


def _docx(text: str) -> bytes:
    from docx import Document
    d = Document()
    d.add_paragraph(text)
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _png() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), "white").save(buf, "PNG")
    return buf.getvalue()


def test_a_text_pdf_word_and_text_file_all_upload(world):
    for name, data in (("mom.pdf", _pdf("Decisions: ship on Friday. Owner: Asha")), ("mom.docx", _docx("Decisions: ship on Friday")), ("mom.txt", b"Decisions: ship on Friday")):
        out = _upload(world, name, data)
        assert out["file_id"] and "Friday" in out["text_preview"], name


def test_an_employee_can_upload_not_only_the_owner(world):
    assert _upload(world, "mom.txt", b"notes here")["status"] == "completed"


def _refusal(env, name, data):
    with pytest.raises(HTTPException) as e:
        _upload(env, name, data)
    return e.value


def test_a_photo_or_a_scan_with_no_readable_text_says_so(world):
    err = _refusal(world, "mom.png", _png())
    assert err.status_code == 400 and "no readable text" in err.detail.lower() and "paste" in err.detail.lower()
    err = _refusal(world, "scan.pdf", _pdf(""))
    assert err.status_code == 400 and "no readable text" in err.detail.lower()


def test_a_wrong_type_and_a_huge_file_say_why(world):
    assert "not allowed" in _refusal(world, "mom.doc", b"x").detail
    assert "25MB" in _refusal(world, "big.txt", b"a" * (25 * 1024 * 1024 + 1)).detail


def test_a_photo_or_scan_is_read_by_ai_when_it_is_set_up(world, monkeypatch):
    import app.core.file_processor as fp

    async def reads(file_bytes, filename):
        return "Decisions: ship on Friday. Owner: Asha"
    monkeypatch.setattr(fp, "read_text_with_ai", reads)
    for name, data in (("mom.png", _png()), ("scan.pdf", _pdf(""))):
        out = _upload(world, name, data)
        assert "Friday" in out["text_preview"], name


def test_the_ai_reading_asks_gemini_and_never_raises(monkeypatch):
    import app.core.file_processor as fp
    from app.core.config import settings

    seen = {}

    class Resp:
        def __init__(self, code, body):
            self.status_code, self._body = code, body
        def json(self):
            return self._body

    def client(code, body, boom=False):
        class C:
            def __init__(self, *a, **k): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
            async def post(self, url, params=None, json=None):
                if boom:
                    raise RuntimeError("network down")
                seen["url"], seen["mime"] = url, json["contents"][0]["parts"][1]["inline_data"]["mime_type"]
                return Resp(code, body)
        return C

    ok = {"candidates": [{"content": {"parts": [{"text": " Action: send the plan "}]}}]}
    import httpx
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "k")
    monkeypatch.setattr(httpx, "AsyncClient", client(200, ok))
    assert asyncio.run(fp.read_text_with_ai(b"x", "mom.jpg")) == "Action: send the plan"
    assert seen["mime"] == "image/jpeg" and "generateContent" in seen["url"]
    monkeypatch.setattr(httpx, "AsyncClient", client(500, {}))
    assert asyncio.run(fp.read_text_with_ai(b"x", "mom.png")) == ""
    monkeypatch.setattr(httpx, "AsyncClient", client(200, ok, boom=True))
    assert asyncio.run(fp.read_text_with_ai(b"x", "mom.png")) == ""
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "")
    assert asyncio.run(fp.read_text_with_ai(b"x", "mom.png")) == ""   # not set up: refused with a plain reason by the caller
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "k")
    assert asyncio.run(fp.read_text_with_ai(b"x", "mom.docx")) == ""  # only photos and PDFs go to AI
