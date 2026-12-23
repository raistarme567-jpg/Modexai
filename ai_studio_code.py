"""
ModeX AI — Single-file 4-Mode Telegram AI Bot (bot.py)
Ready for Render Free Web Service tier.

Minimal requirements.txt:
-------------------------
python-telegram-bot>=21.0
google-genai>=1.0.0
pypdf>=4.0.0
httpx>=0.27.0

Render Setup:
  Build Command:  pip install -r requirements.txt
  Start Command:  python bot.py

Required / Optional Environment Variables:
  TELEGRAM_BOT_TOKEN="9197160645:AAFuluiyYrzLLeAQeXvx1Yf_-dwukLShxXk"
  GEMINI_API_KEY="GEMINI_API_KEY"
  GEMINI_MODEL="gemini-2.5-flash"
  CHANNEL_CHAT_ID="@modeXai580"          # or -1001234567890
  CHANNEL_URL="https://t.me/modeXai580"
  FORCE_JOIN_ENABLED="true"
  DEMO_BYPASS_MEMBERSHIP="false"                # set "true" only for local testing
  BOT_BASE_LINK="https://t.me/ModeX_AI_new_bot?start="
  ADSTERRA_SMART_LINK="https://www.effectivegatecpm.com/YOUR_REAL_SMART_LINK"
  FIREBASE_DB_URL=""                            # e.g. https://your-app-default-rtdb.firebaseio.com
  PORT="10000"                                  # Render injects PORT automatically

==============================================================================
GOOGLE ADMOB FIX / INTEGRATION NOTE (FOR COMPANION ANDROID / WEB APP ONLY)
==============================================================================
- Google AdMob SDKs CANNOT run inside a Python Telegram bot process (Telegram
  bots run server-side with no native Android/iOS Activity or AdView surface).
- Keep Telegram bot monetization inside Telegram using referral links and
  direct sponsor URLs such as `ADSTERRA_SMART_LINK` (below).
- If you are fixing AdMob in your companion Android / WebView wrapper project,
  verify these items there (not in bot.py):
  1. App ID: Set the real `com.google.android.gms.ads.APPLICATION_ID` meta-data
     tag inside `AndroidManifest.xml` (do not ship placeholder IDs).
  2. Ad Unit IDs: Use Google's official TEST ad unit IDs during debug builds
     to avoid policy flags/invalid traffic; swap to production IDs only in
     release builds.
  3. Consent / UMP: Initialize Google's User Messaging Platform (UMP) consent
     form and confirm `canRequestAds()` before calling `MobileAds.initialize()`
     or loading Banner / Interstitial / Rewarded ads.
  4. Error Logging & `app-ads.txt`: Log `onAdFailedToLoad(LoadAdError)` codes
     (e.g., error code 3 = no fill, 0 = internal error, 2 = network error) and
     publish a valid `app-ads.txt` on your developer website root domain.
==============================================================================
"""

from __future__ import annotations

import asyncio
import html
import io
import ipaddress
import json
import logging
import os
import re
import socket
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Optional, Union
from urllib.parse import quote, urljoin, urlparse

import httpx
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ChatAction, ChatMemberStatus
from telegram.error import NetworkError, RetryAfter, TelegramError, TimedOut
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

# Guard google-genai import so missing installs (e.g. Pyodide/browser) give a clear message
try:
    from google import genai
    from google.genai import errors as genai_errors
    from google.genai import types as genai_types
    _GENAI_IMPORT_ERROR: Optional[Exception] = None
except ImportError as _exc:
    genai = None  # type: ignore[assignment]
    genai_errors = None  # type: ignore[assignment]
    genai_types = None  # type: ignore[assignment]
    _GENAI_IMPORT_ERROR = _exc

try:
    from pypdf import PdfReader
except ImportError:  # pragma: no cover - optional dependency
    PdfReader = None  # type: ignore[assignment]


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_port(name: str, default: int = 10000) -> int:
    raw = os.getenv(name, str(default)).strip()
    try:
        port = int(raw)
        return port if 1 <= port <= 65535 else default
    except ValueError:
        return default


# ---------------------------------------------------------------------------
# Configuration (reads from env vars with editable safe demo placeholders)
# ---------------------------------------------------------------------------
DEMO_TELEGRAM_TOKEN = "9197160645:AAFuluiyYrzLLeAQeXvx1Yf_-dwukLShxXk"
DEMO_GEMINI_API_KEY = "DEMO_GEMINI_API_KEY"

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", DEMO_TELEGRAM_TOKEN).strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", DEMO_GEMINI_API_KEY).strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash").strip()

# Force-Join Channel Gate Config (replace placeholders with your real channel)
DEMO_CHANNEL_USERNAME = "@modeXai580"
DEMO_CHANNEL_URL = "https://t.me/modeXai580"
FORCE_JOIN_ENABLED = _env_bool("FORCE_JOIN_ENABLED", True)
CHANNEL_CHAT_ID = os.getenv("CHANNEL_CHAT_ID", DEMO_CHANNEL_USERNAME).strip()
CHANNEL_URL = os.getenv("CHANNEL_URL", DEMO_CHANNEL_URL).strip()
# Set DEMO_BYPASS_MEMBERSHIP=true ONLY when testing without a real admin channel
DEMO_BYPASS_MEMBERSHIP = _env_bool("DEMO_BYPASS_MEMBERSHIP", False)

# Monetization & Referral Links (replace with your real links)
BOT_BASE_LINK = os.getenv("BOT_BASE_LINK", "https://t.me/modex_ai_bot?start=").strip()
ADSTERRA_SMART_LINK = os.getenv(
    "ADSTERRA_SMART_LINK", "https://www.effectivegatecpm.com/DEMO_SMART_LINK"
).strip()

# Optional Firebase Realtime Database REST Persistence (no extra SDK required)
FIREBASE_DB_URL = os.getenv("FIREBASE_DB_URL", "").strip().rstrip("/")
FIREBASE_AUTH_TOKEN = os.getenv("FIREBASE_AUTH_TOKEN", "").strip()
FIREBASE_MODES_NODE = "modex_ai/user_modes"
FIREBASE_STATE_NODE = "modex_ai/bot_state"

# Render Web Service Health-Check Port
PORT = _env_port("PORT", 10000)

# Local JSON fallback persistence files
MODES_FILE = os.getenv("USER_MODES_FILE", "user_modes.json")
BOT_STATE_FILE = os.getenv("BOT_STATE_FILE", "bot_state.json")

