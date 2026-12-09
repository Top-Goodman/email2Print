import asyncio
import base64
import os
import re
import secrets
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import TemplateError
from pydantic import BaseModel

from app import ipp, printer
from app.config import load_config
from app.db import DB
from app.processor import active_template
from app.templates_engine import TEMPLATE_NAME_RE, render_string, safe_template_path, sample_context

cfg = load_config(require_mail=False)

app = FastAPI(title="mail2print Admin", docs_url=None, redoc_url=None, openapi_url=None)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
PRINT_TPLS_DIR = Path(cfg.templates_dir)
LOG_FILE = Path(cfg.log_file)
STATIC_DIR.mkdir(parents=True, exist_ok=True)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))

_db = None


def db() -> DB:
    global _db
    if _db is None:
        _db = DB(cfg.db_path)
    return _db


# ── optional HTTP Basic auth ─────────────────────────────────────────────────
@app.middleware("http")
async def basic_auth(request: Request, call_next):
    if cfg.webui_password and request.url.path != "/healthz":
        ok = False
        header = request.headers.get("authorization", "")
        if header.lower().startswith("basic "):
            try:
                user, _, pwd = base64.b64decode(header[6:]).decode("utf-8").partition(":")
                ok = secrets.compare_digest(user, cfg.webui_username) and \
                    secrets.compare_digest(pwd, cfg.webui_password)
            except (ValueError, UnicodeDecodeError):
                ok = False
        if not ok:
            return Response("Authentication required", status_code=401,
                            headers={"WWW-Authenticate": 'Basic realm="mail2print"'})
    return await call_next(request)


def _list_print_templates():
    if not PRINT_TPLS_DIR.exists():
        return []
    return [f.name for f in sorted(PRINT_TPLS_DIR.iterdir()) if f.is_file() and TEMPLATE_NAME_RE.match(f.name)]


def _sanitize_dom_id(value: str) -> str:
    sanitized = re.sub(r"[^a-zA-Z0-9_-]", "-", value)
    sanitized = re.sub(r"-+", "-", sanitized).strip("-")
    return sanitized or "template"


def _template_entry(name: str, active: str) -> dict:
    return {"name": name, "active": name == active, "dom_id": _sanitize_dom_id(name),
            "url_name": quote(name, safe="")}


def _tpl_path(name: str):
    path = safe_template_path(str(PRINT_TPLS_DIR), name)
    return Path(path) if path else None


@app.get("/healthz")
async def healthz():
    return PlainTextResponse("ok")


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    stats = db().stats()
    recent, _ = db().list_jobs(limit=10)
    return templates.TemplateResponse(request, "dashboard.html", {**stats, "recent": recent,
                                                                  "active_page": "dashboard"})


