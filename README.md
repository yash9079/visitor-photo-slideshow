Visitor Photo Slideshow

A small web app where visitors enter their name, upload photos from their phone, and see them play on a TV or monitor right away. If someone visits again later, their older photos get queued up alongside the new ones.

Tech stack

Python 3.12 + FastAPI + Uvicorn

SQLite (with WAL mode enabled)

Pillow for checking image files and stripping EXIF data

Plain HTML, CSS, and JS (Jinja2 templates, no frontend build tools)

How to run it

Make sure you have Python 3.10+ installed.

Clone the repo and go into the folder:

git clone <your-repo-url>
cd visitor-photo-slideshow


Create a virtual environment and install packages:

python -m venv .venv
# macOS/Linux:
source .venv/bin/activate
# Windows PowerShell:
.venv\Scripts\Activate.ps1

pip install -r requirements.txt


Copy the example env file:

cp .env.example .env


(On Windows PowerShell: copy .env.example .env)

Start the app:

uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload


Open in your browser:

Upload page (for visitors): http://localhost:8000/

Slideshow page (for the TV / big screen): http://localhost:8000/display

Running tests

python -m unittest discover -s tests -v


Live link

Not hosted anywhere right now—meant to run locally on a laptop or mini PC plugged into a TV.