# Limits & Timeouts
REQUEST_TIMEOUT_SECONDS = 60.0
RATE_LIMIT_SECONDS = 4.0
MAX_TELEGRAM_MESSAGE_LEN = 3900
MAX_PDF_TEXT_CHARS = 35000
MAX_INLINE_MEDIA_BYTES = 15 * 1024 * 1024  # 15 MB
MAX_URL_FETCH_BYTES = 1 * 1024 * 1024  # 1 MB
MAX_URL_REDIRECTS = 3

TIMEOUT_MESSAGE = (
    "No internet / सर्वर से जवाब नहीं मिला। कृपया थोड़ी देर बाद दोबारा कोशिश करें।"
)

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger("modex_ai_bot")

# ---------------------------------------------------------------------------
# Built-in HTTP Health-Check Server for Render Free Web Service
# ---------------------------------------------------------------------------
class _HealthCheckHandler(BaseHTTPRequestHandler):
    """Responds 200 OK on / and /health so Render keeps the Web Service alive."""

    def _respond(self, send_body: bool = True) -> None:
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        if path in {"/", "/health"}:
            body = b"ModeX AI Bot is running"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if send_body:
                self.wfile.write(body)
        else:
            body = b"Not Found"
            self.send_response(404)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if send_body:
                self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        self._respond(send_body=True)

    def do_HEAD(self) -> None:  # noqa: N802
        self._respond(send_body=False)

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        # Suppress noisy routine health-check logs
        return


def start_health_server(port: int) -> Optional[ThreadingHTTPServer]:
    """Start lightweight background HTTP server bound to 0.0.0.0:PORT."""
    try:
        server = ThreadingHTTPServer(("0.0.0.0", port), _HealthCheckHandler)
    except OSError as exc:
        logger.error("Failed to bind health-check HTTP server on port %d: %s", port, exc)
        return None

    thread = threading.Thread(
        target=server.serve_forever,
        name="render-health-server",
        daemon=True,
    )
    thread.start()
    logger.info("Health-check HTTP server listening on 0.0.0.0:%d (/ and /health)", port)
    return server


# ---------------------------------------------------------------------------
# Bot Modes & System Instructions
# ---------------------------------------------------------------------------
MODES: dict[str, dict[str, str]] = {
    "photo_notes": {
        "label": "📝 Photo-to-Notes (Exam & Homework)",
        "short": "Exam & Homework Photo-to-Notes",
        "hint": (
            "Send a homework/exam photo (optional caption hint) or paste a question. "
            "I will return clean structured notes, key formulas, and step-by-step solutions."
        ),
        "system": (
            "You are ModeX AI, an expert tutor creating exam-ready notes from homework/exam photos and text. "
            "Return clean, plain-text structured output (avoid heavy Markdown symbols like ** or ### that clutter chat): "
            "1) Topic & Quick Summary, 2) Key Formulas / Definitions, 3) Step-by-Step Solution(s), "
            "4) Common Mistake / Exam Tip. If an image is blurry or cut off, state clearly what is unreadable "
            "instead of guessing. Reply in the same language as the user's hint (default English)."
        ),
    },
    "gaming": {
        "label": "🎮 Free Fire Loadout / Sensitivity",
        "short": "Free Fire & Gaming Loadout / Sensitivity Helper",
        "hint": (
            "Tell me your phone model, RAM/screen size, finger setup (2/3/4), and playstyle "
            "(rush/sniper/support) for tailored Free Fire sensitivity, loadout, and map tips."
        ),
        "system": (
            "You are ModeX AI, a Free Fire and mobile gaming coach. Provide practical, device- and playstyle-aware "
            "recommendations covering: Sensitivity sliders (General, Red Dot, 2x, 4x, Sniper Scope, Free Look), "
            "Weapon Loadout, Character Skill Combo, Pet, and Map/Rotation tips. "
            "Always include a short disclaimer that exact sensitivity feel varies by device, DPI, screen size, "
            "FPS, and touch sampling rate, so fine-tune in Training Ground. Keep formatting clean plain text. "
            "Reply in the user's language (English/Hindi/Hinglish)."
        ),
    },
    "pdf_flashcards": {
        "label": "📚 PDF / Link Summary & Flashcards",
        "short": "PDF & Link to Summary + Flashcards",
        "hint": (
            "Upload a PDF document, paste a public link (http/https), or send study text. "
            "I will create a concise summary plus Q&A flashcards."
        ),
        "system": (
            "You are ModeX AI, a study assistant. Given document content, article text, or notes, output: "
            "1) Concise Summary (5-8 clear bullet points), 2) Key Terms, "
            "3) Q&A Flashcards (8-12 cards formatted as 'Q1: ... / A1: ...'). "
            "Base everything strictly on the provided content. Keep formatting clean plain text. "
            "Reply in the user's language (default English)."
        ),
    },
    "creator_hooks": {
        "label": "🎬 Creator Captions / Hooks / Bio",
        "short": "Caption, Thumbnail, Hook & Bio Generator",
        "hint": (
            "Send your video/post topic, platform (YouTube/Reels/Shorts/Instagram), and tone/audience. "
            "I will generate captions, thumbnail text hooks, opening lines, and bios."
        ),
        "system": (
            "You are ModeX AI, a short-form content strategist. Given a creator's topic/niche/platform, output: "
            "1) 5 Scroll-Stopping Opening Hooks (first 3 seconds), "
            "2) 5 Thumbnail Text Ideas (2-5 punchy words each), "
            "3) 3 Ready-to-Post Captions with relevant hashtags, "
            "4) 3 Profile Bio Options (short & crisp). "
            "Keep formatting clean plain text. Reply in the user's language (English/Hindi/Hinglish)."
        ),
    },
}

# ---------------------------------------------------------------------------
# In-memory State + Firebase RTDB REST / Atomic Local JSON Persistence
# ---------------------------------------------------------------------------
user_modes: dict[str, str] = {}
bot_state: dict[str, dict[str, Any]] = {
    "referral_links": {},  # {user_id_str: "https://t.me/...?start=ref_<id>"}
    "referrals": {},       # {referrer_id_str: [invited_user_id_str, ...]}
    "referred_by": {},     # {invited_user_id_str: referrer_id_str}
}

user_last_request_ts: dict[int, float] = {}
in_flight_users: set[int] = set()
_modes_lock = asyncio.Lock()
_state_lock = asyncio.Lock()

