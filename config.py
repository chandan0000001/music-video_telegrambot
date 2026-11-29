"""
Application Configuration
Centralized configuration for the Telegram Music & Video Downloader Bot.
Loads credentials and overrides from .env if present.
"""
import os
import time
import shutil
import base64
from pathlib import Path
from typing import Optional

def _safe_int(env_val: Optional[str], default: int) -> int:
    """Safely parse integer from environment variable, falling back gracefully on format error."""
    try:
        return int(env_val.strip()) if env_val else default
    except (ValueError, AttributeError):
        return default

# Base Paths
BASE_DIR: Path = Path(__file__).resolve().parent

# Auto-load local environment file (.env) if present (ignored in git)
_env_file = BASE_DIR / ".env"
if _env_file.exists():
    for line in _env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, val = line.split("=", 1)
            os.environ.setdefault(key.strip(), val.strip().strip("'\""))

_COOKIE_CACHE: dict[str, object] = {"ts": 0.0, "path": None}
_COOKIE_CACHE_TTL_SECONDS = 15.0


def invalidate_cookie_cache() -> None:
    """Reset cached cookie file path after runtime cookie updates."""
    _COOKIE_CACHE["ts"] = 0.0
    _COOKIE_CACHE["path"] = None


# Auto-generate or locate cookies.txt across common server paths
def get_cookie_file() -> Optional[Path]:
    """Search for cookies.txt across common deployment paths, with short TTL caching."""
    now = time.monotonic()
    cached = _COOKIE_CACHE.get("path")
    if (now - float(_COOKIE_CACHE.get("ts", 0.0))) < _COOKIE_CACHE_TTL_SECONDS:
        if cached is None or (isinstance(cached, Path) and cached.exists()):
            return cached  # type: ignore[return-value]

    candidates = [
        BASE_DIR / "cookies.txt",
        Path.home() / "music_bot" / "cookies.txt",
        Path.home() / "cookies.txt",
        BASE_DIR.parent / "cookies.txt",
        Path("/home/ubuntu/music_bot/cookies.txt"),
        Path("/home/ubuntu/cookies.txt"),
        Path.home() / "Downloads" / "www.youtube.com_cookies.txt",
        Path("/home/ubuntu/Downloads/www.youtube.com_cookies.txt"),
    ]
    resolved: Optional[Path] = None
    # Check candidates
    for c in candidates:
        try:
            if c.exists() and c.is_file() and c.stat().st_size > 50:
                target = BASE_DIR / "cookies.txt"
                if c != target and (not target.exists() or c.stat().st_mtime > target.stat().st_mtime):
                    try:
                        shutil.copy2(c, target)
                        os.chmod(target, 0o600)
                        resolved = target
                        break
                    except Exception:
                        pass
                resolved = c
                break
        except Exception:
            pass

    if resolved is None:
        # Also search Downloads for any www.youtube.com_cookies*.txt
        for d_dir in (Path.home() / "Downloads", Path("/home/ubuntu/Downloads")):
            try:
                if d_dir.exists():
                    matches = sorted(d_dir.glob("www.youtube.com_cookies*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
                    if matches and matches[0].stat().st_size > 50:
                        target = BASE_DIR / "cookies.txt"
                        try:
                            shutil.copy2(matches[0], target)
                            os.chmod(target, 0o600)
                            resolved = target
                        except Exception:
                            resolved = matches[0]
                        break
            except Exception:
                pass

    _COOKIE_CACHE["ts"] = now
    _COOKIE_CACHE["path"] = resolved
    return resolved


def _write_cookie_file_secure(path: Path, content: bytes) -> None:
    """Write cookie file with secure mode 0600 (owner read/write only)."""
    path.write_bytes(content)
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass


COOKIE_FILE: Path = BASE_DIR / "cookies.txt"
_cookies_b64 = os.getenv("YOUTUBE_COOKIES_BASE64")
_cookies_raw = os.getenv("YOUTUBE_COOKIES")

if not COOKIE_FILE.exists():
    _detected = get_cookie_file()
    if _detected and _detected != COOKIE_FILE:
        try:
            import shutil
            shutil.copy2(_detected, COOKIE_FILE)
            os.chmod(COOKIE_FILE, 0o600)
        except Exception:
            pass
    elif _cookies_b64:
        try:
            _write_cookie_file_secure(COOKIE_FILE, base64.b64decode(_cookies_b64.strip()))
        except Exception:
            pass
    elif _cookies_raw:
        try:
            _write_cookie_file_secure(COOKIE_FILE, _cookies_raw.strip().encode("utf-8"))
        except Exception:
            pass
else:
    try:
        os.chmod(COOKIE_FILE, 0o600)
    except Exception:
        pass

# Instagram Cookies & Session ID (bypasses Instagram login walls and rate limits)
INSTAGRAM_SESSION_ID: Optional[str] = os.getenv("INSTAGRAM_SESSION_ID")
INSTAGRAM_COOKIES: Optional[str] = os.getenv("INSTAGRAM_COOKIES")


def get_instagram_cookie_file() -> Optional[Path]:
    """Search for dedicated instagram_cookies.txt or standard cookies.txt."""
    candidates = [
        BASE_DIR / "instagram_cookies.txt",
        BASE_DIR / "cookies.txt",
        Path.home() / "music_bot" / "instagram_cookies.txt",
        Path.home() / "music_bot" / "cookies.txt",
        Path.home() / "cookies.txt",
        Path("/home/ubuntu/music_bot/cookies.txt"),
    ]
    for c in candidates:
        try:
            if c.exists() and c.is_file() and c.stat().st_size > 20:
                return c
        except Exception:
            pass
    return None


INSTAGRAM_COOKIE_FILE: Optional[Path] = get_instagram_cookie_file()
if not INSTAGRAM_COOKIE_FILE and INSTAGRAM_SESSION_ID:
    _ig_file = BASE_DIR / "instagram_cookies.txt"
    try:
        _content = (
            "# Netscape HTTP Cookie File\n"
            f".instagram.com\tTRUE\t/\tTRUE\t2147483647\tsessionid\t{INSTAGRAM_SESSION_ID.strip()}\n"
        )
        _write_cookie_file_secure(_ig_file, _content.encode("utf-8"))
        INSTAGRAM_COOKIE_FILE = _ig_file
    except Exception:
        pass
elif INSTAGRAM_COOKIE_FILE and INSTAGRAM_COOKIE_FILE.exists():
    try:
        os.chmod(INSTAGRAM_COOKIE_FILE, 0o600)
    except Exception:
        pass

# Telegram Bot Credentials
BOT_TOKEN: str = os.getenv("BOT_TOKEN", "YOUR_BOT_TOKEN_HERE")
TELEGRAM_API_SERVER: Optional[str] = os.getenv("TELEGRAM_API_SERVER")

# Telegram MTProto Credentials (enables 2000 MB native uploads without 50MB HTTP limit)
_raw_api_id = os.getenv("TELEGRAM_API_ID")
TELEGRAM_API_ID: Optional[int] = int(_raw_api_id.strip()) if (_raw_api_id and _raw_api_id.strip().isdigit()) else None
TELEGRAM_API_HASH: Optional[str] = os.getenv("TELEGRAM_API_HASH").strip() if os.getenv("TELEGRAM_API_HASH") else None

# Administrator Telegram IDs (Numeric User IDs, comma-separated in env)
# CRIT-3: Never hardcode default administrator user IDs in source code
_admin_raw = os.getenv("ADMIN_IDS", "")
ADMIN_IDS: set[int] = {
    int(x.strip()) for x in _admin_raw.split(",") if x.strip().isdigit()
}

# Base Paths
DATABASE_PATH: Path = Path(os.getenv("DATABASE_PATH", str(BASE_DIR / "bot_database.sqlite3")))
TEMP_DIR: Path = Path(os.getenv("TEMP_DIR", str(BASE_DIR / "temp")))
LOGS_DIR: Path = Path(os.getenv("LOGS_DIR", str(BASE_DIR / "logs")))

# Ensure runtime directories exist
DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
TEMP_DIR.mkdir(parents=True, exist_ok=True)
LOGS_DIR.mkdir(parents=True, exist_ok=True)

# Media Processing & Limits
# Configured via MAX_UPLOAD_SIZE_MB / MAX_DOWNLOAD_SIZE_MB from environment (.env).
# Default download cap: 1980 MB (~1.98 GB) to reject near-2GB videos before wasting bandwidth/disk.
MAX_UPLOAD_SIZE_MB: int = max(1, _safe_int(os.getenv("MAX_UPLOAD_SIZE_MB"), 2000))
MAX_UPLOAD_SIZE_BYTES: int = MAX_UPLOAD_SIZE_MB * 1024 * 1024
MAX_DOWNLOAD_SIZE_MB: int = max(1, _safe_int(os.getenv("MAX_DOWNLOAD_SIZE_MB"), 1980))
MAX_DOWNLOAD_SIZE_BYTES: int = MAX_DOWNLOAD_SIZE_MB * 1024 * 1024

# Optional: Global Proxy for yt-dlp
YTDLP_PROXY: Optional[str] = os.getenv("YTDLP_PROXY")

# YouTube-Dedicated Proxy Pool (isolated strictly to YouTube operations)
# Populated from YOUTUBE_PROXIES in .env or proxies.txt
DEFAULT_YOUTUBE_PROXIES: list[str] = []
_raw_yt_proxies = os.getenv("YOUTUBE_PROXIES", "")
if _raw_yt_proxies.strip():
    YOUTUBE_PROXIES: list[str] = [p.strip() for p in _raw_yt_proxies.split(",") if p.strip()]
else:
    # Also attempt loading from proxies.txt if present
    _proxies_file = BASE_DIR / "proxies.txt"
    if _proxies_file.exists():
        try:
            with open(_proxies_file, "r", encoding="utf-8") as _pf:
                YOUTUBE_PROXIES: list[str] = [line.strip() for line in _pf if line.strip() and not line.strip().startswith("#")]
        except Exception:
            YOUTUBE_PROXIES: list[str] = []
    else:
        YOUTUBE_PROXIES: list[str] = DEFAULT_YOUTUBE_PROXIES

# Maximum allowed duration for media processing (in seconds, e.g., 14400 = 4 hours, 0 = unlimited)
MAX_DURATION_SECONDS: int = max(0, _safe_int(os.getenv("MAX_DURATION_SECONDS"), 14400))

# Concurrency & Worker Limits
MAX_CONCURRENT_DOWNLOADS: int = max(1, _safe_int(os.getenv("MAX_CONCURRENT_DOWNLOADS"), 3))
MAX_GLOBAL_DOWNLOADS: int = max(1, _safe_int(os.getenv("MAX_GLOBAL_DOWNLOADS"), 4))
MAX_GLOBAL_UPLOADS: int = max(1, _safe_int(os.getenv("MAX_GLOBAL_UPLOADS"), 4))

# Carousel Download Bounds & Stats Cache
MAX_CAROUSEL_ITEMS: int = max(1, _safe_int(os.getenv("MAX_CAROUSEL_ITEMS"), 20))
MAX_CAROUSEL_TOTAL_MB: int = max(10, _safe_int(os.getenv("MAX_CAROUSEL_TOTAL_MB"), 500))
MAX_CAROUSEL_TOTAL_BYTES: int = MAX_CAROUSEL_TOTAL_MB * 1024 * 1024
CAROUSEL_CONCURRENCY: int = max(1, _safe_int(os.getenv("CAROUSEL_CONCURRENCY"), 4))
STATS_CACHE_TTL_SECONDS: float = float(max(0, _safe_int(os.getenv("STATS_CACHE_TTL_SECONDS"), 30)))

# Rate Limiting (Per-user)
RATE_LIMIT_REQUESTS: int = _safe_int(os.getenv("RATE_LIMIT_REQUESTS"), 5)
RATE_LIMIT_WINDOW: int = _safe_int(os.getenv("RATE_LIMIT_WINDOW"), 10)

# Audio Encoding Settings (Configurable via .env, comma-separated)
SUPPORTED_AUDIO_FORMATS: list[str] = [
    f.strip().upper() for f in os.getenv("SUPPORTED_AUDIO_FORMATS", "MP3,M4A,WAV").split(",") if f.strip()
]
SUPPORTED_AUDIO_QUALITIES: list[str] = [
    q.strip() for q in os.getenv("SUPPORTED_AUDIO_QUALITIES", "128,192,320").split(",") if q.strip()
]

# Video Encoding Settings (Configurable via .env, comma-separated)
SUPPORTED_VIDEO_FORMATS: list[str] = [
    f.strip().upper() for f in os.getenv("SUPPORTED_VIDEO_FORMATS", "MP4").split(",") if f.strip()
]
SUPPORTED_VIDEO_RESOLUTIONS: list[str] = [
    r.strip() for r in os.getenv("SUPPORTED_VIDEO_RESOLUTIONS", "144p,240p,360p,480p,720p,1080p,1440p,2160p").split(",") if r.strip()
]

# Subprocess Timeout (in seconds, e.g. 1800 = 30 minutes for long videos)
FFMPEG_TIMEOUT: int = _safe_int(os.getenv("FFMPEG_TIMEOUT"), 1800)
YTDLP_TIMEOUT: int = _safe_int(os.getenv("YTDLP_TIMEOUT"), 1800)

# Downloader Acceleration (Disabled by default: YouTube throttles aria2c to 300KB/s; native yt-dlp reaches 10+ MB/s)
USE_ARIA2: bool = os.getenv("USE_ARIA2", "false").lower() in ("true", "1", "yes")

# Payment & Subscription Configuration (INR)
PAYMENT_UPI_ID: str = os.getenv("PAYMENT_UPI_ID", "")
PAYMENT_MERCHANT_NAME: str = os.getenv("PAYMENT_MERCHANT_NAME", "Music & Video Bot")
GMAIL_USER: str = os.getenv("GMAIL_USER", "")
GMAIL_APP_PASSWORD: str = os.getenv("GMAIL_APP_PASSWORD", "").replace(" ", "")
ENABLE_GMAIL_AUTO_VERIFY: bool = os.getenv("ENABLE_GMAIL_AUTO_VERIFY", "false").lower() in ("true", "1", "yes")
PAYMENT_EMAIL_SENDERS: tuple[str, ...] = tuple(
    s.strip().lower()
    for s in os.getenv("PAYMENT_EMAIL_SENDERS", "no-reply@famapp.in,noreply@famapp.in").split(",")
    if s.strip()
)
MIN_DONATE_AMOUNT: int = max(1, _safe_int(os.getenv("MIN_DONATE_AMOUNT"), 4))
MAX_ACTIVE_PENDING_ORDERS: int = max(1, _safe_int(os.getenv("MAX_ACTIVE_PENDING_ORDERS"), 3))

# Legacy env compatibility (single-video paywall replaced by light monthly/annual passes)
PRICE_SINGLE_720P: int = _safe_int(os.getenv("PRICE_SINGLE_720P"), 9)
PRICE_SINGLE_1080P: int = _safe_int(os.getenv("PRICE_SINGLE_1080P"), 9)

# Subscription Plans (Normal Free, Light 1080p, Pro 4K, MAX VIP Annual)
# Internal keys ('go', 'pro', 'max') preserve existing SQLite CHECK constraints safely.
SUBSCRIPTION_PLANS = {
    "normal": {
        "name": "Normal",
        "badge": "🟢 Normal (Free)",
        "price": 0,
        "days": 0,
        "daily_limit": _safe_int(os.getenv("LIMIT_TIER_NORMAL_DAILY"), 0),
        "description": os.getenv("DESC_TIER_NORMAL", "Free 144p-720p videos, IG/X & unlimited music")
    },
    "go": {
        "name": "Light 1080p",
        "badge": "⚡ Light 1080p",
        "price": _safe_int(os.getenv("PRICE_TIER_GO"), 9),
        "days": _safe_int(os.getenv("DAYS_TIER_GO"), 30),
        "daily_limit": _safe_int(os.getenv("LIMIT_TIER_GO_DAILY"), 30),
        "description": os.getenv("DESC_TIER_GO", "30 Videos/day (1080p Full HD) • 30 Days")
    },
    "pro": {
        "name": "Pro 4K",
        "badge": "🚀 Pro 4K Pass",
        "price": _safe_int(os.getenv("PRICE_TIER_PRO"), 19),
        "days": _safe_int(os.getenv("DAYS_TIER_PRO"), 30),
        "daily_limit": _safe_int(os.getenv("LIMIT_TIER_PRO_DAILY"), 60),
        "description": os.getenv("DESC_TIER_PRO", "60 Videos/day (2K & 4K UHD) + VIP Queue • 30 Days")
    },
    "ultra": {
        "name": "Ultra",
        "badge": "🚀 Pro 4K Pass",
        "price": _safe_int(os.getenv("PRICE_TIER_ULTRA"), 19),
        "days": _safe_int(os.getenv("DAYS_TIER_ULTRA"), 30),
        "daily_limit": _safe_int(os.getenv("LIMIT_TIER_ULTRA_DAILY"), 60),
        "description": os.getenv("DESC_TIER_ULTRA", "60 Videos/day (2K & 4K UHD) • 30 Days")
    },
    "max": {
        "name": "MAX VIP",
        "badge": "👑 MAX VIP (1 Year)",
        "price": _safe_int(os.getenv("PRICE_TIER_MAX"), 149),
        "days": _safe_int(os.getenv("DAYS_TIER_MAX"), 365),
        "daily_limit": _safe_int(os.getenv("LIMIT_TIER_MAX_DAILY"), 150),
        "description": os.getenv("DESC_TIER_MAX", "150 Videos/day (All 4K/2GB) + VIP Fast-Track • 1 Year")
    }
}

FOURK_CAPABLE_PLANS = frozenset({"pro", "ultra", "max", "monthly"})


def is_4k_capable_plan(plan_tier: Optional[str]) -> bool:
    """Return True when the subscription tier unlocks above-1080p (1440p / 2160p) downloads."""
    return bool(plan_tier and str(plan_tier).strip().lower() in FOURK_CAPABLE_PLANS)

ORDER_EXPIRY_MINUTES: int = _safe_int(os.getenv("ORDER_EXPIRY_MINUTES"), 10)


