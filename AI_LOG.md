AI Log

Here are the main prompts I used while building this, including a few places where the AI's code had bugs that I had to catch and fix.

1. Picking the stack and folder layout


i need to build a visitor photo slideshow app. visitors put their name and upload photos, and a tv screen plays them for a few seconds each. if they visit again it should also play their old photos. can we do this with fastapi, sqlite, and plain html/js so i dont have to set up react or node? give me a simple folder structure and db tables.

 It gave me a clean FastAPI setup (app/main.py, app/db.py, templates/) with visitors and photos tables. I added a third slideshow_queue table so the TV knows what to play next without losing track if the server restarts.

2. Returning visitors without logins

if i only ask for name, what happens when two different people named aryan upload? i dont want full signup/login though, that's too annoying for a kiosk.

What happened: It suggested adding an optional 4-digit PIN or email field (stored as a salted hash) plus a visitor_token saved in localStorage. I tweaked the lookup logic so if two people share a name but use different PINs, they stay separate instead of merging.

3. Catching the fake file upload bug (AI mistake #1)
write the upload endpoint with validation for jpg/png/webp/gif and a 10mb limit per file.

 AI messed up: The code it gave me only checked upload.content_type (the header the browser sends) and did await upload.read() to load the whole file into memory before checking len(data).

I renamed a plain .txt file to test.jpg and uploaded it. The browser labeled it image/jpeg, so the server accepted it and saved garbage bytes—then /display showed a broken image icon.

Changed it to read the upload in 64KB chunks (aborting with 413 the moment it passes 10 MB) and used Pillow's Image.open() + verify() to check the actual image bytes.

4. Phone photos leaking GPS coordinates (AI mistake #2)
since these photos go on a public tv, i added a consent checkbox. anything else i should worry about for privacy?

AI messed up: It added the consent check and a delete button, but the upload code was still saving the raw uploaded bytes straight to disk.

How I caught it: I checked a phone photo I uploaded using Pillow's getexif() and saw the camera model and GPS tags were still inside the file served at /uploads/.... Anyone on the same Wi-Fi could download the photo and see where it was taken.

How I fixed it: Ran ImageOps.exif_transpose() (so portrait photos don't end up sideways) and copied just the pixel data into a fresh Image before saving, which wipes all EXIF metadata.

5. Concurrent uploads crashing SQLite (AI mistake #3)

build the /display page and the endpoint that gives the next slide. make sure it doesnt break if multiple people upload at the same time.

AI messed up: First version kept the slideshow queue in a global Python deque() in memory and used plain sqlite3.connect() with default settings.

when I tested firing 5 uploads at once from parallel threads, one failed with sqlite3.OperationalError: database is locked. Also, restarting uvicorn wiped the in-memory queue.

Moved the queue into the slideshow_queue table in SQLite, turned on PRAGMA journal_mode=WAL + busy_timeout=5000, and wrapped the upload batch insert in BEGIN IMMEDIATE. Tested 5 simultaneous uploads again and all 5 returned 201.

6. TV display UI
make /display look like a clean dark-mode tv screen. show the person's name at the bottom and a tag if it's a photo from an earlier visit.

What happened: Built display.html with a top progress bar, fade transition, and a timer that waits for the current slide to finish before polling /api/slideshow/next.

7. Fixing Starlette 1.x template crash on Windows (AI mistake #4)



opened /display in another tab and it says internal server error.

Where the AI messed up: The generated code used templates.TemplateResponse("display.html", {"request": request, ...}), which worked on older FastAPI/Starlette versions but threw TypeError: unhashable type: 'dict' on Starlette 1.x installed by pip.

 Checked the uvicorn traceback in PowerShell right after opening localhost:8000 in the browser.

 Switched both HTML routes to HTMLResponse(templates.get_template(...).render(...)), which works regardless of which Starlette version pip installs.

8. Writing the test suite



write unittest tests for everything we built—consent check, fake jpg, size limit, exif stripping, returning visitor, concurrent uploads, and deleting photos.

 Wrote tests/test_app.py using temp folders for the DB and uploads so tests don't touch real data. All 8 tests pass.