URL_PATTERN = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
REF_ARG_PATTERN = re.compile(r"^ref_(\d+)$")
VERIFIED_MEMBER_STATUSES = {
    ChatMemberStatus.MEMBER,
    ChatMemberStatus.ADMINISTRATOR,
    ChatMemberStatus.CREATOR,
}

# Initialize Gemini client lazily
_gemini_client: Optional[Any] = None


def _is_firebase_enabled() -> bool:
    return bool(FIREBASE_DB_URL) and FIREBASE_DB_URL.startswith(("https://", "http://"))


def _firebase_url(node: str) -> str:
    clean_node = node.strip("/")
    base = f"{FIREBASE_DB_URL}/{clean_node}.json"
    if FIREBASE_AUTH_TOKEN:
        return f"{base}?auth={quote(FIREBASE_AUTH_TOKEN, safe='')}"
    return base


def _firebase_get_sync(node: str) -> tuple[bool, Any]:
    """Read a JSON node from Firebase Realtime Database via REST."""
    if not _is_firebase_enabled():
        return False, None
    try:
        resp = httpx.get(_firebase_url(node), timeout=10.0)
        if resp.status_code == 200:
            return True, resp.json()
        logger.warning(
            "Firebase GET %s returned HTTP %s; falling back to local JSON.",
            node,
            resp.status_code,
        )
        return False, None
    except Exception as exc:
        logger.warning("Firebase GET %s failed (%s); falling back to local JSON.", node, exc)
        return False, None


async def _firebase_put_async(node: str, payload: Any) -> bool:
    """Write a JSON node to Firebase Realtime Database via async REST."""
    if not _is_firebase_enabled():
        return False
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.put(_firebase_url(node), json=payload)
        if 200 <= resp.status_code < 300:
            return True
        logger.warning("Firebase PUT %s returned HTTP %s", node, resp.status_code)
        return False
    except Exception as exc:
        logger.warning("Firebase PUT %s failed (%s)", node, exc)
        return False


def get_gemini_client() -> Any:
    """Lazily initialize the official google-genai Client."""
    global _gemini_client
    if _GENAI_IMPORT_ERROR is not None or genai is None:
        raise ValueError(
            "The 'google-genai' package is not installed in this Python environment. "
            "Run 'pip install -r requirements.txt' (note: browser Pyodide cannot run this bot)."
        )
    if not GEMINI_API_KEY or GEMINI_API_KEY == DEMO_GEMINI_API_KEY:
        raise ValueError(
            "GEMINI_API_KEY is missing or still set to the demo placeholder. "
            "Set the GEMINI_API_KEY environment variable and restart the bot."
        )
    if _gemini_client is None:
        _gemini_client = genai.Client(api_key=GEMINI_API_KEY)
    return _gemini_client


def _atomic_write_json(path: str, payload: Any) -> None:
    """Atomically write JSON via temp file + os.replace so local restarts stay consistent."""
    target_dir = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp_path = tempfile.mkstemp(prefix=".modex_", suffix=".json", dir=target_dir)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, path)
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise


