Assumptions

The assignment leaves a few things open-ended, so here's what I decided to assume and why.

Returning visitors (what if two people have the same name?)

The prompt says to ask for a name and replay previous photos if the person visits again. Problem is, two completely different people can both type "Alex".

So I added an optional "Email or 4-digit PIN" box below the name, plus I save a random visitor_token in the browser's localStorage.

If someone comes back on the same phone, localStorage + their name matches them automatically.

If they use a different device, typing the same name + PIN/email matches them (the PIN/email is hashed with a salt in SQLite so I'm not storing plaintext emails).

If they skip the PIN/email completely, it falls back to matching just the name (only against other records that also skipped the PIN/email).

Full user accounts with passwords felt way too heavy for a quick check-in screen, so this seemed like a good middle ground.

Privacy and consent

Since these photos go up on a public TV screen, I didn't want people uploading without thinking about it:

There's a required checkbox on the form confirming they have permission to show the photos publicly. The backend blocks any upload where consent isn't true.

Phone photos usually have GPS location and camera info baked into EXIF metadata. Leaving that in a publicly served image is a privacy risk, so Pillow strips all EXIF data before saving.

After uploading, the visitor gets a "Remove my photos from display" button on the page (using their visitor_token). Staff can also remove any visitor's photos using ADMIN_TOKEN.

Slide timing and order

Default is 6 seconds per slide (SLIDE_DURATION_SECONDS=6 in .env). Short enough to keep moving, long enough to actually see the photo and name.

When someone finishes uploading, their new photos (and any old ones if they're a returning visitor) go into a queue table. They start playing as soon as the current slide finishes its 6 seconds—cutting off someone else's photo mid-display felt jarring.

When the queue is empty, the TV just loops through all uploaded photos so the screen isn't sitting blank.

File validation and limits

Only JPG, PNG, WebP, and GIF are allowed.

Max 10 MB per file and max 5 files per upload (both editable in .env).

Instead of trusting the file extension or browser MIME type, Pillow opens and verifies the actual image bytes. Saved files get random UUID names so weird filenames can't overwrite anything or do path traversal.

Multiple people uploading at once

If a few people scan the page and hit upload at the exact same second:

UUID filenames prevent files from overwriting each other on disk.

SQLite runs in WAL mode with a 5-second busy timeout and BEGIN IMMEDIATE transactions, so concurrent writes wait their turn instead of crashing with database is locked.

Each upload batch gets appended to slideshow_queue in order, so nobody's photos get skipped.

Moderation

I assumed this is for an office, classroom, or private event where people are mostly trusted, so there's no automated AI content filter. If someone uploads something inappropriate, staff can take it down with the admin token.