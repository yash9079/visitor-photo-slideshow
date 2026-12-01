import io
import uuid
from pathlib import Path
from typing import Dict, Tuple

from fastapi import HTTPException, UploadFile
from PIL import Image, ImageOps, UnidentifiedImageError

ALLOWED_PIL_FORMATS: Dict[str, Tuple[str, str]] = {
    "JPEG": ("jpg", "image/jpeg"),
    "PNG": ("png", "image/png"),
    "WEBP": ("webp", "image/webp"),
    "GIF": ("gif", "image/gif"),
}

CHUNK_SIZE = 64 * 1024  # 64 KB


async def read_limited_bytes(upload: UploadFile, max_bytes: int) -> bytes:
    """Read an uploaded file in chunks and reject immediately if it exceeds max_bytes."""
    chunks = []
    total = 0
    while True:
        chunk = await upload.read(CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"File '{upload.filename or 'upload'}' exceeds the {max_bytes // (1024 * 1024)} MB size limit.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def validate_and_sanitize_image(
    raw_bytes: bytes,
    original_filename: str,
    upload_dir: Path,
) -> Dict[str, object]:
    """
    Verify actual image bytes via Pillow (never trusting MIME headers or extensions),
    strip EXIF/GPS metadata for visitor privacy, and save with a UUID filename.
    """
    if not raw_bytes:
        raise HTTPException(status_code=400, detail=f"File '{original_filename}' is empty.")

    try:
        with Image.open(io.BytesIO(raw_bytes)) as probe:
            fmt = probe.format
            probe.verify()
    except (UnidentifiedImageError, Exception):
        raise HTTPException(
            status_code=400,
            detail=f"File '{original_filename}' is not a valid image (allowed: JPG, PNG, WebP, GIF).",
        )

    if fmt not in ALLOWED_PIL_FORMATS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported image format '{fmt}'. Allowed formats: JPG, PNG, WebP, GIF.",
        )

    ext, canonical_mime = ALLOWED_PIL_FORMATS[fmt]
    safe_filename = f"{uuid.uuid4()}.{ext}"
    upload_dir.mkdir(parents=True, exist_ok=True)
    dest_path = upload_dir / safe_filename

    with Image.open(io.BytesIO(raw_bytes)) as img:
        if fmt == "GIF" and getattr(img, "is_animated", False):
            # Save animated GIF without copying comment/metadata blocks
            img.save(dest_path, format="GIF", save_all=True)
            width, height = img.size
        else:
            # Apply EXIF orientation so phone photos don't show sideways, then drop all EXIF/GPS tags
            oriented = ImageOps.exif_transpose(img)
            if fmt == "JPEG" and oriented.mode not in ("RGB", "L"):
                oriented = oriented.convert("RGB")
            elif fmt in ("PNG", "WEBP") and oriented.mode == "P":
                oriented = oriented.convert("RGBA")

            clean_img = Image.new(oriented.mode, oriented.size)
            clean_img.paste(oriented)
            save_kwargs = {"quality": 90} if fmt in ("JPEG", "WEBP") else {}
            clean_img.save(dest_path, format=fmt, **save_kwargs)
            width, height = clean_img.size

    return {
        "filename": safe_filename,
        "original_filename": Path(original_filename or "photo").name[:120],
        "mime_type": canonical_mime,
        "size_bytes": dest_path.stat().st_size,
        "width": width,
        "height": height,
    }