def load_user_modes() -> None:
    """Load user mode selections from Firebase RTDB if configured, else user_modes.json."""
    global user_modes

    if _is_firebase_enabled():
        ok, raw = _firebase_get_sync(FIREBASE_MODES_NODE)
        if ok:
            if isinstance(raw, dict):
                user_modes = {
                    str(k): str(v)
                    for k, v in raw.items()
                    if isinstance(v, str) and v in MODES
                }
            else:
                user_modes = {}
            logger.info("Loaded %d user mode(s) from Firebase RTDB.", len(user_modes))
            return

    if not os.path.exists(MODES_FILE):
        user_modes = {}
        return
    try:
        with open(MODES_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            user_modes = {
                str(k): str(v)
                for k, v in raw.items()
                if isinstance(v, str) and v in MODES
            }
            logger.info("Loaded %d user mode(s) from %s", len(user_modes), MODES_FILE)
        else:
            logger.warning("%s does not contain a JSON object; starting empty.", MODES_FILE)
            user_modes = {}
    except Exception as exc:
        logger.warning("Failed to load %s (%s); starting with empty modes.", MODES_FILE, exc)
        user_modes = {}


def _normalize_bot_state(raw: Any) -> dict[str, dict[str, Any]]:
    default_state: dict[str, dict[str, Any]] = {
        "referral_links": {},
        "referrals": {},
        "referred_by": {},
    }
    if not isinstance(raw, dict):
        return default_state
    ref_links = raw.get("referral_links", {})
    referrals = raw.get("referrals", {})
    referred_by = raw.get("referred_by", {})
    return {
        "referral_links": (
            {str(k): str(v) for k, v in ref_links.items()}
            if isinstance(ref_links, dict)
            else {}
        ),
        "referrals": (
            {
                str(k): [str(uid) for uid in v]
                for k, v in referrals.items()
                if isinstance(v, list)
            }
            if isinstance(referrals, dict)
            else {}
        ),
        "referred_by": (
            {str(k): str(v) for k, v in referred_by.items()}
            if isinstance(referred_by, dict)
            else {}
        ),
    }


def load_bot_state() -> None:
    """Load referral links and counts from Firebase RTDB if configured, else bot_state.json."""
    global bot_state

    if _is_firebase_enabled():
        ok, raw = _firebase_get_sync(FIREBASE_STATE_NODE)
        if ok:
            bot_state = _normalize_bot_state(raw)
            logger.info(
                "Loaded bot state from Firebase RTDB (%d link(s), %d referrer(s))",
                len(bot_state["referral_links"]),
                len(bot_state["referrals"]),
            )
            return

    if not os.path.exists(BOT_STATE_FILE):
        bot_state = _normalize_bot_state(None)
        return
    try:
        with open(BOT_STATE_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
        bot_state = _normalize_bot_state(raw)
        logger.info(
            "Loaded bot state from %s (%d link(s), %d referrer(s))",
            BOT_STATE_FILE,
            len(bot_state["referral_links"]),
            len(bot_state["referrals"]),
        )
    except Exception as exc:
        logger.warning("Failed to load %s (%s); starting with empty state.", BOT_STATE_FILE, exc)
        bot_state = _normalize_bot_state(None)


async def set_user_mode(user_id: int, mode_key: str) -> None:
    """Save a user's active mode in memory, Firebase RTDB (if set), and local JSON."""
    uid = str(user_id)
    async with _modes_lock:
        user_modes[uid] = mode_key
        snapshot = dict(user_modes)

    if _is_firebase_enabled():
        await _firebase_put_async(f"{FIREBASE_MODES_NODE}/{uid}", mode_key)

    try:
        await asyncio.to_thread(_atomic_write_json, MODES_FILE, snapshot)
    except Exception as exc:
        logger.error("Could not persist %s: %s", MODES_FILE, exc)


def get_user_mode(user_id: int) -> Optional[str]:
    mode = user_modes.get(str(user_id))
    return mode if mode in MODES else None


async def _persist_bot_state_local(snapshot: dict[str, dict[str, Any]]) -> None:
    try:
        await asyncio.to_thread(_atomic_write_json, BOT_STATE_FILE, snapshot)
    except Exception as exc:
        logger.error("Could not persist %s: %s", BOT_STATE_FILE, exc)


def _snapshot_bot_state_unlocked() -> dict[str, dict[str, Any]]:
    return {
        "referral_links": dict(bot_state["referral_links"]),
        "referrals": {k: list(v) for k, v in bot_state["referrals"].items()},
        "referred_by": dict(bot_state["referred_by"]),
    }


async def get_or_create_referral_link(user_id: int) -> str:
    """Return a persisted deterministic referral link per user."""
    uid = str(user_id)
    expected_link = f"{BOT_BASE_LINK}ref_{uid}"
    changed = False
    async with _state_lock:
        current = bot_state["referral_links"].get(uid)
        if not current or current != expected_link:
            bot_state["referral_links"][uid] = expected_link
            changed = True
        link = bot_state["referral_links"][uid]
        snapshot = _snapshot_bot_state_unlocked()

    if changed:
        if _is_firebase_enabled():
            await _firebase_put_async(f"{FIREBASE_STATE_NODE}/referral_links/{uid}", link)
        await _persist_bot_state_local(snapshot)
    return link


def get_referral_count(user_id: int) -> int:
    """Return how many unique users joined via this user's referral link."""
    return len(bot_state["referrals"].get(str(user_id), []))


async def record_referral_if_valid(new_user_id: int, referrer_id: int) -> bool:
    """
    Record a referral once per new user (ignores self-referrals & duplicates).
    Returns True if a new referral was recorded.
    """
    if new_user_id == referrer_id:
        return False
    new_uid = str(new_user_id)
    ref_uid = str(referrer_id)
    recorded = False
    invited_copy: list[str] = []

    async with _state_lock:
        if new_uid in bot_state["referred_by"]:
            return False
        invited_list = bot_state["referrals"].setdefault(ref_uid, [])
        if new_uid not in invited_list:
            invited_list.append(new_uid)
        invited_copy = list(invited_list)
        bot_state["referred_by"][new_uid] = ref_uid
        recorded = True
        snapshot = _snapshot_bot_state_unlocked()

    if recorded:
        if _is_firebase_enabled():
            await asyncio.gather(
                _firebase_put_async(f"{FIREBASE_STATE_NODE}/referred_by/{new_uid}", ref_uid),
                _firebase_put_async(f"{FIREBASE_STATE_NODE}/referrals/{ref_uid}", invited_copy),
            )
        await _persist_bot_state_local(snapshot)
        logger.info("Recorded referral: referrer=%s -> new_user=%s", ref_uid, new_uid)
    return recorded


async def build_monetization_footer(user_id: int) -> str:
    """Build the referral + Adsterra sponsor footer appended to EVERY AI reply."""
    ref_link = await get_or_create_referral_link(user_id)
    ref_count = get_referral_count(user_id)
    return (
        "────────────────────\n"
        f"🔗 Your ModeX AI Referral Link (Invited: {ref_count}):\n"
        f"{ref_link}\n\n"
        "✨ Sponsor / Support ModeX AI:\n"
        f"{ADSTERRA_SMART_LINK}"
    )


# ---------------------------------------------------------------------------
# Force-Join Channel Gate & Inline Keyboards
# ---------------------------------------------------------------------------
def _parse_channel_chat_id(raw_id: str) -> Union[int, str]:
    """Convert numeric chat IDs like '-1001234567890' to int for Telegram API."""
    cleaned = raw_id.strip()
    if cleaned.startswith("-") and cleaned[1:].isdigit():
        return int(cleaned)
    if cleaned.isdigit():
        return int(cleaned)
    return cleaned


def build_mode_keyboard() -> InlineKeyboardMarkup:
    """Create the 4-mode ModeX AI InlineKeyboardMarkup."""
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(MODES["photo_notes"]["label"], callback_data="mode:photo_notes")],
            [InlineKeyboardButton(MODES["gaming"]["label"], callback_data="mode:gaming")],
            [InlineKeyboardButton(MODES["pdf_flashcards"]["label"], callback_data="mode:pdf_flashcards")],
            [InlineKeyboardButton(MODES["creator_hooks"]["label"], callback_data="mode:creator_hooks")],
        ]
    )


def build_force_join_keyboard() -> InlineKeyboardMarkup:
    """Create the Force-Join gate keyboard with channel link + verify button."""
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton("📢 Join Channel", url=CHANNEL_URL)],
            [InlineKeyboardButton("✅ I Have Joined (Verify)", callback_data="verify_join")],
        ]
    )


async def is_user_in_required_channel(
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
) -> bool:
    """
    Check whether the user is a member/admin/creator of CHANNEL_CHAT_ID.
    Never crashes if the channel is a placeholder or the bot is not yet admin.
    """
    if not FORCE_JOIN_ENABLED:
        return True

    if not CHANNEL_CHAT_ID or CHANNEL_CHAT_ID == DEMO_CHANNEL_USERNAME:
        logger.warning(
            "FORCE_JOIN_ENABLED=True but CHANNEL_CHAT_ID is still the demo placeholder (%s). "
            "Set CHANNEL_CHAT_ID & make the bot admin, or set DEMO_BYPASS_MEMBERSHIP=true for testing.",
            CHANNEL_CHAT_ID,
        )
        return DEMO_BYPASS_MEMBERSHIP

    chat_id = _parse_channel_chat_id(CHANNEL_CHAT_ID)
    try:
        member = await context.bot.get_chat_member(chat_id=chat_id, user_id=user_id)
        status = getattr(member, "status", None)
        return status in VERIFIED_MEMBER_STATUSES
    except TelegramError as exc:
        logger.warning(
            "Channel membership check failed for user=%s chat=%s (%s). "
            "Make sure the bot is an admin in the channel. Returning DEMO_BYPASS_MEMBERSHIP=%s.",
            user_id,
            CHANNEL_CHAT_ID,
            exc,
            DEMO_BYPASS_MEMBERSHIP,
        )
        return DEMO_BYPASS_MEMBERSHIP
    except Exception as exc:
        logger.warning(
            "Unexpected error during membership check for user=%s (%s). Returning DEMO_BYPASS_MEMBERSHIP=%s.",
            user_id,
            exc,
            DEMO_BYPASS_MEMBERSHIP,
        )
        return DEMO_BYPASS_MEMBERSHIP


