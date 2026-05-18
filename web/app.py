from __future__ import annotations

from pathlib import Path
from typing import List, Optional
import asyncio
import json
import logging
import os
import shutil
import threading
import time
import uuid

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from agent.attachments import make_attachment
from agent.config import PROJECT_ROOT, apply_no_cloud_policy, ensure_project_dirs, load_config, resolve_path
from agent.models import ChatRequest
from services.chat_service import ChatService
from web.database import WebDatabase

apply_no_cloud_policy()
CONFIG = load_config()
ensure_project_dirs(CONFIG)

# chromadb and other libs may call logging.basicConfig(), adding a StreamHandler
# to the root logger. Uvicorn's own loggers then propagate into it and print
# every line twice. Force propagate=False on all uvicorn loggers to stop this.
for _logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
    logging.getLogger(_logger_name).propagate = False

WEB_DIR = PROJECT_ROOT / "web"
TEMPLATES = Jinja2Templates(directory=str(WEB_DIR / "templates"))
TEMPLATES.env.globals["static_version"] = str(int(time.time()))

def render_template(
    request: Request,
    template_name: str,
    status_code: int = 200,
    **context,
):
    return TEMPLATES.TemplateResponse(
        request,
        template_name,
        context,
        status_code=status_code,
    )


DB = WebDatabase(CONFIG.get("web", {}).get("database_path", "./data/web_app.sqlite3"))
CHAT_SERVICE = ChatService(CONFIG)

MAX_CONCURRENT_GENERATIONS = int(CONFIG.get("web", {}).get("max_concurrent_generations", 1))
GENERATION_SEMAPHORE = asyncio.Semaphore(MAX_CONCURRENT_GENERATIONS)
MAX_UPLOAD_MB = int(CONFIG.get("web", {}).get("max_upload_mb", 50))

app = FastAPI(title="Local AI Math/Bio Agent")
app.add_middleware(
    SessionMiddleware,
    secret_key=os.getenv("WEB_SESSION_SECRET", "change-this-secret-before-real-deployment"),
    same_site="lax",
    https_only=False,
)
app.mount("/static", StaticFiles(directory=str(WEB_DIR / "static")), name="static")


def current_user(request: Request) -> Optional[dict]:
    user_id = request.session.get("user_id")
    if not user_id:
        return None
    return DB.get_user(int(user_id))


def require_user(request: Request) -> dict:
    user = current_user(request)
    if user is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return user


def redirect_if_anonymous(request: Request):
    user = current_user(request)
    if user is None:
        return RedirectResponse("/login", status_code=303)
    return None


def safe_filename(filename: str) -> str:
    name = Path(filename or "uploaded_file").name
    name = name.replace("/", "_").replace("\\", "_")
    return name[:180] or "uploaded_file"


