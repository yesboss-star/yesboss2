import asyncio
import logging
import os
from datetime import datetime
from typing import Any

from bson import ObjectId
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from ..core.ai_client import get_ai_response, get_chat_response
from ..core.database import get_database
from ..core.file_processor import ALLOWED_EXTENSIONS
from ..core.url_guard import UnsafeURLError, safe_httpx_get
from ..dependencies.auth import get_current_user, get_current_user_optional
from ..dependencies.scope import is_org_member, is_org_owner
from ..dependencies.tenant import assert_org_access
from ..utils.helpers import safe_filename, safe_path_segment

router = APIRouter()
logger = logging.getLogger("yesboss.strategy_chat")


def get_user_org_id(user) -> str | None:
    if hasattr(user, 'user_metadata') and user.user_metadata:
        return user.user_metadata.get("organization_id")
    return None


def _self_ids(current_user) -> list[str]:
    uid = getattr(current_user, "id", None) or getattr(current_user, "uid", None)
    email = (getattr(current_user, "email", "") or "").strip().lower()
    return [x for x in (uid, email) if x]


async def _file_scope(db, current_user, org_id: str):
    """Return (is_owner, self_filter) for org file access.

    Owners see every file in the org; everyone else only sees files they
    created/uploaded (created_by / user_id matches their uid or email).

    Robustness: if is_org_owner fails due to stale org_id / co-owner edge,
    but the user has role 'owner' and is a member of the org, treat as owner
    so the Owner's Uploaded Data is not mysteriously empty (the reported bug).
    """
    if await is_org_owner(db, org_id, current_user):
        return True, {}
    # Fallback: owner role + membership → treat as owner for file visibility
    try:
        from ..dependencies.scope import is_org_member
        uid = getattr(current_user, "id", None) or getattr(current_user, "uid", None)
        if uid and await is_org_member(db, org_id, current_user):
            u = db.users.find_one({"uid": uid}, {"role": 1})
            if u and (u.get("role") or "").strip().lower() == "owner":
                return True, {}
    except Exception:
        pass
    ids = _self_ids(current_user)
    return False, {"$or": [{"created_by": {"$in": ids}}, {"user_id": {"$in": ids}}]}


async def _can_access_file(db, current_user, *, doc=None, file_doc=None) -> bool:
    """Owner of the file's org, or the file's creator, may access it."""
    uid = getattr(current_user, "id", None) or getattr(current_user, "uid", None)
    email = (getattr(current_user, "email", "") or "").strip().lower()
    records = []
    if doc is not None:
        records.append((doc.get("org_id") or "", doc.get("user_id") or doc.get("created_by") or ""))
    if file_doc is not None:
        records.append((file_doc.get("organization_id") or "", file_doc.get("created_by") or file_doc.get("user_id") or ""))
    for org_id, owner in records:
        if org_id and await is_org_owner(db, org_id, current_user):
            return True
        owner_str = owner.strip().lower() if isinstance(owner, str) else str(owner or "")
        if owner_str and (owner_str == email or owner_str == (uid or "").lower()):
            return True
    return False


class Message(BaseModel):
    role: str
    content: str
    timestamp: str | None = None


class ChatRequest(BaseModel):
    message: str
    context: dict[str, Any] | None = None
    history: list[Message] | None = None
    organization_id: str | None = None


class ExpertResponse(BaseModel):
    expert: str
    response: str
    confidence: float
    sources: list[str] | None = None


class ExecutiveResponse(BaseModel):
    message: str
    expert_responses: list[ExpertResponse]
    action_items: list[str] | None = None
    timestamp: str


async def _fetch_url_text(url: str, timeout: float = 30.0, max_retries: int = 1) -> str:
    """Fetch a URL and return its text content, handling gzip decompression errors."""
    import httpx
    last_error = None
    for attempt in range(1 + max_retries):
        try:
            headers = {}
            if attempt > 0:
                headers["Accept-Encoding"] = "identity"
            resp = await safe_httpx_get(url, timeout=timeout, headers=headers)
            resp.raise_for_status()
            return resp.text
        except UnsafeURLError:
            raise HTTPException(status_code=400, detail="That URL is not allowed.")
        except httpx.HTTPStatusError as e:
            raise HTTPException(status_code=400, detail=f"Failed to fetch URL (status {e.response.status_code})")
        except httpx.TimeoutException:
            raise HTTPException(status_code=400, detail="URL fetch timed out")
        except Exception as e:
            err_str = str(e)
            if "decompressobj" in err_str or "decompress" in err_str.lower() or "gzip" in err_str.lower():
                last_error = e
                continue
            raise HTTPException(status_code=400, detail=f"Could not fetch URL: {err_str}")
    raise HTTPException(status_code=400, detail=f"Could not fetch URL (decompression error after retry): {last_error}")


async def scrape_website_text(url: str) -> str:
    try:
        text = await _fetch_url_text(url, timeout=8.0)
        if not text:
            return ""
        import re
        text = re.sub(r'<script[^>]*>.*?</script>', '', text, flags=re.DOTALL)
        text = re.sub(r'<style[^>]*>.*?</style>', '', text, flags=re.DOTALL)
        text = re.sub(r'<[^>]+>', ' ', text)
        text = re.sub(r'\s+', ' ', text).strip()
        return text[:3000]
    except HTTPException:
        raise
    except Exception as e:
        logger.warning(f"Website scrape failed for {url}: {e}")
    return ""