async def send_force_join_gate(update: Update) -> None:
    """Block usage until the user joins the required channel."""
    message = update.effective_message
    if not message:
        return
    await message.reply_text(
        "🔒 Join Required to Use ModeX AI\n\n"
        "Please join our official channel first, then tap '✅ I Have Joined (Verify)' "
        "to unlock all 4 ModeX AI modes.",
        reply_markup=build_force_join_keyboard(),
        disable_web_page_preview=True,
    )


async def ensure_joined_or_gate(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
) -> bool:
    """Return True if allowed to proceed; otherwise send gate message and return False."""
    user = update.effective_user
    if not user:
        return False
    joined = await is_user_in_required_channel(context, user.id)
    if not joined:
        await send_force_join_gate(update)
        return False
    return True


# ---------------------------------------------------------------------------
# Helpers: Text Chunking, Typing Action, PDF Parsing, Safe URL Fetching
# ---------------------------------------------------------------------------
def chunk_text(text: str, limit: int = MAX_TELEGRAM_MESSAGE_LEN) -> list[str]:
    """Split long replies into Telegram-safe chunks."""
    cleaned = (text or "").strip()
    if not cleaned:
        return ["(No response text was returned.)"]
    if len(cleaned) <= limit:
        return [cleaned]

    chunks: list[str] = []
    remaining = cleaned
    while len(remaining) > limit:
        split_at = remaining.rfind("\n", 0, limit)
        if split_at < limit // 3:
            split_at = remaining.rfind(" ", 0, limit)
        if split_at < limit // 3:
            split_at = limit
        chunks.append(remaining[:split_at].strip())
        remaining = remaining[split_at:].strip()
    if remaining:
        chunks.append(remaining)
    return chunks


async def send_long_reply(
    update: Update,
    text: str,
    footer: Optional[str] = None,
) -> None:
    """
    Send text across one or more Telegram messages without parse errors.
    If footer is provided, append it ONCE (merged cleanly or as final chunk)
    so links are never split or duplicated across chunks.
    """
    message = update.effective_message
    if not message:
        return

    parts = chunk_text(text)
    if footer:
        clean_footer = footer.strip()
        if len(parts[-1]) + len(clean_footer) + 2 <= MAX_TELEGRAM_MESSAGE_LEN:
            parts[-1] = f"{parts[-1]}\n\n{clean_footer}"
        else:
            parts.append(clean_footer)

    for part in parts:
        await message.reply_text(part, disable_web_page_preview=True)


async def _keep_typing(chat: Any, stop_event: asyncio.Event) -> None:
    """Send typing chat action periodically until stop_event is set."""
    while not stop_event.is_set():
        try:
            await chat.send_action(ChatAction.TYPING)
        except Exception:
            pass
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=4.5)
        except asyncio.TimeoutError:
            continue


def extract_pdf_text_sync(pdf_bytes: bytes) -> str:
    """Extract text from PDF bytes using pypdf if available."""
    if PdfReader is None:
        return ""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    extracted: list[str] = []
    total_chars = 0
    for idx, page in enumerate(reader.pages, start=1):
        page_text = (page.extract_text() or "").strip()
        if page_text:
            block = f"[Page {idx}]\n{page_text}"
            extracted.append(block)
            total_chars += len(block)
            if total_chars >= MAX_PDF_TEXT_CHARS:
                break
    return "\n\n".join(extracted)[:MAX_PDF_TEXT_CHARS]


def _is_public_hostname(hostname: str) -> bool:
    """Block loopback, private, link-local, multicast, and reserved IPs (SSRF guard)."""
    if not hostname:
        return False
    lower = hostname.lower()
    if lower in {"localhost", "metadata.google.internal"}:
        return False
    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror:
        return False
    if not infos:
        return False
    for info in infos:
        ip_str = info[4][0]
        try:
            ip = ipaddress.ip_address(ip_str)
        except ValueError:
            return False
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_unspecified
        ):
            return False
    return True


def _strip_html(raw_html: str) -> str:
    """Convert raw HTML to readable plain text."""
    text = re.sub(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw_html, flags=re.I | re.S)
    text = re.sub(r"<br\s*/?>|</p>|</div>|</li>|</h[1-6]>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)[:MAX_PDF_TEXT_CHARS]


async def fetch_public_url_text(url: str) -> str:
    """Safely fetch text content from a public HTTP/HTTPS URL with redirect validation."""
    current = url
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(12.0),
        follow_redirects=False,
        headers={"User-Agent": "ModeXAI-TelegramBot/1.0"},
    ) as client:
        for _ in range(MAX_URL_REDIRECTS + 1):
            parsed = urlparse(current)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise ValueError("Only public http:// or https:// links are supported.")
            is_public = await asyncio.to_thread(_is_public_hostname, parsed.hostname)
            if not is_public:
                raise ValueError("That link cannot be fetched (non-public or unreachable host).")

            async with client.stream("GET", current) as resp:
                if resp.status_code in {301, 302, 303, 307, 308}:
                    location = resp.headers.get("location")
                    if not location:
                        raise ValueError("Redirect link was missing a destination.")
                    current = urljoin(current, location)
                    continue
                if resp.status_code >= 400:
                    raise ValueError(f"Could not read link (HTTP {resp.status_code}).")

                content_type = resp.headers.get("content-type", "").lower()
                buf = bytearray()
                async for chunk in resp.aiter_bytes():
                    buf.extend(chunk)
                    if len(buf) >= MAX_URL_FETCH_BYTES:
                        break
                data = bytes(buf)

                if "application/pdf" in content_type or current.lower().endswith(".pdf"):
                    if PdfReader is None:
                        raise ValueError("PDF link detected, but pypdf is not installed.")
                    text = await asyncio.to_thread(extract_pdf_text_sync, data)
                    if not text:
                        raise ValueError("Could not extract readable text from that PDF link.")
                    return text

                if not ("text/" in content_type or "json" in content_type or "xml" in content_type):
                    raise ValueError(f"Unsupported link content type: {content_type or 'unknown'}.")

                decoded = data.decode("utf-8", errors="replace")
                return _strip_html(decoded) if "html" in content_type else decoded[:MAX_PDF_TEXT_CHARS]

    raise ValueError("Too many redirects while trying to open that link.")


