import os
from pathlib import Path
from dataclasses import dataclass


def _load_dotenv(env_path: Path) -> None:
    """Minimal .env loader so the app works without python-dotenv."""
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


BASE_DIR = Path(__file__).resolve().parent.parent
_load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True)
class Settings:
    app_host: str = os.getenv("APP_HOST", "0.0.0.0")
    app_port: int = int(os.getenv("APP_PORT", "8000"))
    database_path: Path = Path(os.getenv("DATABASE_PATH", str(BASE_DIR / "slideshow.db")))
    upload_dir: Path = Path(os.getenv("UPLOAD_DIR", str(BASE_DIR / "uploads")))
    max_file_size_mb: int = int(os.getenv("MAX_FILE_SIZE_MB", "10"))
    max_files_per_upload: int = int(os.getenv("MAX_FILES_PER_UPLOAD", "5"))
    slide_duration_seconds: int = int(os.getenv("SLIDE_DURATION_SECONDS", "6"))
    secret_salt: str = os.getenv("SECRET_SALT", "dev-only-change-me")
    admin_token: str = os.getenv("ADMIN_TOKEN", "dev-admin-token")

    @property
    def max_file_size_bytes(self) -> int:
        return self.max_file_size_mb * 1024 * 1024


settings = Settings()
