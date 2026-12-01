import hashlib
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Generator, List, Optional


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def normalize_name(name: str) -> str:
    return " ".join(name.strip().lower().split())


def hash_identifier(value: Optional[str], salt: str) -> Optional[str]:
    if not value:
        return None
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    return hashlib.sha256(f"{salt}:{cleaned}".encode("utf-8")).hexdigest()


def init_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=10.0)
    try:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS visitors (
                id TEXT PRIMARY KEY,
                display_name TEXT NOT NULL,
                normalized_name TEXT NOT NULL,
                contact_hash TEXT,
                visitor_token TEXT NOT NULL UNIQUE,
                consent_given INTEGER NOT NULL DEFAULT 0,
                consent_at TEXT NOT NULL,
                created_at TEXT NOT NULL,
                last_visit_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_visitors_norm_name
                ON visitors (normalized_name);
            CREATE INDEX IF NOT EXISTS idx_visitors_contact_hash
                ON visitors (contact_hash);

            CREATE TABLE IF NOT EXISTS photos (
                id TEXT PRIMARY KEY,
                visitor_id TEXT NOT NULL,
                filename TEXT NOT NULL UNIQUE,
                original_filename TEXT NOT NULL,
                mime_type TEXT NOT NULL,
                size_bytes INTEGER NOT NULL,
                width INTEGER NOT NULL,
                height INTEGER NOT NULL,
                uploaded_at TEXT NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                FOREIGN KEY (visitor_id) REFERENCES visitors(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_photos_visitor_active
                ON photos (visitor_id, is_active);

            CREATE TABLE IF NOT EXISTS slideshow_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                photo_id TEXT NOT NULL,
                visitor_id TEXT NOT NULL,
                batch_id TEXT NOT NULL,
                is_returning_replay INTEGER NOT NULL DEFAULT 0,
                queued_at TEXT NOT NULL,
                played_at TEXT,
                FOREIGN KEY (photo_id) REFERENCES photos(id) ON DELETE CASCADE,
                FOREIGN KEY (visitor_id) REFERENCES visitors(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_queue_unplayed
                ON slideshow_queue (played_at, id);
            """
        )
        conn.commit()
    finally:
        conn.close()


@contextmanager
def get_connection(db_path: Path) -> Generator[sqlite3.Connection, None, None]:
    conn = sqlite3.connect(str(db_path), timeout=10.0, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA busy_timeout=5000;")
        yield conn
    finally:
        conn.close()


def find_returning_visitor(
    conn: sqlite3.Connection,
    name: str,
    contact_hash: Optional[str],
    visitor_token: Optional[str],
) -> Optional[sqlite3.Row]:
    """
    Identify a returning visitor in order of confidence:
    1. Browser visitor_token (if provided and matches normalized name)
    2. Explicit email/PIN contact_hash + normalized name
    3. Exact normalized name match (for visitors who didn't provide an email/PIN)
    """
    norm = normalize_name(name)
    if not norm:
        return None

    if visitor_token:
        row = conn.execute(
            "SELECT * FROM visitors WHERE visitor_token = ? AND normalized_name = ?",
            (visitor_token.strip(), norm),
        ).fetchone()
        if row:
            return row

    if contact_hash:
        row = conn.execute(
            "SELECT * FROM visitors WHERE contact_hash = ? AND normalized_name = ?",
            (contact_hash, norm),
        ).fetchone()
        if row:
            return row
        # If they provided a contact_hash that doesn't match any existing record with that name,
        # treat them as a distinct visitor (avoids merging two different people named "Alex").
        return None

    row = conn.execute(
        "SELECT * FROM visitors WHERE normalized_name = ? AND contact_hash IS NULL ORDER BY last_visit_at DESC LIMIT 1",
        (norm,),
    ).fetchone()
    return row


def get_visitor_active_photos(conn: sqlite3.Connection, visitor_id: str) -> List[sqlite3.Row]:
    return conn.execute(
        """
        SELECT * FROM photos
        WHERE visitor_id = ? AND is_active = 1
        ORDER BY uploaded_at ASC
        """,
        (visitor_id,),
    ).fetchall()


def record_upload_batch(
    conn: sqlite3.Connection,
    display_name: str,
    contact_hash: Optional[str],
    visitor_token: Optional[str],
    saved_photos: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Atomically create or update the visitor, store new photo metadata,
    and enqueue both new photos and (if returning) previous photos.
    """
    now = utc_now_iso()
    norm = normalize_name(display_name)
    batch_id = str(uuid.uuid4())

    conn.execute("BEGIN IMMEDIATE;")
    try:
        existing = find_returning_visitor(conn, display_name, contact_hash, visitor_token)
        previous_photos: List[sqlite3.Row] = []

        if existing:
            visitor_id = existing["id"]
            token = existing["visitor_token"]
            is_returning = True
            previous_photos = get_visitor_active_photos(conn, visitor_id)
            conn.execute(
                """
                UPDATE visitors
                SET display_name = ?, consent_given = 1, consent_at = ?, last_visit_at = ?
                WHERE id = ?
                """,
                (display_name.strip(), now, now, visitor_id),
            )
        else:
            visitor_id = str(uuid.uuid4())
            token = str(uuid.uuid4())
            is_returning = False
            conn.execute(
                """
                INSERT INTO visitors (
                    id, display_name, normalized_name, contact_hash,
                    visitor_token, consent_given, consent_at, created_at, last_visit_at
                ) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?)
                """,
                (visitor_id, display_name.strip(), norm, contact_hash, token, now, now, now),
            )

        inserted_photos: List[Dict[str, Any]] = []
        for photo in saved_photos:
            photo_id = str(uuid.uuid4())
            conn.execute(
                """
                INSERT INTO photos (
                    id, visitor_id, filename, original_filename, mime_type,
                    size_bytes, width, height, uploaded_at, is_active
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    photo_id,
                    visitor_id,
                    photo["filename"],
                    photo["original_filename"],
                    photo["mime_type"],
                    photo["size_bytes"],
                    photo["width"],
                    photo["height"],
                    now,
                ),
            )
            # Enqueue newly uploaded photo
            conn.execute(
                """
                INSERT INTO slideshow_queue (
                    photo_id, visitor_id, batch_id, is_returning_replay, queued_at
                ) VALUES (?, ?, ?, 0, ?)
                """,
                (photo_id, visitor_id, batch_id, now),
            )
            inserted_photos.append({"id": photo_id, **photo, "uploaded_at": now})

        # If returning visitor, also enqueue their previous photos so the slideshow plays them too
        for prev in previous_photos:
            conn.execute(
                """
                INSERT INTO slideshow_queue (
                    photo_id, visitor_id, batch_id, is_returning_replay, queued_at
                ) VALUES (?, ?, ?, 1, ?)
                """,
                (prev["id"], visitor_id, batch_id, now),
            )

        conn.execute("COMMIT;")
        return {
            "visitor_id": visitor_id,
            "visitor_token": token,
            "display_name": display_name.strip(),
            "is_returning": is_returning,
            "uploaded_count": len(inserted_photos),
            "previous_photos_queued": len(previous_photos),
            "total_queued": len(inserted_photos) + len(previous_photos),
            "batch_id": batch_id,
            "photos": inserted_photos,
        }
    except Exception:
        conn.execute("ROLLBACK;")
        raise


def pop_next_slide(conn: sqlite3.Connection, ambient_cursor: int = 0) -> Dict[str, Any]:
    """
    Return the next slide for the TV display.
    Priority 1: Next unplayed item in slideshow_queue (FIFO across concurrent uploads).
    Priority 2: Ambient rotation over all active photos.
    """
    now = utc_now_iso()
    conn.execute("BEGIN IMMEDIATE;")
    try:
        queued = conn.execute(
            """
            SELECT q.id AS queue_id, q.is_returning_replay, q.queued_at,
                   p.id AS photo_id, p.filename, p.width, p.height, p.uploaded_at,
                   v.display_name, v.id AS visitor_id
            FROM slideshow_queue q
            JOIN photos p ON p.id = q.photo_id
            JOIN visitors v ON v.id = q.visitor_id
            WHERE q.played_at IS NULL AND p.is_active = 1
            ORDER BY q.id ASC
            LIMIT 1
            """
        ).fetchone()

        if queued:
            conn.execute(
                "UPDATE slideshow_queue SET played_at = ? WHERE id = ?",
                (now, queued["queue_id"]),
            )
            conn.execute("COMMIT;")
            return {
                "mode": "queue",
                "photo_id": queued["photo_id"],
                "image_url": f"/uploads/{queued['filename']}",
                "visitor_name": queued["display_name"],
                "is_returning_replay": bool(queued["is_returning_replay"]),
                "uploaded_at": queued["uploaded_at"],
                "next_cursor": ambient_cursor,
            }

        conn.execute("COMMIT;")
    except Exception:
        conn.execute("ROLLBACK;")
        raise

    # Ambient fallback (read-only)
    active_photos = conn.execute(
        """
        SELECT p.id AS photo_id, p.filename, p.width, p.height, p.uploaded_at,
               v.display_name
        FROM photos p
        JOIN visitors v ON v.id = p.visitor_id
        WHERE p.is_active = 1
        ORDER BY p.uploaded_at DESC
        """
    ).fetchall()

    if not active_photos:
        return {"mode": "empty", "slide": None, "next_cursor": 0}

    idx = ambient_cursor % len(active_photos)
    chosen = active_photos[idx]
    return {
        "mode": "ambient",
        "photo_id": chosen["photo_id"],
        "image_url": f"/uploads/{chosen['filename']}",
        "visitor_name": chosen["display_name"],
        "is_returning_replay": False,
        "uploaded_at": chosen["uploaded_at"],
        "next_cursor": (idx + 1) % len(active_photos),
    }
