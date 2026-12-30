import io
import logging
import re
import uuid
from datetime import datetime
from typing import Any

logger = logging.getLogger("yesboss.file_processor")

ALLOWED_EXTENSIONS = {".pdf", ".xlsx", ".xls", ".png", ".jpg", ".jpeg", ".docx", ".txt", ".csv"}

CHUNK_SIZE = 1000
CHUNK_OVERLAP = 200


def get_file_type(filename: str) -> str:
    ext = filename.lower().split(".")[-1] if "." in filename else ""
    type_map = {
        "pdf": "pdf",
        "xlsx": "excel",
        "xls": "excel",
        "png": "image",
        "jpg": "image",
        "jpeg": "image",
        "docx": "word",
        "txt": "text",
        "csv": "csv",
    }
    return type_map.get(ext, "unknown")


def extract_text_from_pdf(file_bytes: bytes) -> str:
    try:
        import fitz

        # PyMuPDF's keyword is `filetype`; the old `doc_type=` raised TypeError, so every PDF
        # fell through to the fallback (which wasn't installed) and came back empty.
        doc = fitz.open(stream=file_bytes, filetype="pdf")
        text = ""
        for page in doc:
            text += page.get_text()
        doc.close()
        return text.strip()
    except Exception as e:
        logger.error(f"PDF extraction failed: {e}")
        try:
            from pypdf import PdfReader

            pdf_reader = PdfReader(io.BytesIO(file_bytes))
            text = ""
            for page in pdf_reader.pages:
                text += page.extract_text() or ""
            return text.strip()
        except Exception as e2:
            logger.error(f"PDF fallback also failed: {e2}")
            return ""


def extract_text_from_excel(file_bytes: bytes) -> str:
    try:
        import pandas as pd
        df = pd.read_excel(io.BytesIO(file_bytes), sheet_name=None)
        text = ""
        for sheet_name, sheet_df in df.items():
            text += f"\n## Sheet: {sheet_name}\n"
            text += sheet_df.to_string() + "\n"
        return text.strip()
    except Exception as e:
        logger.error(f"Excel extraction failed: {e}")
        return ""


def extract_text_from_image(file_bytes: bytes, file_type: str) -> str:
    try:
        import pytesseract
        from PIL import Image

        image = Image.open(io.BytesIO(file_bytes))
        if image.mode != "RGB":
            image = image.convert("RGB")

        text = pytesseract.image_to_string(image)
        return text.strip()
    except Exception as e:
        logger.error(f"OCR extraction failed: {e}")
        try:
            import torch
            from transformers import pipeline

            if torch.cuda.is_available():
                ocr_pipeline = pipeline("ocr", model="microsoft/trocr-base-handwritten", device=0)
            else:
                ocr_pipeline = pipeline("ocr", model="microsoft/trocr-base-handwritten")

            image = Image.open(io.BytesIO(file_bytes))
            result = ocr_pipeline(image)
            return result[0]["generated_text"] if result else ""
        except Exception as e2:
            logger.error(f"OCR fallback also failed: {e2}")
            return ""


def extract_text_from_word(file_bytes: bytes) -> str:
    try:
        from docx import Document
        from docx.table import Table
        from docx.text.paragraph import Paragraph

        doc = Document(io.BytesIO(file_bytes))
        lines: list[str] = []
        # in the order the document has them, and a table row as one line with its cells told apart ("1 | Fix it | Asha |
        # 21 Dec"), so a meeting's action table keeps which cell is the owner and which is the date
        for child in doc.element.body.iterchildren():
            if child.tag.endswith("}p"):
                lines.append(Paragraph(child, doc).text)
            elif child.tag.endswith("}tbl"):
                for row in Table(child, doc).rows:
                    cells: list[str] = []
                    last = None
                    for cell in row.cells:
                        if cell._tc is last:        # a merged cell is returned once per column it spans
                            continue
                        last = cell._tc
                        cells.append(re.sub(r"\s+", " ", cell.text).strip())
                    lines.append(" | ".join(cells))
        return "\n".join(lines).strip()
    except Exception as e:
        logger.error(f"Word extraction failed: {e}")
        return ""