# ---------------------------------------------------------------------------
# Gemini API Wrapper (standard google-genai generate_content API)
# ---------------------------------------------------------------------------
def _call_gemini_sync(
    prompt_text: str,
    system_instruction: str,
    media_bytes: Optional[bytes] = None,
    media_mime_type: Optional[str] = None,
) -> str:
    """Blocking call to client.models.generate_content; run inside asyncio.to_thread."""
    client = get_gemini_client()
    if media_bytes is not None and media_mime_type:
        contents: Any = [
            genai_types.Part.from_bytes(data=media_bytes, mime_type=media_mime_type),
            prompt_text,
        ]
    else:
        contents = prompt_text

    config = genai_types.GenerateContentConfig(
        system_instruction=system_instruction,
    )
    response = client.models.generate_content(
        model=GEMINI_MODEL,
        contents=contents,
        config=config,
    )
    text = (getattr(response, "text", None) or "").strip()
    if not text:
        raise RuntimeError("Gemini returned an empty response.")
    return text


async def run_with_60s_timer(
    update: Update,
    prompt_text: str,
    system_instruction: str,
    media_bytes: Optional[bytes] = None,
    media_mime_type: Optional[str] = None,
) -> None:
    """
    Enforces:
    - Single in-flight request per user (prevents duplicate/overlapping runs)
    - Basic cooldown rate limiting
    - Strict 60-second asyncio.wait_for timeout with at-most-once reply
    - Appends per-user referral link + Adsterra Smart Link to EVERY AI reply
    - Clean error handling without crashing the bot
    """
    user = update.effective_user
    chat = update.effective_chat
    message = update.effective_message
    if not user or not chat or not message:
        return

    user_id = user.id
    if user_id in in_flight_users:
        await message.reply_text("⏳ Please wait — your previous request is still processing.")
        return

    now = time.monotonic()
    last_ts = user_last_request_ts.get(user_id, 0.0)
    remaining_cd = RATE_LIMIT_SECONDS - (now - last_ts)
    if remaining_cd > 0:
        await message.reply_text(
            f"⏳ Slow down a bit — please wait {remaining_cd:.1f}s before sending another request."
        )
        return

    user_last_request_ts[user_id] = now
    in_flight_users.add(user_id)
    stop_typing = asyncio.Event()
    typing_task = asyncio.create_task(_keep_typing(chat, stop_typing))
    replied = False

    api_error_cls = genai_errors.APIError if genai_errors is not None else ()

    try:
        reply_text = await asyncio.wait_for(
            asyncio.to_thread(
                _call_gemini_sync,
                prompt_text,
                system_instruction,
                media_bytes,
                media_mime_type,
            ),
            timeout=REQUEST_TIMEOUT_SECONDS,
        )
        footer = await build_monetization_footer(user_id)
        stop_typing.set()
        if not replied:
            replied = True
            await send_long_reply(update, reply_text, footer=footer)

    except asyncio.TimeoutError:
        stop_typing.set()
        logger.warning(
            "Gemini request timed out after %.0fs for user %s",
            REQUEST_TIMEOUT_SECONDS,
            user_id,
        )
        if not replied:
            replied = True
            await message.reply_text(TIMEOUT_MESSAGE)

    except ValueError as exc:
        stop_typing.set()
        if not replied:
            replied = True
            await message.reply_text(f"⚠️ Setup error: {exc}")

    except api_error_cls as exc:
        stop_typing.set()
        status = getattr(exc, "code", None)
        logger.error("Gemini API error (%s) for user %s: %s", status, user_id, exc)
        if status == 429:
            msg = "⚠️ API rate limit / quota reached. Please try again in a minute."
        elif status in (400, 403):
            msg = "⚠️ Gemini API rejected the request. Check GEMINI_API_KEY and model permissions."
        elif status == 404:
            msg = f"⚠️ Model '{GEMINI_MODEL}' was not found. Check GEMINI_MODEL configuration."
        else:
            msg = "⚠️ Gemini server error. Please try again shortly."
        if not replied:
            replied = True
            await message.reply_text(msg)

    except (NetworkError, TimedOut, httpx.RequestError) as exc:
        stop_typing.set()
        logger.error("Network error for user %s: %s", user_id, exc)
        if not replied:
            replied = True
            await message.reply_text(TIMEOUT_MESSAGE)

    except RetryAfter as exc:
        stop_typing.set()
        logger.warning("Telegram RetryAfter %ss for user %s", exc.retry_after, user_id)
        await asyncio.sleep(min(float(exc.retry_after), 5.0))
        if not replied:
            replied = True
            await message.reply_text("⚠️ Telegram is busy. Please resend in a few seconds.")

    except Exception as exc:
        stop_typing.set()
        logger.exception("Unexpected error while handling user %s: %s", user_id, exc)
        if not replied:
            replied = True
            await message.reply_text(
                "⚠️ Something went wrong while generating your reply. Please try again."
            )

    finally:
        stop_typing.set()
        typing_task.cancel()
        try:
            await typing_task
        except asyncio.CancelledError:
            pass
        in_flight_users.discard(user_id)


# ---------------------------------------------------------------------------
# Command & Callback Handlers
# ---------------------------------------------------------------------------
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Capture referral payload, enforce Force-Join gate, then show 4 ModeX AI modes."""
    message = update.effective_message
    user = update.effective_user
    if not message or not user:
        return

    # Record referral BEFORE force-join gate so joining right after preserves attribution
    if context.args:
        match = REF_ARG_PATTERN.match(context.args[0].strip())
        if match:
            referrer_id = int(match.group(1))
            await record_referral_if_valid(new_user_id=user.id, referrer_id=referrer_id)

    # Ensure user always has a persisted referral link ready
    await get_or_create_referral_link(user.id)

    if not await ensure_joined_or_gate(update, context):
        return

    footer = await build_monetization_footer(user.id)
    text = (
        "👋 Welcome to ModeX AI!\n\n"
        "Choose a mode below to get started. You can switch anytime with /change:\n\n"
        f"{footer}"
    )
    await message.reply_text(
        text,
        reply_markup=build_mode_keyboard(),
        disable_web_page_preview=True,
    )


async def cmd_change(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Re-display the 4-mode selector after checking channel membership."""
    message = update.effective_message
    user = update.effective_user
    if not message or not user:
        return

    if not await ensure_joined_or_gate(update, context):
        return

    current = get_user_mode(user.id)
    current_line = f"Current mode: {MODES[current]['short']}\n\n" if current else ""
    await message.reply_text(
        f"{current_line}Select the ModeX AI mode you want to use:",
        reply_markup=build_mode_keyboard(),
    )