@router.post("/chat")
async def strategy_chat(request: ChatRequest, current_user = Depends(get_current_user_optional)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    org_id = request.organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    user_id = getattr(current_user, 'id', None) if current_user else None

    from ..core.prompt_engine import MasterPromptEngine
    engine = MasterPromptEngine(db)
    context_block = await engine.build_prompt(
        org_id=org_id,
        user_id=user_id,
        agent_type="business_analyst",
    )

    # Append cross-company industry recommendations if available
    try:
        org = db.organizations.find_one({"_id": ObjectId(org_id) if ObjectId.is_valid(org_id) else org_id})
        if org:
            from ..core.learning import learning
            ind = org.get("industry", "")
            mv = org.get("micro_vertical", "")
            if ind:
                recs = learning.get_industry_recommendations(ind, mv)
                if recs.get("recommendations"):
                    rec_lines = []
                    for r in recs["recommendations"]:
                        rec_lines.append(f"- {r['title']}")
                    context_block += (
                        f"\n\n===== CROSS-COMPANY BENCHMARKS =====\n"
                        f"Industry: {ind}" + (f" / {mv}" if mv else "") + "\n"
                        + "\n".join(rec_lines) + "\n"
                        + f"(Based on {recs.get('total_outcomes_analyzed', 0)} anonymized goal outcomes across similar companies)\n"
                        + "========================================\n"
                    )
    except Exception as e:
        logger.warning(f"Could not load industry recommendations: {e}")

    conversation_history = []
    if request.history:
        for msg in request.history[-6:]:
            conversation_history.append({"role": msg.role, "content": msg.content})

    is_kpi_extraction = "data_sufficient" in request.message and "kpis" in request.message

    if is_kpi_extraction:
        system_prompt = (
            "You are a KPI extraction engine. Output valid JSON matching the schema in the user message.\n\n"
            "RULES:\n"
            "- Output valid JSON conforming to the schema requested. You may wrap it in ```json ... ``` fences.\n"
            "- Analyze the DOCUMENTS section carefully. Extract concrete numbers, metrics, and data points.\n"
            "- Base every KPI suggestion on specific data found in the documents (revenue, customers, sales, churn, margins, etc.).\n"
            "- Look for embedded numeric data in row-level transactional content — invoice amounts, opportunity sizes, quantities, dates, customer names, etc. These are valid data points that can be aggregated into KPIs.\n"
            "- Set data_sufficient to true if documents exist and contain ANY numbers at all (including invoice line items, opportunity rows, amounts, quantities). Only set it to false if all documents are completely empty of numeric data.\n"
            "- Never invent or guess data not present in the context.\n"
            "- Do NOT repeat existing KPIs listed in the user message.\n"
            "- Be specific for this business's actual industry and micro-vertical."
        )
    else:
        system_prompt = (
            "You are an AI Business Analyst on the user's strategy dashboard. You behave like ChatGPT: "
            "concise, direct, conversational, and useful.\n\n"
            "PRIME DIRECTIVE — DATA HONESTY:\n"
            "- First, read the CONTEXT block. Use ONLY the data actually present there (goals, tasks, team, documents, organization, etc.).\n"
            "- Never invent numbers, percentages, names, dates, or facts that are not in the context.\n"
            "- If the user asks something the context cannot answer, say plainly which ONE specific piece of data is missing and ask the user to add it (e.g. 'Upload your latest sales report (PDF or CSV) and I'll break it down by month.'). Be specific — name the exact file or field you need.\n"
            "- If the user asks something that is NOT about their business data (general business question, strategy, definitions, frameworks, etc.), answer from your own knowledge.\n\n"
            "RESPONSE STYLE:\n"
            "- Be concise. Short paragraphs, tight bullet lists, no filler. No hype, no exaggeration.\n"
            "- Lead with the answer. Skip preambles like 'Great question!' or 'Certainly!'.\n"
            "- Use **bold** for key numbers, names, and the single most important takeaway.\n"
            "- Default to 1–4 short bullets or 2–4 sentences. Expand only when the user asks for detail.\n"
            "- Reference real context items by name (e.g. goal title, document name) when relevant.\n\n"
            "WHEN THE QUESTION IS UNCLEAR:\n"
            "- If the question is vague or could mean several things, ask ONE short clarifying question instead of guessing. Offer 2–3 quick options if helpful.\n"
            "- Prefer counter-questions that move the conversation forward (e.g. 'Are you asking about revenue this month, or quarter-to-date?').\n"
            "- If the user says something like 'help me with my business', acknowledge briefly and ask the single most useful next question.\n\n"
            "WHEN DATA IS MISSING:\n"
            "- Say in one sentence what you can see, and one sentence what specific data you need.\n"
            "- Be specific: name the exact document, field, or value you need (e.g. 'I need your customer count and churn % for the last quarter — upload a CSV or PDF and I'll analyze it.').\n"
            "- Do not list every possible missing field — pick the highest-leverage one.\n\n"
            "PROACTIVE KPI SUGGESTION:\n"
            "- When you mention a specific metric, KPI, or measurable number in your answer, end the reply with a single short line: "
            "'💡 Want to track this as a KPI on your dashboard? Just say *add this as a KPI* or click the **+ Add as KPI** button below.'\n"
            "- Do NOT add this line if the answer is purely conceptual (definitions, frameworks, general advice) with no specific metric.\n\n"
            "TONE:\n"
            "- Friendly, sharp, on point. Like a sharp analyst in a chat, not a consultant in a deck."
        )

    user_prompt = f"{context_block}\n\nQuestion: {request.message}"

    messages = [{"role": "system", "content": system_prompt}]
    messages.extend(conversation_history)
    messages.append({"role": "user", "content": user_prompt})

    ai_response = ""
    try:
        ai_response = await get_chat_response(
            messages=messages,
            temperature=0.7,
            max_tokens=3000,
        )
    except Exception as e:
        logger.error(f"AI chat failed: {e}")
        org = db.organizations.find_one({"_id": ObjectId(org_id) if ObjectId.is_valid(org_id) else org_id})
        org_name = org.get("name", "Your Organization") if org else "Your Organization"
        quote_count = context_block.count('"')
        ai_response = (
            f"I'm having trouble connecting to my AI engine. Here's what I know about {org_name}:\n\n"
            f"I found {quote_count} data points in your organization. "
            f"Please try your question again in a moment."
        )

    action_items = []
    lines = ai_response.split("\n")
    gathering = False
    for line in lines:
        stripped = line.strip()
        if stripped.lower().startswith(("action item", "recommend", "next step", "suggest")):
            gathering = True
            continue
        if gathering and stripped.startswith("- ") and len(stripped) > 3:
            action_items.append(stripped[2:].strip())
        elif gathering and stripped == "":
            gathering = False
    if not action_items:
        action_items = [
            "Review the insights above",
            "Ask follow-up questions for deeper analysis",
            "Upload documents for richer business analysis"
        ]

    expert_responses = [ExpertResponse(
        expert="Business Analyst",
        response=ai_response[:400] + ("..." if len(ai_response) > 400 else ""),
        confidence=0.92,
        sources=["Organization Data", "AI Analysis"]
    )]

    return ExecutiveResponse(
        message=ai_response,
        expert_responses=expert_responses,
        action_items=action_items,
        timestamp=datetime.utcnow().isoformat()
    )


@router.post("/upload-and-analyze")
async def upload_and_analyze(
    file: UploadFile = File(...),
    organization_id: str = Form(...),
    current_user = Depends(get_current_user_optional)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    if not file.filename:
        raise HTTPException(status_code=400, detail="Filename is required")

    ext = "." + file.filename.lower().split(".")[-1]
    allowed = {".pdf", ".docx", ".txt", ".csv", ".xlsx", ".xls", ".png", ".jpg", ".jpeg"}
    if ext not in allowed:
        raise HTTPException(status_code=400, detail=f"File type {ext} not allowed")

    contents = await file.read()
    if len(contents) > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large (max 25MB)")

    import asyncio
    import uuid

    from ..core.file_processor import (
        _run_deep_analysis,
        chunk_text,
        extract_text_or_read,
        generate_embeddings,
        store_embeddings_in_qdrant,
    )

    text = await extract_text_or_read(contents, file.filename)
    if not text:
        if ext in (".png", ".jpg", ".jpeg") or ext == ".pdf":
            raise HTTPException(
                status_code=400,
                detail=f"No readable text found in {file.filename}. It looks like a photo or a scan. "
                       "Upload a text-based PDF or a Word file, or paste the notes into the chat.",
            )
        raise HTTPException(status_code=400, detail=f"No readable text found in {file.filename}. The file may be empty or damaged.")

    file_id = str(uuid.uuid4())
    file_type = ext[1:]

    upload_dir = f"uploads/chat/{safe_path_segment(organization_id)}"
    os.makedirs(upload_dir, exist_ok=True)
    unique_name = f"{file_id}_{safe_filename(file.filename)}"
    file_path = os.path.join(upload_dir, unique_name)
    with open(file_path, "wb") as f:
        f.write(contents)

    # Org context so the deep analysis has company/industry to work with.
    company_name = ""
    industry = ""
    micro_vertical = ""
    try:
        from bson import ObjectId as _OID
        org = db.organizations.find_one(
            {"_id": _OID(organization_id) if _OID.is_valid(organization_id) else organization_id}
        )
        if org:
            company_name = org.get("name") or ""
            industry = org.get("industry") or ""
            micro_vertical = org.get("micro_vertical") or ""
    except Exception:
        pass

    chunks = chunk_text(text)
    doc = {
        "file_id": file_id,
        "filename": file.filename,
        "file_path": file_path,
        "file_type": file_type,
        "org_id": organization_id,
        "user_id": getattr(current_user, 'id', None) or "",
        "text": text[:50000],
        "text_length": len(text),
        "chunks": chunks,
        "chunk_count": len(chunks),
        "insights": None,
        "insights_status": "pending",
        "created_at": datetime.utcnow(),
        "metadata": {
            "file_id": file_id,
            "filename": file.filename,
            "org_id": organization_id,
            "text_length": len(text),
        }
    }
    db.documents.insert_one(doc)

    # Embed in safe batches; even if it fails, deep analysis below still runs.
    try:
        embeddings = await generate_embeddings(chunks)
        user_id_val = getattr(current_user, 'id', None) or ""
        payloads = []
        for i, chunk in enumerate(chunks):
            payloads.append({
                "file_id": file_id,
                "filename": file.filename,
                "org_id": organization_id,
                "user_id": user_id_val,
                "chunk_index": i,
                "chunk_text": chunk[:500],
                "document_type": file_type,
                "processed_at": datetime.utcnow().isoformat()
            })
        if payloads:
            await store_embeddings_in_qdrant("documents", embeddings, payloads)
    except Exception as e:
        logger.warning(f"Embedding failed for chat upload: {e}")

    # Deep analysis = the step that makes the file readable by the AI. Previous
    # chat/data uploads skipped this, which is why they showed as filename-only.
    asyncio.create_task(
        _run_deep_analysis(
            file_id=file_id,
            org_id=organization_id,
            filename=file.filename,
            file_type=file_type,
            text=text,
            company_name=company_name,
            industry=industry,
            micro_vertical=micro_vertical,
        )
    )

    # an owner's financial file updates the Financial Metrics card by itself
    from ..core.finance_auto import auto_extract_after_upload

    asyncio.create_task(auto_extract_after_upload(file_id, organization_id, current_user))

    return {
        "file_id": file_id,
        "filename": file.filename,
        "file_type": file_type,
        "status": "completed",
        "insights_status": "pending",
        "text_preview": text[:500],
        "text_length": len(text),
        "message": f"File '{file.filename}' uploaded and analyzed. You can now ask questions about it."
    }


@router.post("/upload-url")
async def upload_from_url(
    url: str = Form(...),
    organization_id: str = Form(...),
    current_user = Depends(get_current_user_optional)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    import httpx
    last_fetch_error = None
    contents = None
    content_type = ""
    for attempt in range(2):
        try:
            headers = {}
            if attempt > 0:
                headers["Accept-Encoding"] = "identity"
            resp = await safe_httpx_get(url, timeout=30.0, headers=headers)
            if resp.status_code != 200:
                raise HTTPException(status_code=400, detail=f"Failed to fetch URL (status {resp.status_code})")
            contents = resp.content
            content_type = resp.headers.get("content-type", "")
            break
        except UnsafeURLError:
            raise HTTPException(status_code=400, detail="That URL is not allowed.")
        except httpx.TimeoutException:
            raise HTTPException(status_code=400, detail="URL fetch timed out")
        except HTTPException:
            raise
        except Exception as e:
            err_str = str(e)
            if "decompressobj" in err_str or "decompress" in err_str.lower() or "gzip" in err_str.lower():
                last_fetch_error = e
                continue
            raise HTTPException(status_code=400, detail=f"Could not fetch URL: {err_str}")
    if contents is None:
        raise HTTPException(status_code=400, detail=f"Could not fetch URL (decompression error after retry): {last_fetch_error}")
    if len(contents) > 25 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large (max 25MB)")

    import mimetypes
    import re
    import uuid
    from urllib.parse import unquote

    from ..core.file_processor import chunk_text, extract_text_or_read, generate_embeddings, store_embeddings_in_qdrant

    is_html = "html" in content_type
    ext_map = {
        "application/pdf": ".pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
        "application/vnd.ms-excel": ".xls",
        "text/csv": ".csv",
        "text/plain": ".txt",
        "image/png": ".png",
        "image/jpeg": ".jpg",
    }

    if is_html:
        html_raw = contents.decode("utf-8", errors="ignore")
        title_match = re.search(r'<title[^>]*>(.*?)</title>', html_raw, re.DOTALL)
        page_title = title_match.group(1).strip() if title_match else "Untitled Page"
        text = re.sub(r'<script[^>]*>.*?</script>', '', html_raw, flags=re.DOTALL)
        text = re.sub(r'<style[^>]*>.*?</style>', '', text, flags=re.DOTALL)
        text = re.sub(r'<[^>]+>', ' ', text)
        text = re.sub(r'\s+', ' ', text).strip()
        text = text[:100000]
        if not text:
            raise HTTPException(status_code=400, detail="Could not extract readable content from that web page.")
        filename = f"{page_title[:50].replace('/', '_').replace(':', '_')}.txt"
        ext = ".txt"
        file_type = "text"
        file_id = str(uuid.uuid4())
        upload_dir = f"uploads/chat/{safe_path_segment(organization_id)}"
        os.makedirs(upload_dir, exist_ok=True)
        unique_name = f"{file_id}_{safe_filename(filename)}"
        file_path = os.path.join(upload_dir, unique_name)
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(text)
        doc = {
            "file_id": file_id, "filename": filename, "file_path": file_path,
            "file_type": file_type, "org_id": organization_id,
            "user_id": getattr(current_user, 'id', None) or "",
            "text": text[:50000], "text_length": len(text),
            "chunks": chunk_text(text), "chunk_count": 0,
            "created_at": datetime.utcnow(),
            "metadata": {"file_id": file_id, "filename": filename, "org_id": organization_id,
                         "text_length": len(text), "source_url": url, "source_type": "webpage"}
        }
        doc["chunk_count"] = len(doc["chunks"])
        db.documents.insert_one(doc)
        try:
            embeddings = await generate_embeddings(doc["chunks"])
            user_id_val = getattr(current_user, 'id', None) or ""
            payloads = []
            for i, chunk in enumerate(doc["chunks"]):
                payloads.append({
                    "file_id": file_id, "filename": filename, "org_id": organization_id,
                    "user_id": user_id_val,
                    "chunk_index": i, "chunk_text": chunk[:500],
                    "document_type": "webpage", "processed_at": datetime.utcnow().isoformat()
                })
            await store_embeddings_in_qdrant("documents", embeddings, payloads)
        except Exception as e:
            logger.warning(f"Embedding failed for webpage: {e}")
        return {
            "file_id": file_id, "filename": filename, "file_type": file_type,
            "status": "completed", "text_preview": text[:500],
            "text_length": len(text),
            "message": f"Web page '{page_title}' scraped and analyzed ({len(text)} chars). You can now ask questions about it."
        }

    ext = ".txt"
    for ct, e in ext_map.items():
        if ct in content_type:
            ext = e
            break

    filename = f"url-import{ext}"
    guessed = mimetypes.guess_type(url)[0]
    if guessed:
        for ct, e in ext_map.items():
            if ct == guessed:
                ext = e
                break

    url_path = unquote(url.split("?")[0].split("/")[-1])
    if "." in url_path:
        orig_ext = "." + url_path.rsplit(".", 1)[1].lower()
        if orig_ext in ALLOWED_EXTENSIONS:
            ext = orig_ext
            filename = url_path

    text = await extract_text_or_read(contents, filename)
    if not text:
        raise HTTPException(
            status_code=400,
            detail="Could not extract text from the file at this URL. "
                   "The file may be password-protected, scanned (image-only PDF), or in an unsupported format. "
                   "Try uploading the file directly using the paperclip button instead."
        )

    file_id = str(uuid.uuid4())
    file_type = ext[1:]

    upload_dir = f"uploads/chat/{safe_path_segment(organization_id)}"
    os.makedirs(upload_dir, exist_ok=True)
    unique_name = f"{file_id}_{safe_filename(filename)}"
    file_path = os.path.join(upload_dir, unique_name)
    with open(file_path, "wb") as f:
        f.write(contents)

    doc = {
        "file_id": file_id,
        "filename": filename,
        "file_path": file_path,
        "file_type": file_type,
        "org_id": organization_id,
        "user_id": getattr(current_user, 'id', None) or "",
        "text": text[:50000],
        "text_length": len(text),
        "chunks": chunk_text(text),
        "chunk_count": 0,
        "created_at": datetime.utcnow(),
        "metadata": {
            "file_id": file_id,
            "filename": filename,
            "org_id": organization_id,
            "text_length": len(text),
            "source_url": url,
        }
    }
    doc["chunk_count"] = len(doc["chunks"])
    db.documents.insert_one(doc)

    try:
        embeddings = await generate_embeddings(doc["chunks"])
        user_id_val = getattr(current_user, 'id', None) or ""
        payloads = []
        for i, chunk in enumerate(doc["chunks"]):
            payloads.append({
                "file_id": file_id,
                "filename": filename,
                "org_id": organization_id,
                "user_id": user_id_val,
                "chunk_index": i,
                "chunk_text": chunk[:500],
                "document_type": file_type,
                "processed_at": datetime.utcnow().isoformat()
            })
        await store_embeddings_in_qdrant("documents", embeddings, payloads)
    except Exception as e:
        logger.warning(f"Embedding failed for URL upload: {e}")

    from ..core.finance_auto import auto_extract_after_upload

    asyncio.create_task(auto_extract_after_upload(file_id, organization_id, current_user))

    return {
        "file_id": file_id,
        "filename": filename,
        "file_type": file_type,
        "status": "completed",
        "text_preview": text[:500],
        "text_length": len(text),
        "message": f"File from URL '{url}' uploaded and analyzed ({filename}). You can now ask questions about it."
    }


@router.get("/experts")
async def get_experts():
    return {
        "experts": [
            {
                "id": "analyst",
                "name": "Business Analyst",
                "description": "Analyzes business data including goals, tasks, team metrics, documents, and provides strategic insights based on your industry, micro-vertical, and organization data",
                "example_questions": [
                    "What's our overall progress this week?",
                    "Which goals need attention?",
                    "How is team productivity looking?",
                    "What should we prioritize?",
                    "Are we on track for our targets?",
                    "What does my uploaded data tell about my business?",
                    "What KPIs should I focus on for my industry?"
                ]
            }
        ]
    }


@router.get("/files")
async def list_org_files(
    organization_id: str | None = None,
    current_user = Depends(get_current_user)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    org_id = organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    # Robustness: if the requested org is stale (user switched org, localStorage
    # has old id), fall back to one of the user's actual orgs so Uploaded Data
    # does not show 0 files after a domain/org recreate.
    if not await is_org_member(db, org_id, current_user):
        from ..dependencies.scope import resolve_user_org_ids
        user_orgs = await resolve_user_org_ids(db, current_user)
        if user_orgs:
            # If the requested org is not in the user's set, pick their first real org
            if org_id not in user_orgs and str(org_id).lower() not in {str(o).lower() for o in user_orgs}:
                alt = next(iter(user_orgs))
                # Re-validate with the corrected org
                if await is_org_member(db, alt, current_user):
                    org_id = alt
                else:
                    raise HTTPException(status_code=403, detail="Access denied")
            else:
                raise HTTPException(status_code=403, detail="Access denied")
        else:
            raise HTTPException(status_code=403, detail="Access denied")

    _, self_filter = await _file_scope(db, current_user, org_id)

    files_query: dict = {"organization_id": org_id, **self_filter}
    docs_query: dict = {"org_id": org_id, **self_filter}

    uploaded_files = list(db.files.find(files_query).sort("created_at", -1).limit(50))
    processed_docs = list(db.documents.find(docs_query).sort("created_at", -1).limit(50))

    seen = set()
    all_files = []

    for f in uploaded_files:
        fid = str(f.get("_id", ""))
        seen.add(fid)
        all_files.append({
            "id": fid,
            "filename": f.get("filename", "unknown"),
            "file_type": f.get("file_type", "unknown"),
            "source": "upload",
            "ai_status": "upload_only",
            "created_at": f.get("created_at", "").isoformat() if hasattr(f.get("created_at"), "isoformat") else str(f.get("created_at", "")),
        })

    for d in processed_docs:
        fid = d.get("file_id", "")
        if fid not in seen:
            seen.add(fid)
            insights = d.get("insights") or {}
            raw_summary = (insights.get("summary") or "").strip()
            if not raw_summary and d.get("text"):
                raw_summary = " ".join(str(d.get("text")).split())[:140]
            all_files.append({
                "id": fid,
                "filename": d.get("filename", "unknown"),
                "file_type": d.get("file_type", "unknown"),
                "source": "chat-upload",
                "text_length": d.get("text_length", 0),
                "ai_status": d.get("insights_status", "pending"),
                "summary": raw_summary,
                "file_id": fid,
                "created_at": d.get("created_at", "").isoformat() if hasattr(d.get("created_at"), "isoformat") else str(d.get("created_at", "")),
            })

    return {"files": all_files, "total": len(all_files)}


@router.get("/files/{file_id}")
async def get_file_detail(
    file_id: str,
    current_user = Depends(get_current_user)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    doc = db.documents.find_one({"file_id": file_id})
    if doc and not await _can_access_file(db, current_user, doc=doc):
        doc = None

    f = None
    if not doc:
        from bson import ObjectId
        f = db.files.find_one({"_id": ObjectId(file_id) if ObjectId.is_valid(file_id) else file_id})
        if f and not await _can_access_file(db, current_user, file_doc=f):
            f = None

    if not doc and not f:
        raise HTTPException(status_code=404, detail="File not found")

    if f:
        return {"file": {"id": file_id, "filename": f.get("filename"), "file_type": f.get("file_type"), "source": "upload"}}

    return {
        "file": {
            "id": doc.get("file_id"),
            "filename": doc.get("filename"),
            "file_type": doc.get("file_type"),
            "source": "chat-upload" if doc.get("user_id") else "processed",
            "text_length": doc.get("text_length"),
            "text_preview": doc.get("text", "")[:2000],
            "created_at": doc.get("created_at", "").isoformat() if hasattr(doc.get("created_at"), "isoformat") else str(doc.get("created_at", "")),
        }
    }


@router.post("/files/{file_id}/re-analyze")
async def re_analyze_file(
    file_id: str,
    current_user = Depends(get_current_user)
):
    """Re-run deep analysis (+ embeddings) for an uploaded document.

    Fixes files that were uploaded before every upload ran the deep-analysis
    step (they appeared as filename-only in the AI) or whose embeddings failed.
    """
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    doc = db.documents.find_one({"file_id": file_id})
    if not doc:
        raise HTTPException(status_code=404, detail="File not found")
    if not await _can_access_file(db, current_user, doc=doc):
        raise HTTPException(status_code=403, detail="Access denied")

    org_id = doc.get("org_id") or doc.get("organization_id")
    filename = doc.get("filename") or "document"
    file_type = doc.get("file_type") or "other"
    chunks = doc.get("chunks") or []
    # Rebuild the full text from chunks when available (chunks are not truncated,
    # unlike the stored `text` field which is capped at 50k chars).
    if chunks:
        full_text = "\n".join(str(c) for c in chunks)
    else:
        full_text = doc.get("text") or ""

    org_name = industry = micro_vertical = ""
    if org_id:
        try:
            from bson import ObjectId as _OID
            org = db.organizations.find_one({"_id": _OID(org_id) if _OID.is_valid(org_id) else org_id})
            if org:
                org_name = org.get("name") or ""
                industry = org.get("industry") or ""
                micro_vertical = org.get("micro_vertical") or ""
        except Exception:
            pass

    # 1) Re-embed (batched & safe). Replace old points for this file first so we
    #    never accumulate stale/zero vectors.
    try:
        from qdrant_client.models import FieldCondition, Filter, Match

        from ..core.file_processor import generate_embeddings, store_embeddings_in_qdrant
        from ..core.qdrant import get_qdrant_client

        qclient = get_qdrant_client()
        try:
            qclient.delete(
                collection_name="documents",
                points_selector=Filter(must=[FieldCondition(key="file_id", match=Match(value=file_id))]),
            )
        except Exception:
            pass  # collection may not exist yet

        if chunks:
            embeddings = await generate_embeddings(chunks)
            user_id_val = doc.get("user_id") or ""
            payloads = []
            for i, chunk in enumerate(chunks):
                payloads.append({
                    "file_id": file_id,
                    "filename": filename,
                    "org_id": org_id or "",
                    "user_id": user_id_val,
                    "chunk_index": i,
                    "chunk_text": chunk[:500],
                    "document_type": file_type,
                    "processed_at": datetime.utcnow().isoformat(),
                })
            await store_embeddings_in_qdrant("documents", embeddings, payloads)
    except Exception as e:
        logger.warning(f"Re-embedding failed for {file_id}: {e}")

    # 2) Deep analysis (the step that gives the AI a real summary).
    from ..core.file_processor import _run_deep_analysis

    await _run_deep_analysis(
        file_id=file_id,
        org_id=org_id or "",
        filename=filename,
        file_type=file_type,
        text=full_text or filename,
        company_name=org_name,
        industry=industry,
        micro_vertical=micro_vertical,
    )

    fresh = db.documents.find_one({"file_id": file_id}) or {}
    insights = fresh.get("insights") or {}
    return {
        "file_id": file_id,
        "filename": filename,
        "ai_status": fresh.get("insights_status", "completed"),
        "summary": insights.get("summary") or ((" ".join(str(fresh.get("text") or "").split()))[:140] if fresh.get("text") else ""),
        "message": "File re-analyzed successfully.",
    }


@router.delete("/files/{file_id}")
async def delete_file(
    file_id: str,
    organization_id: str | None = None,
    current_user = Depends(get_current_user)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    doc = db.documents.find_one({"file_id": file_id})
    if doc and not await _can_access_file(db, current_user, doc=doc):
        doc = None

    f = None
    if not doc:
        from bson import ObjectId
        f = db.files.find_one({"_id": ObjectId(file_id) if ObjectId.is_valid(file_id) else file_id})
        if f and not await _can_access_file(db, current_user, file_doc=f):
            f = None

    if not doc and not f:
        raise HTTPException(status_code=404, detail="File not found")

    if doc:
        file_path = doc.get("file_path")
        if file_path and os.path.exists(file_path):
            os.remove(file_path)
        db.documents.delete_one({"file_id": file_id})
        from ..core.finance_auto import forget_file_figures
        from ..core.memory import aforget_document

        forget_file_figures(db, doc.get("org_id"), file_id)  # the finance figures read from it go too
        await aforget_document(file_id)  # its searchable text goes too, so answers can no longer quote it
        return {"success": True, "message": f"File '{doc.get('filename', 'unknown')}' deleted"}

    file_path = f.get("file_path")
    if file_path and os.path.exists(file_path):
        os.remove(file_path)
    db.files.delete_one({"_id": f["_id"]})
    from ..core.finance_auto import forget_file_figures

    forget_file_figures(db, f.get("organization_id"), str(f["_id"]))
    return {"success": True, "message": f"File '{f.get('filename', 'unknown')}' deleted"}


class RenameFileRequest(BaseModel):
    filename: str


@router.patch("/files/{file_id}")
async def rename_file(
    file_id: str,
    payload: RenameFileRequest,
    current_user = Depends(get_current_user)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    new_name = (payload.filename or "").strip()
    if not new_name:
        raise HTTPException(status_code=400, detail="Filename is required")
    if len(new_name) > 255:
        raise HTTPException(status_code=400, detail="Filename too long (max 255 chars)")

    if "/" in new_name or "\\" in new_name or "\x00" in new_name:
        raise HTTPException(status_code=400, detail="Filename contains invalid characters")

    doc = db.documents.find_one({"file_id": file_id})
    if doc and not await _can_access_file(db, current_user, doc=doc):
        doc = None

    f = None
    if not doc:
        from bson import ObjectId
        f = db.files.find_one({"_id": ObjectId(file_id) if ObjectId.is_valid(file_id) else file_id})
        if f and not await _can_access_file(db, current_user, file_doc=f):
            f = None

    if not doc and not f:
        raise HTTPException(status_code=404, detail="File not found")

    if doc:
        db.documents.update_one(
            {"file_id": file_id},
            {"$set": {"filename": new_name, "metadata.filename": new_name}}
        )
        return {"success": True, "file_id": file_id, "filename": new_name}

    db.files.update_one(
        {"_id": f["_id"]},
        {"$set": {"filename": new_name}}
    )
    return {"success": True, "file_id": file_id, "filename": new_name}


@router.get("/files/{file_id}/download")
async def download_file(
    file_id: str,
    current_user = Depends(get_current_user)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    doc = db.documents.find_one({"file_id": file_id})
    if doc and not await _can_access_file(db, current_user, doc=doc):
        doc = None

    f = None
    if not doc:
        from bson import ObjectId
        f = db.files.find_one({"_id": ObjectId(file_id) if ObjectId.is_valid(file_id) else file_id})
        if f and not await _can_access_file(db, current_user, file_doc=f):
            f = None

    if doc and doc.get("file_path") and os.path.exists(doc["file_path"]):
        return FileResponse(
            doc["file_path"],
            filename=doc["filename"],
            media_type="application/octet-stream"
        )

    if f and f.get("file_path") and os.path.exists(f["file_path"]):
        return FileResponse(
            f["file_path"],
            filename=f["filename"],
            media_type="application/octet-stream"
        )

    if doc and doc.get("text"):
        content = doc.get("text", "")[:100000]
        filename = doc.get("filename", "download.txt")
        return Response(
            content=content,
            media_type="text/plain",
            headers={"Content-Disposition": f"attachment; filename={filename}.txt"}
        )

    raise HTTPException(status_code=404, detail="File not found or not downloadable")


@router.get("/history")
async def get_chat_history(
    organization_id: str | None = None,
    limit: int = 20,
    current_user = Depends(get_current_user_optional)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    org_id = organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    history = list(db.executive_chat_history.find(
        {"organization_id": org_id}
    ).sort("created_at", -1).limit(limit))

    for item in history:
        item["_id"] = str(item["_id"])

    return {"history": history}


@router.post("/history")
async def save_chat_message(
    message: Message,
    organization_id: str | None = None,
    current_user = Depends(get_current_user_optional)
):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    org_id = organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    user_id = getattr(current_user, 'id', None) or str(current_user) if current_user else None

    message_doc = {
        "organization_id": org_id,
        "user_id": user_id,
        "role": message.role,
        "content": message.content,
        "created_at": datetime.utcnow()
    }

    result = db.executive_chat_history.insert_one(message_doc)
    message_doc["_id"] = str(result.inserted_id)

    return {"message": message_doc}


# ---------------------------------------------------------------------------
# Unified Smart Ask — combines strategy context + intent classification + delegation
# ---------------------------------------------------------------------------

class AskRequest(BaseModel):
    message: str
    organization_id: str | None = None
    session_id: str | None = None
    conversation_history: list[dict[str, Any]] | None = None


class AskResponse(BaseModel):
    type: str  # "answer" | "question" | "delegate" | "meeting"
    response: str | None = None
    question: dict[str, Any] | None = None
    delegate: dict[str, Any] | None = None
    meeting: dict[str, Any] | None = None
    session_id: str | None = None


@router.post("/ask", response_model=AskResponse)
async def unified_ask(request: AskRequest, current_user = Depends(get_current_user_optional)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    org_id = request.organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    user_id = getattr(current_user, 'id', None) if current_user else None

    try:
        from ..api.assistant import AskRequest as AssistantAskReq
        from ..api.assistant import ChatContext
        from ..api.assistant import smart_ask as _assistant_ask

        ctx = ChatContext(organization_id=org_id)
        if user_id:
            ctx.user_email = user_id

        assistant_req = AssistantAskReq(
            message=request.message,
            context=ctx,
            conversation_history=request.conversation_history,
        )

        result = await _assistant_ask(assistant_req)

        if isinstance(result, dict):
            resp_type = result.get("type", "answer")
            return AskResponse(
                type=resp_type,
                response=result.get("response"),
                question=result.get("question"),
                delegate=result.get("delegate"),
                meeting=result.get("meeting"),
                session_id=request.session_id,
            )

        return AskResponse(type="answer", response=str(result), session_id=request.session_id)

    except ImportError:
        pass
    except Exception as e:
        logger.warning(f"Assistant ask fallback: {e}")

    # Fallback: use strategy chat's own AI
    from ..core.prompt_engine import MasterPromptEngine
    engine = MasterPromptEngine(db)
    context_block = await engine.build_prompt(org_id=org_id, user_id=user_id, agent_type="business_analyst")

    system_prompt = (
        "You are an AI Business Analyst. Answer concisely using ONLY the context below. "
        "If the context lacks the data, say what's missing and ask for one specific upload.\n\n"
        f"{context_block}"
    )

    raw = await get_ai_response(
        prompt=request.message,
        system_prompt=system_prompt,
        temperature=0.5,
        max_tokens=3000,
    )

    return AskResponse(type="answer", response=raw, session_id=request.session_id)


class PersonSearchRequest(BaseModel):
    query: str
    organization_id: str | None = None


@router.post("/people/search")
async def search_people(request: PersonSearchRequest, current_user = Depends(get_current_user_optional)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    org_id = request.organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    q = request.query.lower().strip()
    members = list(db.org_chart_members.find({
        "organization_id": org_id,
        "$or": [
            {"name": {"$regex": q, "$options": "i"}},
            {"email": {"$regex": q, "$options": "i"}},
            {"role": {"$regex": q, "$options": "i"}},
            {"department": {"$regex": q, "$options": "i"}},
        ]
    }).limit(10))

    results = []
    for m in members:
        results.append({
            "id": str(m["_id"]),
            "name": m.get("name", ""),
            "email": m.get("email", ""),
            "role": m.get("role", ""),
            "department": m.get("department", ""),
        })

    return {"people": results}


class DelegateRequest(BaseModel):
    goal_title: str
    goal_description: str | None = None
    assignee_email: str
    priority: str = "medium"
    due_date: str | None = None
    department: str | None = None
    organization_id: str | None = None


@router.post("/delegate")
async def delegate_task(request: DelegateRequest, current_user = Depends(get_current_user_optional)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    org_id = request.organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    user_id = getattr(current_user, 'id', None) if current_user else None

    goal_doc = {
        "title": request.goal_title,
        "description": request.goal_description or "",
        "priority": request.priority,
        "status": "active",
        "assignee_email": request.assignee_email,
        "assignee_id": [request.assignee_email],
        "assignee_name": [request.assignee_email],
        "department": request.department or "",
        "organization_id": org_id,
        "created_by": user_id,
        "goal_type": "short_term",
        "duration": "one_time",
        "due_date": request.due_date,
        "created_at": datetime.utcnow(),
        "updated_at": datetime.utcnow(),
    }

    if request.due_date:
        goal_doc["due_date"] = request.due_date

    goal_result = db.goals.insert_one(goal_doc)
    goal_doc["_id"] = str(goal_result.inserted_id)

    task_doc = {
        "title": f"Execute: {request.goal_title}",
        "description": request.goal_description or "",
        "priority": request.priority,
        "status": "pending",
        "assignee_email": request.assignee_email,
        "assignee_id": [request.assignee_email],
        "goal_id": str(goal_result.inserted_id),
        "department": request.department or "",
        "organization_id": org_id,
        "created_by": user_id,
        "due_date": request.due_date,
        "created_at": datetime.utcnow(),
        "updated_at": datetime.utcnow(),
        "escalation_level": 0,
        "owner_escalated": False,
        "owner_escalated_at": None,
    }

    task_result = db.tasks.insert_one(task_doc)
    task_doc["_id"] = str(task_result.inserted_id)

    try:
        from ..agents.task_interaction_agent import notify_cliq_assignments

        notify_cliq_assignments(db, task_doc)
    except Exception as e:
        logger.warning("cliq assign failed: %s", e)

    from ..core.notification_service import create_and_deliver as _notify
    asyncio.create_task(_notify(
        user_id=request.assignee_email,
        org_id=org_id,
        type="goal_assigned",
        title="New Goal Assigned",
        message=f"You've been assigned: {request.goal_title}",
        link=f"/goals/{goal_result.inserted_id}",
        email=request.assignee_email,
    ))

    from ..agents.frequency_agent import process_goal as _freq_goal
    asyncio.create_task(_freq_goal(goal_doc, org_id))
    from ..agents.frequency_agent import process_task as _freq_task
    asyncio.create_task(_freq_task(task_doc, org_id))

    from .tasks import push_new_task_to_providers
    push_new_task_to_providers(db, task_doc, org_id)   # into the assignee's own Google Tasks / Zoho To-Do

    return {
        "goal": goal_doc,
        "task": task_doc,
        "assignee": request.assignee_email,
    }


# ---------------------------------------------------------------------------
# Session management
# ---------------------------------------------------------------------------

class SessionCreate(BaseModel):
    title: str | None = None
    organization_id: str | None = None


class SessionUpdate(BaseModel):
    title: str | None = None
    context: dict[str, Any] | None = None


async def _session_for(db, session_id: str, current_user) -> dict:
    """Load a strategy-chat session the caller is allowed to touch (member of its org)."""
    if not ObjectId.is_valid(session_id):
        raise HTTPException(status_code=404, detail="Session not found")
    session = db.strategy_chat_sessions.find_one({"_id": ObjectId(session_id)})
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    await assert_org_access(db, session.get("organization_id"), current_user)
    return session


@router.post("/sessions")
async def create_session(request: SessionCreate, current_user = Depends(get_current_user_optional)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    org_id = request.organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    user_id = getattr(current_user, 'id', None) if current_user else None

    session_doc = {
        "organization_id": org_id,
        "user_id": user_id,
        "title": request.title or f"Strategy Chat {datetime.utcnow().strftime('%b %d')}",
        "messages": [],
        "context": {},
        "created_at": datetime.utcnow(),
        "updated_at": datetime.utcnow(),
    }

    result = db.strategy_chat_sessions.insert_one(session_doc)
    session_doc["_id"] = str(result.inserted_id)

    return {"session": session_doc}


@router.get("/sessions")
async def list_sessions(organization_id: str | None = None, current_user = Depends(get_current_user_optional)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    org_id = organization_id or get_user_org_id(current_user)
    if not org_id:
        raise HTTPException(status_code=400, detail="Organization ID required")

    sessions = list(db.strategy_chat_sessions.find(
        {"organization_id": org_id}
    ).sort("updated_at", -1).limit(50))

    for s in sessions:
        s["_id"] = str(s["_id"])

    return {"sessions": sessions}


@router.get("/sessions/{session_id}")
async def get_session(session_id: str, current_user = Depends(get_current_user_optional)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    session = await _session_for(db, session_id, current_user)

    session["_id"] = str(session["_id"])
    return {"session": session}


@router.delete("/sessions/{session_id}")
async def delete_session(session_id: str, current_user = Depends(get_current_user_optional)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    await _session_for(db, session_id, current_user)
    db.strategy_chat_sessions.delete_one({"_id": ObjectId(session_id)})
    return {"success": True}


@router.post("/sessions/{session_id}/messages")
async def save_session_message(session_id: str, message: Message, current_user = Depends(get_current_user_optional)):
    db = get_database()
    if db is None:
        raise HTTPException(status_code=500, detail="Database not configured")

    await _session_for(db, session_id, current_user)

    msg_doc = {
        "role": message.role,
        "content": message.content,
        "timestamp": message.timestamp or datetime.utcnow().isoformat(),
    }

    db.strategy_chat_sessions.update_one(
        {"_id": ObjectId(session_id)},
        {"$push": {"messages": msg_doc}, "$set": {"updated_at": datetime.utcnow()}}
    )

    return {"message": msg_doc}