def extract_text_from_csv(file_bytes: bytes) -> str:
    try:
        import pandas as pd
        delimiters = [",", ";", "\t", "|"]
        for delim in delimiters:
            try:
                df = pd.read_csv(io.BytesIO(file_bytes), delimiter=delim, nrows=5)
                if df.shape[1] > 1:
                    df = pd.read_csv(io.BytesIO(file_bytes), delimiter=delim)
                    text = f"CSV delimiter: '{delim}'\n"
                    text += f"Columns: {list(df.columns)}\n"
                    text += f"Rows: {len(df)}\n\n"
                    text += df.to_string()
                    return text
            except Exception:
                continue
        return "CSV file could not be parsed with standard delimiters."
    except Exception as e:
        logger.error(f"CSV extraction failed: {e}")
        return ""


def extract_text_from_txt(file_bytes: bytes) -> str:
    try:
        return file_bytes.decode("utf-8", errors="ignore").strip()
    except Exception as e:
        logger.error(f"Text extraction failed: {e}")
        return ""


def extract_text(file_bytes: bytes, filename: str) -> str:
    file_type = get_file_type(filename)
    logger.info(f"Extracting text from {filename} (type: {file_type})")

    extractors = {
        "pdf": extract_text_from_pdf,
        "excel": extract_text_from_excel,
        "image": lambda b: extract_text_from_image(b, "image"),
        "word": extract_text_from_word,
        "csv": extract_text_from_csv,
        "text": extract_text_from_txt,
    }

    extractor = extractors.get(file_type)
    if extractor:
        return extractor(file_bytes)

    return ""


_AI_READ_PROMPT = (
    "Read this file and return all the text in it, exactly as written, in reading order. Keep tables as lines with the "
    "cells separated by ' | '. Return only the text. If there is no readable text, return nothing."
)
_AI_READ_MAX_BYTES = 15 * 1024 * 1024
_AI_READ_MIME = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg"}