async def handle_callback_query(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle Force-Join verification callback and 4-mode selection callbacks."""
    query = update.callback_query
    user = update.effective_user
    if not query or not user:
        return

    data = query.data or ""

    # 1) Force-Join verification button
    if data == "verify_join":
        joined = await is_user_in_required_channel(context, user.id)
        if not joined:
            await query.answer(
                "Please join the channel first, then tap Verify again.",
                show_alert=True,
            )
            return

        await query.answer("✅ Verified! Welcome to ModeX AI.")
        footer = await build_monetization_footer(user.id)
        welcome_text = (
            "✅ Channel membership verified!\n\n"
            "Choose a ModeX AI mode below to get started (switch anytime with /change):\n\n"
            f"{footer}"
        )
        try:
            await query.edit_message_text(
                welcome_text,
                reply_markup=build_mode_keyboard(),
                disable_web_page_preview=True,
            )
        except TelegramError:
            if query.message:
                await query.message.reply_text(
                    welcome_text,
                    reply_markup=build_mode_keyboard(),
                    disable_web_page_preview=True,
                )
        return

    # 2) Mode selection buttons
    if not data.startswith("mode:"):
        await query.answer("Unknown action.", show_alert=False)
        return

    if not await is_user_in_required_channel(context, user.id):
        await query.answer("Please join the required channel first.", show_alert=True)
        if query.message:
            await query.message.reply_text(
                "🔒 Please join our official channel and verify to unlock ModeX AI.",
                reply_markup=build_force_join_keyboard(),
                disable_web_page_preview=True,
            )
        return

    mode_key = data.split(":", 1)[1]
    if mode_key not in MODES:
        await query.answer("Invalid mode selected.", show_alert=True)
        return

    await set_user_mode(user.id, mode_key)
    await query.answer(f"Mode set: {MODES[mode_key]['short']}")

    mode_info = MODES[mode_key]
    confirmation = (
        f"✅ Active Mode: {mode_info['short']}\n\n"
        f"{mode_info['hint']}\n\n"
        "Use /change anytime to switch modes."
    )
    try:
        await query.edit_message_text(confirmation)
    except TelegramError:
        if query.message:
            await query.message.reply_text(confirmation)


async def prompt_select_mode(update: Update) -> None:
    message = update.effective_message
    if not message:
        return
    await message.reply_text(
        "Please pick a ModeX AI mode first using /start or /change (or tap a button below):",
        reply_markup=build_mode_keyboard(),
    )


# ---------------------------------------------------------------------------
# Content Handlers (Text, Photos, PDF / Image Documents)
# ---------------------------------------------------------------------------
async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    message = update.effective_message
    if not user or not message or not message.text:
        return

    if not await ensure_joined_or_gate(update, context):
        return

    mode_key = get_user_mode(user.id)
    if not mode_key:
        await prompt_select_mode(update)
        return

    user_text = message.text.strip()
    if not user_text:
        return

    if mode_key == "pdf_flashcards":
        match = URL_PATTERN.search(user_text)
        if match:
            url = match.group(0).rstrip(").,;!?")
            try:
                fetched_text = await fetch_public_url_text(url)
            except Exception as exc:
                await message.reply_text(f"⚠️ Could not load that link: {exc}")
                return
            if not fetched_text.strip():
                await message.reply_text("⚠️ That link did not contain readable text to summarize.")
                return
            prompt = (
                f"User message: {user_text}\n\n"
                f"Extracted content from {url}:\n{fetched_text}\n\n"
                "Create a short summary, key terms, and Q&A flashcards."
            )
        else:
            prompt = (
                f"Study material / text:\n{user_text}\n\n"
                "Create a short summary, key terms, and Q&A flashcards."
            )
        await run_with_60s_timer(update, prompt, MODES[mode_key]["system"])
        return

    if mode_key == "photo_notes":
        prompt = (
            f"Student question or notes request:\n{user_text}\n\n"
            "Create structured study notes, key formulas, and step-by-step solutions."
        )
        await run_with_60s_timer(update, prompt, MODES[mode_key]["system"])
        return

    await run_with_60s_timer(update, user_text, MODES[mode_key]["system"])


async def _process_image_bytes(
    update: Update,
    mode_key: str,
    image_bytes: bytes,
    mime_type: str,
    caption: str,
) -> None:
    if len(image_bytes) > MAX_INLINE_MEDIA_BYTES:
        if update.effective_message:
            await update.effective_message.reply_text(
                "⚠️ That image is too large (max 15 MB). Please send a smaller photo."
            )
        return

    if mode_key == "photo_notes":
        instruction = caption or (
            "Read this homework/exam image carefully. Provide structured notes, "
            "all relevant formulas, and clean step-by-step solutions."
        )
    elif mode_key == "gaming":
        instruction = caption or (
            "Analyze this gaming screenshot (e.g., HUD/sensitivity/loadout/stats) "
            "and give practical improvement tips plus a device-variation disclaimer."
        )
    elif mode_key == "creator_hooks":
        instruction = caption or (
            "Analyze this image/thumbnail idea and generate captions, punchy thumbnail text hooks, "
            "opening lines, and bio ideas."
        )
    else:
        instruction = caption or (
            "Extract the visible study content from this image and create a short summary "
            "plus Q&A flashcards."
        )

    await run_with_60s_timer(
        update=update,
        prompt_text=instruction,
        system_instruction=MODES[mode_key]["system"],
        media_bytes=image_bytes,
        media_mime_type=mime_type,
    )


async def handle_photo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    message = update.effective_message
    if not user or not message or not message.photo:
        return

    if not await ensure_joined_or_gate(update, context):
        return

    mode_key = get_user_mode(user.id)
    if not mode_key:
        await prompt_select_mode(update)
        return

    if mode_key != "photo_notes":
        await message.reply_text(
            f"ℹ️ You are currently in '{MODES[mode_key]['short']}' mode. "
            "Tip: use /change -> Photo-to-Notes for best homework/exam breakdowns. Processing your photo now..."
        )

    try:
        largest = message.photo[-1]
        tg_file = await largest.get_file()
        raw = bytes(await tg_file.download_as_bytearray())
    except Exception as exc:
        logger.error("Failed to download Telegram photo: %s", exc)
        await message.reply_text("⚠️ Could not download your photo. Please try sending it again.")
        return

    await _process_image_bytes(
        update=update,
        mode_key=mode_key,
        image_bytes=raw,
        mime_type="image/jpeg",
        caption=(message.caption or "").strip(),
    )


async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    user = update.effective_user
    message = update.effective_message
    if not user or not message or not message.document:
        return

    if not await ensure_joined_or_gate(update, context):
        return

    mode_key = get_user_mode(user.id)
    if not mode_key:
        await prompt_select_mode(update)
        return

    doc = message.document
    file_name = (doc.file_name or "").lower()
    mime_type = (doc.mime_type or "").lower()
    caption = (message.caption or "").strip()

    if doc.file_size and doc.file_size > MAX_INLINE_MEDIA_BYTES:
        await message.reply_text("⚠️ File is too large (max 15 MB). Please send a smaller file.")
        return

    # Support images sent as uncompressed files (JPEG/PNG/WebP)
    if mime_type in {"image/jpeg", "image/png", "image/webp"}:
        try:
            tg_file = await doc.get_file()
            raw = bytes(await tg_file.download_as_bytearray())
        except Exception as exc:
            logger.error("Failed to download image document: %s", exc)
            await message.reply_text("⚠️ Could not download that image file.")
            return
        await _process_image_bytes(update, mode_key, raw, mime_type, caption)
        return

    is_pdf = mime_type == "application/pdf" or file_name.endswith(".pdf")
    if not is_pdf:
        await message.reply_text(
            "⚠️ Please send a PDF document, a photo/image (JPG/PNG/WebP), a link, or plain text."
        )
        return

    if mode_key != "pdf_flashcards":
        await message.reply_text(
            f"ℹ️ PDFs work best in 'PDF & Link to Summary + Flashcards' mode (/change). "
            f"Processing in '{MODES[mode_key]['short']}' mode..."
        )

    try:
        tg_file = await doc.get_file()
        pdf_bytes = bytes(await tg_file.download_as_bytearray())
    except Exception as exc:
        logger.error("Failed to download PDF: %s", exc)
        await message.reply_text("⚠️ Could not download your PDF. Please try again.")
        return

    extracted_text = ""
    if PdfReader is not None:
        try:
            extracted_text = await asyncio.to_thread(extract_pdf_text_sync, pdf_bytes)
        except Exception as exc:
            logger.warning("pypdf extraction failed (%s); falling back to inline PDF.", exc)
            extracted_text = ""

    if extracted_text:
        prompt = (
            f"Document name: {doc.file_name or 'uploaded.pdf'}\n"
            + (f"User instruction: {caption}\n" if caption else "")
            + f"\nExtracted text:\n{extracted_text}\n\n"
            "Generate a concise summary, key terms, and Q&A flashcards."
        )
        await run_with_60s_timer(update, prompt, MODES[mode_key]["system"])
    else:
        # Fallback for scanned PDFs or environments where pypdf is not installed
        hint = caption or (
            "Read this PDF document and produce a concise summary, key terms, and Q&A flashcards."
        )
        if PdfReader is None:
            logger.info("pypdf not installed; sending PDF directly to Gemini.")
        await run_with_60s_timer(
            update=update,
            prompt_text=hint,
            system_instruction=MODES[mode_key]["system"],
            media_bytes=pdf_bytes,
            media_mime_type="application/pdf",
        )


async def global_error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Prevent unhandled exceptions from crashing polling."""
    logger.exception("Unhandled exception in update %s: %s", update, context.error)


# ---------------------------------------------------------------------------
# Entry Point
# ---------------------------------------------------------------------------
def build_application() -> Application:
    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("change", cmd_change))
    app.add_handler(CallbackQueryHandler(handle_callback_query))
    app.add_handler(MessageHandler(filters.PHOTO, handle_photo))
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))
    app.add_error_handler(global_error_handler)
    return app


