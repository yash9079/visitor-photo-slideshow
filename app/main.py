from pathlib import Path
from typing import List, Optional

from fastapi import FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import settings
from app.db import (
    find_returning_visitor,
    get_connection,
    get_visitor_active_photos,
    hash_identifier,
    init_db,
    pop_next_slide,
    record_upload_batch,
)
from app.validation import read_limited_bytes, validate_and_sanitize_image

BASE_APP_DIR = Path(__file__).resolve().parent
templates = Jinja2Templates(directory=str(BASE_APP_DIR / "templates"))

app = FastAPI(title="Visitor Photo Slideshow", version="1.0.0")
app.mount("/static", StaticFiles(directory=str(BASE_APP_DIR / "static")), name="static")


@app.on_event("startup")
def on_startup() -> None:
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    init_db(settings.database_path)


@app.get("/health")
def health_check() -> dict:
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def upload_page(request: Request) -> HTMLResponse:
    return HTMLResponse(templates.get_template("upload.html").render({
        "request": request,
        "max_file_size_mb": settings.max_file_size_mb,
        "max_files_per_upload": settings.max_files_per_upload,
        "slide_duration_seconds": settings.slide_duration_seconds,
    }))


@app.get("/display", response_class=HTMLResponse)
def display_page(request: Request) -> HTMLResponse:
    return HTMLResponse(templates.get_template("display.html").render({
        "request": request,
        "slide_duration_seconds": settings.slide_duration_seconds,
    }))


@app.post("/api/visitors/lookup")
def lookup_visitor(
    name: str = Form(...),
    pin_or_email: Optional[str] = Form(default=None),
    visitor_token: Optional[str] = Form(default=None),
) -> dict:
    cleaned_name = name.strip()
    if not cleaned_name:
        raise HTTPException(status_code=400, detail="Visitor name is required.")

    contact_hash = hash_identifier(pin_or_email, settings.secret_salt)
    with get_connection(settings.database_path) as conn:
        visitor = find_returning_visitor(conn, cleaned_name, contact_hash, visitor_token)
        if not visitor:
            return {"returning": False, "visitor_name": cleaned_name, "previous_photo_count": 0}
        prev_photos = get_visitor_active_photos(conn, visitor["id"])
        return {
            "returning": True,
            "visitor_name": visitor["display_name"],
            "previous_photo_count": len(prev_photos),
        }


@app.post("/api/upload", status_code=201)
async def upload_photos(
    name: str = Form(...),
    consent: str = Form(...),
    pin_or_email: Optional[str] = Form(default=None),
    visitor_token: Optional[str] = Form(default=None),
    files: List[UploadFile] = File(...),
) -> JSONResponse:
    cleaned_name = name.strip()
    if not cleaned_name or len(cleaned_name) > 80:
        raise HTTPException(status_code=400, detail="Please enter a valid name (1-80 characters).")

    if consent.strip().lower() not in ("true", "1", "yes", "on"):
        raise HTTPException(
            status_code=400,
            detail="Public display consent is required before uploading photos.",
        )

    if not files or len(files) > settings.max_files_per_upload:
        raise HTTPException(
            status_code=400,
            detail=f"Please upload between 1 and {settings.max_files_per_upload} photos at a time.",
        )

    saved_photos = []
    created_paths: List[Path] = []
    try:
        for upload in files:
            raw_bytes = await read_limited_bytes(upload, settings.max_file_size_bytes)
            meta = validate_and_sanitize_image(
                raw_bytes=raw_bytes,
                original_filename=upload.filename or "photo.jpg",
                upload_dir=settings.upload_dir,
            )
            created_paths.append(settings.upload_dir / str(meta["filename"]))
            saved_photos.append(meta)

        contact_hash = hash_identifier(pin_or_email, settings.secret_salt)
        with get_connection(settings.database_path) as conn:
            result = record_upload_batch(
                conn=conn,
                display_name=cleaned_name,
                contact_hash=contact_hash,
                visitor_token=visitor_token,
                saved_photos=saved_photos,
            )
    except Exception:
        for p in created_paths:
            if p.exists():
                p.unlink(missing_ok=True)
        raise

    return JSONResponse(
        status_code=201,
        content={
            **result,
            "slide_duration_seconds": settings.slide_duration_seconds,
        },
    )


@app.get("/api/slideshow/next")
def get_next_slide(cursor: int = 0) -> dict:
    with get_connection(settings.database_path) as conn:
        slide = pop_next_slide(conn, ambient_cursor=cursor)
    return {
        **slide,
        "slide_duration_seconds": settings.slide_duration_seconds,
    }


@app.get("/api/slideshow/status")
def get_slideshow_status() -> dict:
    with get_connection(settings.database_path) as conn:
        queued_count = conn.execute(
            "SELECT COUNT(*) AS c FROM slideshow_queue WHERE played_at IS NULL"
        ).fetchone()["c"]
        active_photo_count = conn.execute(
            "SELECT COUNT(*) AS c FROM photos WHERE is_active = 1"
        ).fetchone()["c"]
        visitor_count = conn.execute("SELECT COUNT(*) AS c FROM visitors").fetchone()["c"]
    return {
        "queued_count": queued_count,
        "active_photo_count": active_photo_count,
        "visitor_count": visitor_count,
        "slide_duration_seconds": settings.slide_duration_seconds,
    }


@app.delete("/api/visitors/{visitor_id}/photos")
def delete_visitor_photos(
    visitor_id: str,
    x_visitor_token: Optional[str] = Header(default=None),
    x_admin_token: Optional[str] = Header(default=None),
) -> dict:
    with get_connection(settings.database_path) as conn:
        visitor = conn.execute("SELECT * FROM visitors WHERE id = ?", (visitor_id,)).fetchone()
        if not visitor:
            raise HTTPException(status_code=404, detail="Visitor not found.")

        is_admin = x_admin_token and x_admin_token == settings.admin_token
        is_owner = x_visitor_token and x_visitor_token == visitor["visitor_token"]
        if not (is_admin or is_owner):
            raise HTTPException(status_code=403, detail="Invalid visitor or admin token.")

        photos = conn.execute(
            "SELECT filename FROM photos WHERE visitor_id = ? AND is_active = 1",
            (visitor_id,),
        ).fetchall()

        conn.execute("BEGIN IMMEDIATE;")
        conn.execute("UPDATE photos SET is_active = 0 WHERE visitor_id = ?", (visitor_id,))
        conn.execute(
            "UPDATE slideshow_queue SET played_at = COALESCE(played_at, CURRENT_TIMESTAMP) WHERE visitor_id = ?",
            (visitor_id,),
        )
        conn.execute("COMMIT;")

    for row in photos:
        (settings.upload_dir / row["filename"]).unlink(missing_ok=True)

    return {"removed_count": len(photos), "visitor_id": visitor_id}


@app.get("/uploads/{filename}")
def serve_upload(filename: str) -> FileResponse:
    safe_name = Path(filename).name
    target = (settings.upload_dir / safe_name).resolve()
    if target.parent != settings.upload_dir.resolve() or not target.exists():
        raise HTTPException(status_code=404, detail="Photo not found.")
    return FileResponse(target)