async def read_text_with_ai(file_bytes: bytes, filename: str) -> str:
    """Text of a photo or a scanned PDF (a file with no text layer), read by Gemini. "" if it cannot be read.

    There is no OCR program on the server, so without this every photo or scan was refused as "no text".
    """
    import base64

    import httpx

    from .config import settings

    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    mime = _AI_READ_MIME.get(ext)
    key = getattr(settings, "GEMINI_API_KEY", "") or ""
    if not mime or not key or not file_bytes or len(file_bytes) > _AI_READ_MAX_BYTES:
        return ""
    model = getattr(settings, "GEMINI_VISION_MODEL", "") or "gemini-3.8-flash"
    payload = {"contents": [{"parts": [{"text": _AI_READ_PROMPT}, {"inline_data": {"mime_type": mime, "data": base64.b64encode(file_bytes).decode()}}]}]}
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            resp = await client.post(
                f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                params={"key": key},
                json=payload,
            )
        if resp.status_code >= 400:
            logger.warning(f"AI reading of {filename} failed ({resp.status_code})")
            return ""
        parts = (((resp.json() or {}).get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
        return "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
    except Exception as e:  # the file is then refused with a plain reason, never a crash
        logger.warning(f"AI reading of {filename} failed: {redact_secrets(e)}")
        return ""


async def extract_text_or_read(file_bytes: bytes, filename: str) -> str:
    """The file's text; for a photo or a scanned PDF (nothing to extract) it is read by AI instead."""
    text = extract_text(file_bytes, filename)
    if text:
        return text
    return await read_text_with_ai(file_bytes, filename)


def chunk_text(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    if not text:
        return []

    chunks = []
    for i in range(0, len(text), chunk_size - overlap):
        chunk = text[i:i + chunk_size]
        if chunk.strip():
            chunks.append(chunk)
    return chunks


async def generate_embeddings(texts: list[str], provider: str | None = None) -> list[list[float]]:
    from .config import settings

    if not texts:
        return []

    embeddings = []

    try:
        # Gemini preferred (real embeddings); falls back to OpenAI/xAI. This is
        # independent of DEFAULT_AI_PROVIDER because DeepSeek/Grok can't embed.
        embed_provider = provider or settings.EMBEDDINGS_PROVIDER or "gemini"

        if embed_provider == "gemini" and settings.GEMINI_API_KEY:
            return await _gemini_embed_all(texts)

        from openai import AsyncOpenAI

        if embed_provider == "openai":
            api_key = settings.OPENAI_API_KEY
            base_url = None
        elif embed_provider == "qwen":
            api_key = settings.QWEN_API_KEY
            base_url = settings.QWEN_BASE_URL
        else:  # xai or fallback
            api_key = settings.OPENAI_API_KEY or settings.XAI_API_KEY
            base_url = None if settings.OPENAI_API_KEY else (settings.XAI_BASE_URL if settings.XAI_API_KEY else None)

        if api_key:
            client = AsyncOpenAI(api_key=api_key, base_url=base_url)
            for text in texts:
                response = await client.embeddings.create(
                    model="text-embedding-3-small",
                    input=text[:8000]
                )
                embeddings.append(response.data[0].embedding)
        else:
            for text in texts:
                embeddings.append([0.0] * 1536)
    except Exception as e:
        logger.error(f"Embedding failed with {provider or settings.EMBEDDINGS_PROVIDER}: {e}")
        for text in texts:
            embeddings.append([0.0] * 1536)

    return embeddings


from .qdrant import redact_secrets  # noqa: E402


async def _gemini_embed_all(texts: list[str], batch_size: int = 24) -> list[list[float]]:
    """Embed a (possibly large) list of chunks in safe Gemini batches.

    A single batchEmbedContents call fails silently on very large inputs (the
    reason big Excel exports ended up with all-zero vectors). Splitting into
    small batches with a retry keeps big files searchable.
    """
    vectors: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        batch = texts[start:start + batch_size]
        try:
            batch_vectors = await _gemini_embed_batch(batch)
            vectors.extend(batch_vectors)
        except Exception as e:
            logger.warning(f"Gemini embedding batch {start}-{start + len(batch)} failed ({redact_secrets(e)}); retrying once")
            try:
                batch_vectors = await _gemini_embed_batch(batch)
                vectors.extend(batch_vectors)
            except Exception as e2:
                logger.error(f"Gemini embedding batch retry failed ({redact_secrets(e2)}); storing zero vectors for {len(batch)} chunks")
                vectors.extend([[0.0] * 1536 for _ in batch])
    return vectors


async def _gemini_embed_batch(texts: list[str], model: str = "gemini-embedding-2", dim: int = 1536) -> list[list[float]]:
    """Batch Gemini embeddings via the batchEmbedContents endpoint."""
    import httpx

    from .config import settings

    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:batchEmbedContents"
    requests = [
        {
            "model": f"models/{model}",
            "content": {"parts": [{"text": text[:8000]}]},
            "outputDimensionality": dim,
        }
        for text in texts
    ]
    async with httpx.AsyncClient(timeout=60.0) as client:
        resp = await client.post(
            url,
            params={"key": settings.GEMINI_API_KEY},
            json={"requests": requests},
        )
        resp.raise_for_status()
        data = resp.json()
    return [e["values"] for e in data.get("embeddings", [])]


async def store_embeddings_in_qdrant(
    collection_name: str,
    vectors: list[list[float]],
    payloads: list[dict]
):
    from .qdrant import get_qdrant_client

    try:
        client = get_qdrant_client()

        points = []
        for i, (vector, payload) in enumerate(zip(vectors, payloads)):
            points.append({
                "id": str(uuid.uuid4()),
                "vector": vector,
                "payload": payload
            })

        if points:
            client.upsert(
                collection_name=collection_name,
                points=points
            )

        return True
    except Exception as e:
        logger.error(f"Failed to store in Qdrant: {e}")
        return False


async def process_file(
    file_bytes: bytes,
    filename: str,
    org_id: str,
    user_id: str,
    provider: str | None = None,
    company_name: str = "",
    industry: str = "",
    micro_vertical: str = "",
) -> dict[str, Any]:
    logger.info(f"Processing file: {filename} for org: {org_id}")

    file_id = str(uuid.uuid4())
    file_type = get_file_type(filename)

    text = await extract_text_or_read(file_bytes, filename)

    if not text:
        return {
            "file_id": file_id,
            "filename": filename,
            "status": "failed",
            "error": "Could not extract text from file",
        }

    chunks = chunk_text(text)

    metadata = {
        "file_id": file_id,
        "filename": filename,
        "file_type": file_type,
        "org_id": org_id,
        "user_id": user_id,
        "text_length": len(text),
        "chunk_count": len(chunks),
        "processed_at": datetime.utcnow().isoformat(),
        "document_type": file_type,
    }

    from .database import get_database
    db = get_database()

    doc = {
        "file_id": file_id,
        "filename": filename,
        "file_type": file_type,
        "org_id": org_id,
        "user_id": user_id,
        "text": text[:50000],
        "text_length": len(text),
        "chunks": chunks,
        "chunk_count": len(chunks),
        "insights": None,
        "insights_status": "pending",
        "created_at": datetime.utcnow(),
        "metadata": metadata,
    }

    try:
        db.documents.insert_one(doc)
    except Exception as e:
        logger.error(f"Failed to save document to MongoDB: {e}")

    if chunks:
        try:
            embeddings = await generate_embeddings(chunks, provider)

            payloads = []
            for i, chunk in enumerate(chunks):
                payloads.append({
                    "file_id": file_id,
                    "filename": filename,
                    "org_id": org_id,
                    "user_id": user_id,
                    "chunk_index": i,
                    "chunk_text": chunk[:500],
                    "document_type": file_type,
                    "processed_at": datetime.utcnow().isoformat(),
                })

            await store_embeddings_in_qdrant("documents", embeddings, payloads)
        except Exception as e:
            logger.error(f"Failed to create embeddings: {redact_secrets(e)}")

    import asyncio
    asyncio.create_task(
        _run_deep_analysis(
            file_id=file_id,
            org_id=org_id,
            filename=filename,
            file_type=file_type,
            text=text,
            company_name=company_name,
            industry=industry,
            micro_vertical=micro_vertical,
        )
    )

    # an owner's financial file updates the Financial Metrics card by itself
    from .finance_auto import auto_extract_after_upload, uploader_from_id
    asyncio.create_task(auto_extract_after_upload(file_id, org_id, uploader_from_id(user_id)))

    return {
        "file_id": file_id,
        "filename": filename,
        "file_type": file_type,
        "status": "completed",
        "text_length": len(text),
        "chunks": len(chunks),
        "insights_status": "pending",
        "message": "File processed successfully. Deep analysis running in background.",
    }


async def _run_deep_analysis(
    file_id: str,
    org_id: str,
    filename: str,
    file_type: str,
    text: str,
    company_name: str,
    industry: str,
    micro_vertical: str,
) -> None:
    """Background task: extract structured insights and write back to MongoDB."""
    try:
        from .database import get_database
        from .intelligence import extract_document_insights

        insights = await extract_document_insights(
            text=text,
            filename=filename,
            file_type=file_type,
            company_name=company_name,
            industry=industry,
            micro_vertical=micro_vertical,
        )
        try:    # meeting minutes: the real action items, with their owners and dates, instead of five loose sentences
            from .mom_parser import merge_into_insights, parse_mom

            mom = parse_mom(text)
            if mom:
                insights = merge_into_insights(insights, mom)
        except Exception as e:
            logger.warning(f"MOM reading failed for {filename}: {e}")

        db = get_database()
        if db is not None:
            db.documents.update_one(
                {"file_id": file_id, "org_id": org_id},
                {
                    "$set": {
                        "insights": insights,
                        "insights_status": "completed",
                        "insights_at": datetime.utcnow(),
                    }
                },
            )
        logger.info(f"Deep analysis complete for {filename} ({file_id})")
    except Exception as e:
        logger.error(f"Deep analysis failed for {file_id}: {e}")
        try:
            from .database import get_database
            db = get_database()
            if db is not None:
                db.documents.update_one(
                    {"file_id": file_id, "org_id": org_id},
                    {
                        "$set": {
                            "insights_status": "failed",
                            "insights_error": str(e),
                            "insights_at": datetime.utcnow(),
                        }
                    },
                )
        except Exception:
            pass


async def get_org_document_context(
    org_id: str,
    max_docs: int = 20,
    user_id: str | None = None,
) -> dict[str, Any]:
    """Return the structured context (summaries, metrics, decisions) of all
    analyzed documents for an organization. Powers dashboard widgets and the
    AI assistant's system prompt.
    """
    from .database import get_database

    db = get_database()
    if db is None:
        return {"documents": [], "summary": "", "metrics": []}

    try:
        query: dict = {"org_id": org_id}
        if user_id:
            query["user_id"] = user_id
        docs = list(
            db.documents.find(query)
            .sort("created_at", -1)
            .limit(max_docs)
        )
    except Exception as e:
        logger.error(f"Failed to load documents for org {org_id}: {e}")
        return {"documents": [], "summary": "", "metrics": []}

    out_docs = []
    aggregated_metrics = []
    category_counts: dict[str, int] = {}
    summaries_for_brief: list = []

    for d in docs:
        insights = d.get("insights") or {}
        cat = insights.get("document_category") or d.get("file_type") or "other"
        category_counts[cat] = category_counts.get(cat, 0) + 1

        for m in insights.get("key_metrics", []) or []:
            if isinstance(m, dict) and m.get("name"):
                aggregated_metrics.append({
                    "source_file": d.get("filename"),
                    "name": m.get("name", ""),
                    "value": m.get("value", ""),
                    "context": m.get("context", ""),
                })

        # Show a readable preview even before deep analysis completes, so the
        # AI never sees a bare filename for a pending/failed document.
        raw_summary = (insights.get("summary") or "").strip()
        raw_text = d.get("text") or ""
        if not raw_summary and raw_text:
            raw_summary = re.sub(r"\s+", " ", raw_text).strip()[:140]

        if raw_summary:
            summaries_for_brief.append(f"- {d.get('filename')}: {raw_summary}")

        mom = insights.get("mom")
        if not mom and raw_text:      # a MOM uploaded before the MOM reader existed is read now, from its stored text
            try:
                from .mom_parser import looks_like_mom, parse_mom

                mom = parse_mom(raw_text) if looks_like_mom(raw_text) else None
            except Exception as e:
                logger.warning(f"MOM reading failed for {d.get('filename')}: {e}")
                mom = None

        out_docs.append({
            "mom": mom,
            "file_id": d.get("file_id"),
            "filename": d.get("filename"),
            "file_type": d.get("file_type"),
            "uploaded_at": d.get("created_at").isoformat() if d.get("created_at") else None,
            "insights_status": d.get("insights_status", "pending"),
            "summary": raw_summary,
            "document_category": cat,
            "key_metrics": insights.get("key_metrics", []),
            "key_entities": insights.get("key_entities", {}),
            "decisions": insights.get("decisions", []),
            "action_items": insights.get("action_items", []),
            "qa_pairs": insights.get("qa_pairs", []),
        })

    brief_lines = []
    if out_docs:
        brief_lines.append(f"Total documents: {len(out_docs)}")
        if category_counts:
            cats = ", ".join(f"{k}: {v}" for k, v in sorted(category_counts.items(), key=lambda x: -x[1])[:5])
            brief_lines.append(f"Categories: {cats}")
        brief_lines.append("")
        brief_lines.extend(summaries_for_brief[:10])

    return {
        "documents": out_docs,
        "summary": "\n".join(brief_lines).strip(),
        "metrics": aggregated_metrics[:50],
        "category_breakdown": category_counts,
        "total_documents": len(out_docs),
        "analyzed_documents": sum(1 for d in out_docs if d["insights_status"] == "completed"),
        "pending_documents": sum(1 for d in out_docs if d["insights_status"] == "pending"),
    }


async def search_documents(
    org_id: str,
    query: str,
    top_k: int = 5,
    provider: str | None = None,
    user_id: str | None = None,
) -> list[dict[str, Any]]:
    logger.info(f"Searching documents for org: {org_id}, query: {query}")


    query_vector = None
    try:
        query_embedding = await generate_embeddings([query], provider)
        query_vector = query_embedding[0] if query_embedding and not all(v == 0.0 for v in query_embedding[0]) else None
    except Exception as e:
        logger.warning(f"Embedding generation failed for search: {e}")
        query_vector = None

    if query_vector is not None:
        try:
            from qdrant_client.models import FieldCondition, Filter, Match

            from .qdrant import get_qdrant_client

            client = get_qdrant_client()

            filter_conditions = [FieldCondition(key="org_id", match=Match(value=org_id))]
            if user_id:
                filter_conditions.append(FieldCondition(key="user_id", match=Match(value=user_id)))

            from .qdrant import vector_search

            results = vector_search(client, "documents", query_vector, top_k, Filter(must=filter_conditions))

            search_results = []
            for result in results:
                search_results.append({
                    "filename": result.payload.get("filename"),
                    "text": result.payload.get("chunk_text", ""),
                    "score": result.score,
                    "file_id": result.payload.get("file_id")
                })

            if search_results:
                return search_results
        except Exception as e:
            logger.warning(f"Qdrant search failed, falling back to Mongo: {e}")

    from .database import get_database
    db = get_database()
    if db is None:
        return []
    try:
        # Fallback path: no embeddings / Qdrant down. Scan the RECENT docs and
        # their full chunk lists in Python. This is what makes content beyond
        # the first 50k chars of large Excel exports reachable (rows after the
        # truncation point live only in `chunks`, not in `text`).
        base_query: dict = {"org_id": org_id}
        if user_id:
            base_query["user_id"] = user_id
        keywords = [w for w in re.findall(r"[A-Za-z0-9$%]{3,}", query) if w.lower() not in {"the","and","for","with","what","our","how","did","was","are","this","that","from"}][:8]

        docs = list(
            db.documents.find(
                base_query,
                {"filename": 1, "text": 1, "chunks": 1, "file_id": 1, "text_length": 1},
            )
            .sort("created_at", -1)
            .limit(40)
        )

        def _snippet_around(hay: str, pos: int, radius: int = 500) -> str:
            start = max(0, pos - radius)
            end = min(len(hay), pos + radius)
            return hay[start:end].strip()

        def _score_hits(hay: str) -> tuple[int, str]:
            lowered = hay.lower()
            hit_positions = []
            for k in keywords:
                idx = lowered.find(k.lower())
                if idx != -1:
                    hit_positions.append(idx)
            if not hit_positions:
                return 0, ""
            snippet = _snippet_around(hay, min(hit_positions))
            return len(set(kw.lower() for kw in keywords if kw.lower() in lowered)), snippet

        out = []
        for d in docs:
            filename = d.get("filename", "?")
            chunks = d.get("chunks") or []
            if chunks:
                hay = "\n".join(str(c) for c in chunks)
            else:
                hay = d.get("text") or ""
            if not hay:
                continue
            if keywords:
                hits, snippet = _score_hits(hay)
                if hits == 0:
                    continue
                score = min(0.99, 0.4 + 0.15 * hits)
            else:
                snippet = hay[:1200]
                score = 0.5
            out.append({
                "filename": filename,
                "text": snippet or hay[:1200],
                "score": score,
                "file_id": d.get("file_id"),
            })
        out.sort(key=lambda r: -r["score"])
        return out[:top_k]
    except Exception as e:
        logger.error(f"MongoDB fallback search failed: {e}")
        return []