def main() -> None:
    if _GENAI_IMPORT_ERROR is not None:
        logger.error(
            "Missing dependency 'google-genai' (%s). "
            "Install with 'pip install -r requirements.txt' on Render or a standard Python env "
            "(browser Pyodide is not supported for this bot).",
            _GENAI_IMPORT_ERROR,
        )
        return

    # Bind Render Web Service health-check port immediately
    start_health_server(PORT)

    # Load persisted modes and referral state (Firebase RTDB if configured, else local JSON)
    if _is_firebase_enabled():
        logger.info("Firebase RTDB persistence enabled (%s)", FIREBASE_DB_URL)
    else:
        logger.info("FIREBASE_DB_URL not set; using local JSON fallback (%s, %s)", MODES_FILE, BOT_STATE_FILE)

    load_user_modes()
    load_bot_state()

    if not TELEGRAM_BOT_TOKEN or TELEGRAM_BOT_TOKEN == DEMO_TELEGRAM_TOKEN:
        logger.error(
            "TELEGRAM_BOT_TOKEN is missing or using the demo placeholder. "
            "Set TELEGRAM_BOT_TOKEN (and GEMINI_API_KEY) in Render Environment Variables."
        )
        return

    if not GEMINI_API_KEY or GEMINI_API_KEY == DEMO_GEMINI_API_KEY:
        logger.warning(
            "GEMINI_API_KEY is missing or using the demo placeholder; "
            "bot will start polling, but AI requests will prompt for setup until set."
        )

    if FORCE_JOIN_ENABLED and CHANNEL_CHAT_ID == DEMO_CHANNEL_USERNAME:
        logger.warning(
            "CHANNEL_CHAT_ID is still set to demo placeholder '%s' (DEMO_BYPASS_MEMBERSHIP=%s). "
            "Replace with your real @channel_username or -100... chat ID and make the bot an admin.",
            CHANNEL_CHAT_ID,
            DEMO_BYPASS_MEMBERSHIP,
        )

    if "DEMO_SMART_LINK" in ADSTERRA_SMART_LINK:
        logger.warning(
            "ADSTERRA_SMART_LINK is still using the demo placeholder URL. "
            "Set ADSTERRA_SMART_LINK in your environment before launching publicly."
        )

    logger.info(
        "Starting ModeX AI Bot (model=%s, timeout=%.0fs, force_join=%s, port=%d)...",
        GEMINI_MODEL,
        REQUEST_TIMEOUT_SECONDS,
        FORCE_JOIN_ENABLED,
        PORT,
    )
    app = build_application()
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
