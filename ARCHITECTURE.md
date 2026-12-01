Architecture

Why this stack

FastAPI + Uvicorn: Quick to write, handles multipart/form-data file uploads cleanly, and comes with TestClient for running tests without starting a separate server.

SQLite (WAL mode): Didn't want to require Postgres or Redis just to run a local slideshow app. Turning on WAL mode + busy_timeout lets multiple visitors upload at the same time without lock errors.

Pillow: Needed something that actually inspects image bytes (so a renamed .txt file gets rejected) and strips EXIF/GPS tags before saving.

Jinja2 + plain HTML/JS: No npm install or build step—everything runs out of one Python process.

Database tables

visitors

id (UUID primary key)

display_name (what shows on the TV)

normalized_name (lowercased, extra spaces stripped for matching)

contact_hash (optional salted SHA-256 of email or PIN)

visitor_token (random token saved in localStorage for return visits and deletion)

consent_given, consent_at, created_at, last_visit_at

photos

id (UUID primary key)

visitor_id (foreign key to visitors)

filename (random UUID filename saved in uploads/)

original_filename, mime_type, size_bytes, width, height

uploaded_at, is_active (1 = shown, 0 = deleted)

slideshow_queue

id (auto-increment integer, gives FIFO order across concurrent uploads)

photo_id, visitor_id, batch_id

is_returning_replay (1 if queued from a previous visit, 0 if brand new)

queued_at, played_at (stays NULL until /display pops it)

How requests flow

sequenceDiagram
    actor V1 as Visitor 1
    actor V2 as Visitor 2
    participant API as FastAPI
    participant PIL as Pillow
    participant DB as SQLite (WAL)
    participant TV as TV Screen (/display)

    par Uploading at the same time
        V1->>API: POST /api/upload (name, consent, photos)
        V2->>API: POST /api/upload (name, consent, photos)
    end

    API->>PIL: Check <=10MB, verify image bytes, strip EXIF
    PIL-->>API: Save clean UUID files to uploads/

    API->>DB: BEGIN IMMEDIATE (save visitor + photos + queue)
    DB-->>API: Committed in FIFO order
    API-->>V1: 201 Created
    API-->>V2: 201 Created

    loop Every 6 seconds
        TV->>API: GET /api/slideshow/next
        API->>DB: Pop next unplayed row (or ambient loop if empty)
        DB-->>API: Image URL + visitor name + replay flag
        API-->>TV: Show slide
    end