async def save_uploads(user_id: int, chat_id: int, files: List[UploadFile]) -> list:
    upload_root = resolve_path(CONFIG.get("uploads", {}).get("web_upload_dir", "./data/web_uploads"))
    chat_dir = upload_root / f"user_{user_id}" / f"chat_{chat_id}"
    chat_dir.mkdir(parents=True, exist_ok=True)

    saved = []
    max_bytes = MAX_UPLOAD_MB * 1024 * 1024

    for file in files:
        if not file.filename:
            continue

        original_name = safe_filename(file.filename)
        stored_name = f"{uuid.uuid4().hex}_{original_name}"
        stored_path = chat_dir / stored_name

        size = 0
        with stored_path.open("wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > max_bytes:
                    out.close()
                    stored_path.unlink(missing_ok=True)
                    raise HTTPException(status_code=413, detail=f"File exceeds {MAX_UPLOAD_MB} MB: {original_name}")
                out.write(chunk)

        attachment = make_attachment(
            stored_path,
            original_name=original_name,
            mime_type=file.content_type,
        )
        saved.append({
            "attachment": attachment,
            "meta": {
                "original_name": original_name,
                "stored_path": str(stored_path),
                "kind": attachment.kind,
                "mime_type": file.content_type,
                "size_bytes": size,
            },
        })

    return saved


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    if current_user(request) is None:
        return RedirectResponse("/login", status_code=303)
    return RedirectResponse("/chat", status_code=303)


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
#    return TEMPLATES.TemplateResponse("login.html", {"request": request, "error": None})
    return render_template(request, "login.html", error=None,)


@app.post("/login")
async def login(request: Request, username: str = Form(...), password: str = Form(...)):
    user = DB.authenticate(username, password)
    if user is None:
#        return TEMPLATES.TemplateResponse("login.html", {"request": request, "error": "계정명 또는 비밀번호가 올바르지 않습니다."}, status_code=400)
        return render_template(request, "login.html", error="Invalid username or password",)
    request.session["user_id"] = int(user["id"])
    return RedirectResponse("/chat", status_code=303)


@app.get("/register", response_class=HTMLResponse)
async def register_page(request: Request):
    #return TEMPLATES.TemplateResponse("register.html", {"request": request, "error": None})
    return render_template(request, "register.html", error=None,)


@app.post("/register")
async def register(request: Request, username: str = Form(...), password: str = Form(...)):
    try:
        user_id = DB.create_user(username, password)
    except ValueError as exc:
#        return TEMPLATES.TemplateResponse("register.html", {"request": request, "error": str(exc)}, status_code=400)
        return render_template(request, "login.html", error="이미 존재하는 username입니다.",)
    request.session["user_id"] = int(user_id)
    return RedirectResponse("/chat", status_code=303)


@app.post("/logout")
async def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/login", status_code=303)


@app.get("/chat", response_class=HTMLResponse)
async def chat_page(request: Request):
    redirect = redirect_if_anonymous(request)
    if redirect:
        return redirect
    user = current_user(request)
    # return TEMPLATES.TemplateResponse("chat.html", {"request": request, "user": user})
    return render_template(request, "chat.html", user=user,)


@app.get("/api/me")
async def api_me(user: dict = Depends(require_user)):
    return {"id": user["id"], "username": user["username"]}


@app.get("/api/chats")
async def api_list_chats(user: dict = Depends(require_user)):
    return {"chats": DB.list_chats(user["id"])}


@app.post("/api/chats")
async def api_create_chat(user: dict = Depends(require_user)):
    chat_id = DB.create_chat(user["id"], "New chat")
    return {"chat_id": chat_id}


@app.patch("/api/chats/{chat_id}")
async def api_rename_chat(
    chat_id: int,
    title: str = Form(...),
    user: dict = Depends(require_user),
):
    if not DB.rename_chat(user["id"], chat_id, title):
        raise HTTPException(status_code=404, detail="Chat not found")
    return {"ok": True}


@app.delete("/api/chats/{chat_id}")
async def api_delete_chat(chat_id: int, user: dict = Depends(require_user)):
    if not DB.delete_chat(user["id"], chat_id):
        raise HTTPException(status_code=404, detail="Chat not found")
    return {"ok": True}


@app.get("/api/chats/{chat_id}/messages")
async def api_messages(chat_id: int, user: dict = Depends(require_user)):
    chat = DB.get_chat(user["id"], chat_id)
    if chat is None:
        raise HTTPException(status_code=404, detail="Chat not found")
    return {"chat": chat, "messages": DB.list_messages(user["id"], chat_id)}


@app.post("/api/chats/{chat_id}/messages")
async def api_send_message(
    chat_id: int,
    question: str = Form(...),
    files: List[UploadFile] = File(default=[]),
    show_thinking: bool = Form(False),
    num_predict: Optional[int] = Form(None),
    user: dict = Depends(require_user),
):
    chat = DB.get_chat(user["id"], chat_id)
    if chat is None:
        raise HTTPException(status_code=404, detail="Chat not found")

    saved_files = await save_uploads(user["id"], chat_id, files)
    attachments = [item["attachment"] for item in saved_files]
    attachment_meta = [item["meta"] for item in saved_files]

    user_message_id = DB.add_message(chat_id, "user", question, attachment_meta)
    for meta in attachment_meta:
        DB.add_uploaded_file(
            user_id=user["id"],
            chat_id=chat_id,
            message_id=user_message_id,
            original_name=meta["original_name"],
            stored_path=meta["stored_path"],
            kind=meta["kind"],
            mime_type=meta.get("mime_type"),
            size_bytes=meta["size_bytes"],
        )

    DB.update_chat_title_if_default(user["id"], chat_id, question.strip().replace("\n", " ")[:60] or "New chat")

    request = ChatRequest(
        question=question,
        attachments=attachments,
        show_thinking=show_thinking,
        num_predict_override=num_predict,
    )

    async with GENERATION_SEMAPHORE:
        response = await run_in_threadpool(CHAT_SERVICE.handle, request)

    assistant_message_id = DB.add_message(chat_id, "assistant", response.answer, [])

    return {
        "user_message_id": user_message_id,
        "assistant_message_id": assistant_message_id,
        "answer": response.answer,
        "decision": response.decision.__dict__,
        "artifacts": response.artifacts,
    }


@app.post("/api/chats/{chat_id}/messages/stream")
async def api_stream_message(
    chat_id: int,
    question: str = Form(...),
    files: List[UploadFile] = File(default=[]),
    show_thinking: bool = Form(False),
    num_predict: Optional[int] = Form(None),
    user: dict = Depends(require_user),
):
    chat = DB.get_chat(user["id"], chat_id)
    if chat is None:
        raise HTTPException(status_code=404, detail="Chat not found")

    saved_files = await save_uploads(user["id"], chat_id, files)
    attachments = [item["attachment"] for item in saved_files]
    attachment_meta = [item["meta"] for item in saved_files]

    user_message_id = DB.add_message(chat_id, "user", question, attachment_meta)
    for meta in attachment_meta:
        DB.add_uploaded_file(
            user_id=user["id"],
            chat_id=chat_id,
            message_id=user_message_id,
            original_name=meta["original_name"],
            stored_path=meta["stored_path"],
            kind=meta["kind"],
            mime_type=meta.get("mime_type"),
            size_bytes=meta["size_bytes"],
        )

    DB.update_chat_title_if_default(
        user["id"], chat_id, question.strip().replace("\n", " ")[:60] or "New chat"
    )

    chat_request = ChatRequest(
        question=question,
        attachments=attachments,
        show_thinking=show_thinking,
        num_predict_override=num_predict,
    )

    async def event_stream():
        yield f"data: {json.dumps({'type': 'status', 'text': '요청 처리 준비 중...'}, ensure_ascii=False)}\n\n"

        async with GENERATION_SEMAPHORE:
            queue: asyncio.Queue = asyncio.Queue()
            loop = asyncio.get_running_loop()

            def progress_cb(msg: str) -> None:
                asyncio.run_coroutine_threadsafe(queue.put({"type": "status", "text": msg}), loop)

            def worker() -> None:
                try:
                    for item in CHAT_SERVICE.handle_streaming(
                        chat_request, progress_callback=progress_cb
                    ):
                        asyncio.run_coroutine_threadsafe(queue.put(item), loop)
                except Exception as exc:
                    asyncio.run_coroutine_threadsafe(
                        queue.put({"type": "error", "text": str(exc)}), loop
                    )
                finally:
                    asyncio.run_coroutine_threadsafe(queue.put(None), loop)

            t = threading.Thread(target=worker, daemon=True)
            t.start()

            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=1200.0)
                except asyncio.TimeoutError:
                    yield f"data: {json.dumps({'type': 'error', 'text': '응답 생성 시간이 초과되었습니다.'}, ensure_ascii=False)}\n\n"
                    break
                if item is None:
                    break
                yield f"data: {json.dumps(item, ensure_ascii=False)}\n\n"
                if item.get("type") == "done":
                    answer = item.get("answer", "")
                    DB.add_message(chat_id, "assistant", answer, [])
                    break
                if item.get("type") == "error":
                    break

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