@app.get("/jobs", response_class=HTMLResponse)
async def job_history(request: Request, page: int = 1, status: str = "", sender: str = ""):
    per_page = 20
    _, total = db().list_jobs(status=status, sender=sender, limit=1)
    total_pages = max(1, (total + per_page - 1) // per_page)
    page = max(1, min(page, total_pages))
    jobs, _ = db().list_jobs(status=status, sender=sender, limit=per_page, offset=(page - 1) * per_page)
    return templates.TemplateResponse(request, "jobs.html", {
        "jobs": jobs, "page": page, "total_pages": total_pages,
        "filter_status": status, "filter_sender": sender, "active_page": "jobs",
    })


@app.get("/mail-templates", response_class=HTMLResponse)
async def tmpl_manager(request: Request):
    active = active_template(cfg)
    tpls = [_template_entry(name, active) for name in _list_print_templates()]
    return templates.TemplateResponse(request, "templates.html", {
        "templates": tpls, "active": active, "active_page": "templates",
    })


class NewTemplatePayload(BaseModel):
    name: str
    content: str = ""


class SavePayload(BaseModel):
    content: str


@app.post("/mail-templates/new")
async def create_template(payload: NewTemplatePayload):
    name = payload.name.strip()
    if not name.endswith(".j2"):
        name += ".j2"
    path = _tpl_path(name)
    if path is None:
        return JSONResponse({"error": "Invalid name (letters, digits, _ - . only)"}, status_code=400)
    if path.exists():
        return JSONResponse({"error": "Already exists"}, status_code=409)
    PRINT_TPLS_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(payload.content or "<!-- New template -->\n", encoding="utf-8")
    return JSONResponse({"ok": True, "name": name})


@app.post("/mail-templates/preview")
async def preview_template(payload: SavePayload):
    """Render unsaved template source with sample data (sandboxed)."""
    try:
        html = render_string(payload.content, sample_context())
    except TemplateError as exc:
        return JSONResponse({"error": f"Template error: {exc}"}, status_code=400)
    return JSONResponse({"html": html})


@app.post("/mail-templates/activate/{name}")
async def activate_template(name: str):
    if name not in _list_print_templates():
        return JSONResponse({"error": "Template not found"}, status_code=404)
    Path(cfg.active_template_file).parent.mkdir(parents=True, exist_ok=True)
    Path(cfg.active_template_file).write_text(name, encoding="utf-8")
    return JSONResponse({"ok": True, "active": name})


@app.get("/mail-templates/{name}/content")
async def get_template_content(name: str):
    path = _tpl_path(name)
    if path is None or not path.is_file():
        return JSONResponse({"error": "Not found"}, status_code=404)
    return JSONResponse({"name": name, "content": path.read_text(encoding="utf-8", errors="replace")})


@app.put("/mail-templates/{name}/save")
async def save_template(name: str, payload: SavePayload):
    path = _tpl_path(name)
    if path is None:
        return JSONResponse({"error": "Invalid name"}, status_code=400)
    try:
        render_string(payload.content, sample_context())
    except TemplateError as exc:
        return JSONResponse({"error": f"Not saved, template error: {exc}"}, status_code=400)
    PRINT_TPLS_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(payload.content, encoding="utf-8")
    return JSONResponse({"ok": True, "name": name})


@app.delete("/mail-templates/{name}")
async def delete_template(name: str):
    if name not in _list_print_templates():
        return JSONResponse({"error": "Not found"}, status_code=404)
    if name == active_template(cfg):
        return JSONResponse({"error": "Cannot delete the active template"}, status_code=409)
    (PRINT_TPLS_DIR / name).unlink()
    return JSONResponse({"ok": True})


@app.get("/logs", response_class=HTMLResponse)
async def log_viewer(request: Request):
    return templates.TemplateResponse(request, "logs.html", {"active_page": "logs"})


def tail_lines(path: Path, n: int = 150, block: int = 64 * 1024) -> list[str]:
    """Last n lines without reading the whole file."""
    if not path.exists():
        return []
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        data = b""
        while size > 0 and data.count(b"\n") <= n:
            step = min(block, size)
            size -= step
            f.seek(size)
            data = f.read(step) + data
    return data.decode("utf-8", errors="replace").splitlines()[-n:]


@app.get("/logs/stream")
async def log_stream():
    async def event_generator():
        for line in tail_lines(LOG_FILE):
            yield f"data: {line}\n\n"
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        LOG_FILE.touch(exist_ok=True)
        f = open(LOG_FILE, encoding="utf-8", errors="replace")
        try:
            f.seek(0, os.SEEK_END)
            inode = os.fstat(f.fileno()).st_ino
            while True:
                line = f.readline()
                if line:
                    yield f"data: {line.rstrip()}\n\n"
                    continue
                await asyncio.sleep(1)
                try:  # follow log rotation
                    st = os.stat(LOG_FILE)
                    if st.st_ino != inode or st.st_size < f.tell():
                        f.close()
                        f = open(LOG_FILE, encoding="utf-8", errors="replace")
                        inode = os.fstat(f.fileno()).st_ino
                except FileNotFoundError:
                    pass
        finally:
            f.close()
    return StreamingResponse(event_generator(), media_type="text/event-stream")


def _printer_status() -> dict:
    return printer.get_printer_state(ipp.IPPClient(cfg.cups_server, timeout=5), cfg.printer_name)


@app.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request):
    env_keys = [
        "IMAP_SERVER", "IMAP_PORT", "IMAP_SECURITY", "EMAIL_ACCOUNT", "IMAP_PRINTED_FOLDER", "IMAP_FAILED_FOLDER",
        "SMTP_SERVER", "SMTP_PORT", "SMTP_SECURITY", "SMTP_USERNAME", "FROM_ADDRESS",
        "CUPS_SERVER", "PRINTER_NAME", "PRINT_TIMEOUT", "SLEEP_TIME", "ALLOWED_ATTACHMENT_TYPES",
        "ALLOWED_SENDERS", "ALLOW_ALL_SENDERS", "REQUIRE_SENDER_AUTH", "CONFIRM_TEMPLATE", "OFFICE_CONVERT",
        "MAX_ATTACHMENT_MB", "MAX_JOBS_PER_SENDER_PER_HOUR", "ADMIN_EMAIL",
    ]
    env_vals = {k: os.getenv(k) or "—" for k in env_keys}
    if env_vals["ALLOWED_SENDERS"] == "—" and os.getenv("ALLOWED_RECIPIENTS"):
        env_vals["ALLOWED_SENDERS"] = os.getenv("ALLOWED_RECIPIENTS") + "  (from ALLOWED_RECIPIENTS)"
    pstate = await asyncio.to_thread(_printer_status)
    heartbeat = "—"
    try:
        heartbeat = Path(cfg.heartbeat_file).read_text().strip().replace("T", " ")
    except OSError:
        pass
    return templates.TemplateResponse(request, "settings.html", {
        "env": env_vals, "printer": pstate, "printer_name": cfg.printer_name, "warnings": cfg.warnings,
        "heartbeat": heartbeat, "active_page": "settings",
    })


@app.get("/api/stats")
async def api_stats():
    return db().stats()


@app.get("/api/printer")
async def api_printer():
    return await asyncio.to_thread(_printer_status)


@app.get("/api/health")
async def api_health():
    try:
        hb = datetime.fromisoformat(Path(cfg.heartbeat_file).read_text().strip())
        age = (datetime.now() - hb).total_seconds()
    except (OSError, ValueError):
        age = None
    return {"last_imap_poll_age_s": age, "warnings": cfg.warnings}
