#!/usr/bin/env python3
"""
Telegram Bot - Reinstall OS v2.0
by xyzval

Features:
- Multi-VPS management (save multiple VPS)
- Inline button menu (reinstall, info, reboot, ssh)
- Professional loading UI
- Auto-fix Linux password after install
"""

import os
import json
import logging
import asyncio
import base64
import gzip
import hashlib
import hmac
import re
import socket
import subprocess
import threading
import time as _time
import shlex
import urllib.request
import uuid
import secrets
import paramiko
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup, BotCommand, BotCommandScopeChat
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ConversationHandler,
    filters,
    ContextTypes,
    TypeHandler,
    ApplicationHandlerStop,
)
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    level=logging.INFO,
)
logger = logging.getLogger(__name__)
# Prevent Telegram bot tokens from being written inside INFO-level HTTP URLs.
logging.getLogger("httpx").setLevel(logging.WARNING)

BOT_TOKEN = os.getenv("BOT_TOKEN")
LEGACY_ALLOWED_USERS = [
    item.strip() for item in os.getenv("ALLOWED_USERS", "").split(",") if item.strip()
]
OWNER_ID = os.getenv("OWNER_ID", "").strip()
if not OWNER_ID and LEGACY_ALLOWED_USERS:
    # Backward-compatible migration for installations created before OWNER_ID.
    OWNER_ID = LEGACY_ALLOWED_USERS[0]

# Direktori tempat bot.py berada (bukan hardcode /opt/reinstallos), supaya /update
# dan penyimpanan data tetap benar walau bot diinstall di folder lain.
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VPS_FILE = os.path.join(BASE_DIR, "vps_data.json")
AUTH_USERS_FILE = os.path.join(BASE_DIR, "authorized_users.json")
JOBS_FILE = os.path.join(BASE_DIR, "reinstall_jobs.json")
RESTART_NOTIFY_FILE = os.path.join(BASE_DIR, ".restart_notify")
SSH_KEYS_DIR = os.path.join(BASE_DIR, "ssh_keys")
_SSH_KEY_LOCK = threading.Lock()
SERVICE_NAME = os.getenv("SERVICE_NAME", "reinstall-bot")
MAX_ACTIVE_REINSTALL_JOBS = max(1, int(os.getenv("MAX_ACTIVE_REINSTALL_JOBS", "4")))
MAX_ACTIVE_REINSTALL_JOBS_PER_USER = max(1, int(os.getenv("MAX_ACTIVE_REINSTALL_JOBS_PER_USER", "3")))
MAX_QUEUED_REINSTALL_JOBS = max(1, int(os.getenv("MAX_QUEUED_REINSTALL_JOBS", "20")))

# Conversation states
(
    ADD_VPS, SELECT_VPS_ACTION, SELECT_OS, SELECT_LANG, CONFIRM, SSH_CMD,
    EDIT_PASS, WIZ_IP, WIZ_PORT, WIZ_USER, WIZ_PASS, EDIT_PORT,
    OWNER_ADD_USER, OWNER_SELECT_EXPIRY, OWNER_CUSTOM_EXPIRY,
) = range(15)


# OS options.  One engine is deliberately used for every target because it can
# prepare a reinstall from either Linux (reinstall.sh) or Windows
# (reinstall.bat).  Keeping a single command grammar is also safer for restart
# recovery than choosing an engine from the current OS.
WINDOWS_OPTIONS = {
    # Pinned DD images avoid the frequently expiring/throttled ISO-search URLs.
    # bin456789 mounts the written NTFS volume, allowing our OpenSSH/RDP hook to
    # configure the final Windows installation before its first boot.
    "win10": {"name": "Windows 10", "cmd": "dd --img __WIN10_DD__"},
    "win11ltsc": {
        "name": "Windows 11 Enterprise LTSC 2024 (24H2)",
        "cmd": "dd --img __WIN11_LTSC_DD__",
    },
    "win11": {"name": "Windows 11", "cmd": "dd --img __WIN11_DD__"},
    "ws2012": {"name": "Windows Server 2012 R2", "cmd": "dd --img __WIN2012_DD__"},
    "ws2016": {"name": "Windows Server 2016", "cmd": "dd --img __WIN2016_DD__"},
    "ws2019": {"name": "Windows Server 2019", "cmd": "dd --img __WIN2019_DD__"},
    "ws2022": {"name": "Windows Server 2022", "cmd": "dd --img __WIN2022_DD__"},
}

LINUX_OPTIONS = {
    "debian12": {"name": "Debian 12", "cmd": "debian 12", "engine": "bin456789"},
    "debian11": {"name": "Debian 11", "cmd": "debian 11", "engine": "bin456789"},
    "ubuntu2204": {"name": "Ubuntu 22.04", "cmd": "ubuntu 22.04", "engine": "bin456789"},
    "ubuntu2004": {"name": "Ubuntu 20.04", "cmd": "ubuntu 20.04", "engine": "bin456789"},
    "centos9": {"name": "CentOS 9 Stream", "cmd": "centos 9", "engine": "bin456789"},
    "alma9": {"name": "AlmaLinux 9", "cmd": "almalinux 9", "engine": "bin456789"},
}

LANG_OPTIONS = {"en": "English", "cn": "Chinese", "jp": "Japanese"}

# Pin all upstream bootstrap scripts to one immutable commit. A cached
# reinstall.sh combined with a newer live trans.sh intentionally aborts as
# "outdated", so branch-main URLs are unsafe during a destructive workflow.
REINSTALL_UPSTREAM_COMMIT = "e3dfb4aea1f2dc2d6377167d8250e3e3fc80d98a"
REINSTALL_UPSTREAM_BASE_URL = (
    "https://raw.githubusercontent.com/bin456789/reinstall/"
    + REINSTALL_UPSTREAM_COMMIT
)
REINSTALL_SH_URL = REINSTALL_UPSTREAM_BASE_URL + "/reinstall.sh"
REINSTALL_BAT_URL = REINSTALL_UPSTREAM_BASE_URL + "/reinstall.bat"
REINSTALL_TRANS_URL = REINSTALL_UPSTREAM_BASE_URL + "/trans.sh"
# The Cygwin origin can reject data-center IPs with HTTP 403. Keep the exact
# official, GPG-verified setup binary in the repository so a Windows source VPS
# never depends on that origin during the destructive reinstall path.
CYGWIN_SETUP_URL = "https://cygwin.com/setup-x86_64.exe"
CYGWIN_SETUP_VERSION = "2.941"
CYGWIN_SETUP_ASSET = os.path.join(
    BASE_DIR, "assets", "cygwin-setup-2.941-x86_64.exe"
)
CYGWIN_SETUP_BYTES = 1604240
CYGWIN_SETUP_SHA256 = "9d31ffc08b14eaaf5ddf15799a934f6bc1be3d87ed986736cb1980c508ed9502"
WINDOWS_OPENSSH_URL = (
    "https://github.com/PowerShell/Win32-OpenSSH/releases/download/"
    "v9.5.0.0p1-Beta/OpenSSH-Win64.zip"
)
WINDOWS_OPENSSH_SHA256 = "bd48fe985d400402c278c485db20e6a82bc4c7f7d8e0ef5a81128f523096530c"
CHROME_ENTERPRISE_MSI_URL = (
    "https://dl.google.com/dl/chrome/install/"
    "googlechromestandaloneenterprise64.msi"
)
WINDOWS_11_LTSC_EN_MIRROR_URL = os.getenv(
    "WINDOWS_11_LTSC_EN_MIRROR_URL", ""
).strip()
WINDOWS_11_LTSC_EN_IMAGE_BYTES = 3742061012
WINDOWS_10_DD_IMAGES = {
    "en": "https://dl.lamp.sh/vhd/en-us_windows10_ltsc.xz",
    "en-us": "https://dl.lamp.sh/vhd/en-us_windows10_ltsc.xz",
    "cn": "https://dl.lamp.sh/vhd/zh-cn_windows10_ltsc.xz",
    "zh-cn": "https://dl.lamp.sh/vhd/zh-cn_windows10_ltsc.xz",
    "jp": "https://dl.lamp.sh/vhd/ja-jp_windows10_ltsc.xz",
    "ja": "https://dl.lamp.sh/vhd/ja-jp_windows10_ltsc.xz",
    "ja-jp": "https://dl.lamp.sh/vhd/ja-jp_windows10_ltsc.xz",
}
WINDOWS_11_DD_IMAGES = {
    "en": "https://dl.lamp.sh/vhd/en-us_windows11.xz",
    "en-us": "https://dl.lamp.sh/vhd/en-us_windows11.xz",
    "cn": "https://dl.lamp.sh/vhd/zh-cn_windows11.xz",
    "zh-cn": "https://dl.lamp.sh/vhd/zh-cn_windows11.xz",
    "jp": "https://dl.lamp.sh/vhd/ja-jp_windows11.xz",
    "ja": "https://dl.lamp.sh/vhd/ja-jp_windows11.xz",
    "ja-jp": "https://dl.lamp.sh/vhd/ja-jp_windows11.xz",
}
# Teddysun Windows 11 Enterprise LTSC 2024, build 26100.1742, BIOS/MBR.
# Published English SHA-1: ea3f5a508d22b1c2d3dd62660a5c523b0db682c1.
WINDOWS_11_LTSC_DD_IMAGES = {
    "en": "https://dl.lamp.sh/vhd/en-us_win11_ltsc.xz",
    "en-us": "https://dl.lamp.sh/vhd/en-us_win11_ltsc.xz",
    "cn": "https://dl.lamp.sh/vhd/zh-cn_win11_ltsc.xz",
    "zh-cn": "https://dl.lamp.sh/vhd/zh-cn_win11_ltsc.xz",
    "jp": "https://dl.lamp.sh/vhd/ja-jp_win11_ltsc.xz",
    "ja": "https://dl.lamp.sh/vhd/ja-jp_win11_ltsc.xz",
    "ja-jp": "https://dl.lamp.sh/vhd/ja-jp_win11_ltsc.xz",
}
WINDOWS_2012_DD_IMAGES = {
    "en": "https://dl.lamp.sh/vhd/en_win2012r2.xz",
    "en-us": "https://dl.lamp.sh/vhd/en_win2012r2.xz",
    "cn": "https://dl.lamp.sh/vhd/cn_win2012r2.xz",
    "zh-cn": "https://dl.lamp.sh/vhd/cn_win2012r2.xz",
    "jp": "https://dl.lamp.sh/vhd/ja_win2012r2.xz",
    "ja": "https://dl.lamp.sh/vhd/ja_win2012r2.xz",
    "ja-jp": "https://dl.lamp.sh/vhd/ja_win2012r2.xz",
}
WINDOWS_2016_DD_IMAGES = {
    "en": "https://dl.lamp.sh/vhd/en_win2016.xz",
    "en-us": "https://dl.lamp.sh/vhd/en_win2016.xz",
    "cn": "https://dl.lamp.sh/vhd/cn_win2016.xz",
    "zh-cn": "https://dl.lamp.sh/vhd/cn_win2016.xz",
    "jp": "https://dl.lamp.sh/vhd/ja_win2016.xz",
    "ja": "https://dl.lamp.sh/vhd/ja_win2016.xz",
    "ja-jp": "https://dl.lamp.sh/vhd/ja_win2016.xz",
}
WINDOWS_2019_DD_IMAGES = {
    "en": "https://dl.lamp.sh/vhd/en_win2019.xz",
    "en-us": "https://dl.lamp.sh/vhd/en_win2019.xz",
    "cn": "https://dl.lamp.sh/vhd/cn_win2019.xz",
    "zh-cn": "https://dl.lamp.sh/vhd/cn_win2019.xz",
    "jp": "https://dl.lamp.sh/vhd/ja_win2019.xz",
    "ja": "https://dl.lamp.sh/vhd/ja_win2019.xz",
    "ja-jp": "https://dl.lamp.sh/vhd/ja_win2019.xz",
}
WINDOWS_2022_DD_IMAGES = {
    "en": "https://dl.lamp.sh/vhd/en-us_win2022.xz",
    "en-us": "https://dl.lamp.sh/vhd/en-us_win2022.xz",
    "cn": "https://dl.lamp.sh/vhd/zh-cn_win2022.xz",
    "zh-cn": "https://dl.lamp.sh/vhd/zh-cn_win2022.xz",
    "jp": "https://dl.lamp.sh/vhd/ja-jp_win2022.xz",
    "ja": "https://dl.lamp.sh/vhd/ja-jp_win2022.xz",
    "ja-jp": "https://dl.lamp.sh/vhd/ja-jp_win2022.xz",
}
LINUX_INSTALL_USER = "root"
LINUX_INSTALL_PASSWORD = "Digicore@1"
# A fresh Windows image always starts with this bootstrap account. New jobs
# replace it with one stable six-character account per VPS, verify fresh SSH
# authentication, and only then disable the predictable built-in account.
WINDOWS_INSTALL_USER = "Administrator"
WINDOWS_LOGIN_LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"
WINDOWS_LOGIN_ALPHABET = WINDOWS_LOGIN_LETTERS + "23456789"
WINDOWS_LOGIN_LENGTH = 6
# Pinned DD images boot with the vendor credential; successful jobs rotate it
# to the requested final credential and verify an authenticated SSH endpoint.
WINDOWS_IMAGE_PASSWORD = "Teddysun.com"
WINDOWS_INSTALL_PASSWORD = "digicore"
WINDOWS_BRAND_NAME = "ITIL"
# The installer configures 22/22022 and retains a saved custom port. External
# verification accepts one authenticated endpoint; 443 supports UpCloud trial
# networks that block inter-VPS TCP on the standard SSH ports.
PRIMARY_SSH_PORT = 22022
FALLBACK_SSH_PORT = 22
UPCLOUD_TRIAL_SSH_PORT = 443
SSH_ACCESS_PORTS = (FALLBACK_SSH_PORT, PRIMARY_SSH_PORT, UPCLOUD_TRIAL_SSH_PORT)
_ASSET_CACHE = {}
_ASSET_CACHE_LOCK = threading.Lock()



# ============ Per-user Storage & Authorization ============

def _read_json_file(path: str, default):
    try:
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception as e:
        logger.error(f"Read JSON error ({path}): {e}")
    return default


def _atomic_write_json(path: str, data) -> None:
    """Write JSON atomically with owner-only permissions."""
    tmp_path = f"{path}.tmp.{os.getpid()}.{_time.time_ns()}"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, path)
        os.chmod(path, 0o600)
    finally:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except Exception:
            pass


def load_vps_list(user_id: int) -> list:
    """Load only the VPS list belonging to one Telegram user."""
    data = _read_json_file(VPS_FILE, {})
    user_vps = data.get(str(user_id), []) if isinstance(data, dict) else []
    return user_vps if isinstance(user_vps, list) else []


def save_vps_list(user_id: int, vps_list: list):
    """Save one user's VPS list without touching another user's list."""
    try:
        data = _read_json_file(VPS_FILE, {})
        if not isinstance(data, dict):
            data = {}
        data[str(user_id)] = vps_list
        _atomic_write_json(VPS_FILE, data)
    except Exception as e:
        logger.error(f"Save VPS error: {e}")


def is_managed_windows_username(username: str) -> bool:
    """Return True only for the short unambiguous usernames generated here."""
    value = str(username or "").strip().upper()
    return bool(
        len(value) == WINDOWS_LOGIN_LENGTH
        and all(character in WINDOWS_LOGIN_ALPHABET for character in value)
    )


def generate_windows_login_user(existing=()) -> str:
    """Generate a readable six-character username with cryptographic randomness."""
    used = {str(item or "").strip().upper() for item in existing}
    for _ in range(128):
        candidate = secrets.choice(WINDOWS_LOGIN_LETTERS) + "".join(
            secrets.choice(WINDOWS_LOGIN_ALPHABET)
            for _ in range(WINDOWS_LOGIN_LENGTH - 1)
        )
        if candidate not in used:
            return candidate
    raise RuntimeError("Username Windows acak tidak dapat dibuat tanpa bentrok")


def ensure_windows_login_user(user_id: int, data: dict) -> str:
    """Persist one stable managed Windows username for this user's VPS record."""
    if str(data.get("os_type") or "") != "windows":
        return ""

    vps_list = load_vps_list(user_id)
    target_ip = str(data.get("vps_ip") or "")
    try:
        target_port = int(data.get("vps_port") or FALLBACK_SSH_PORT)
    except (TypeError, ValueError):
        target_port = FALLBACK_SSH_PORT
    exact = None
    fallback = None
    for item in vps_list:
        if str(item.get("vps_ip") or "") != target_ip:
            continue
        fallback = fallback or item
        try:
            item_port = int(item.get("vps_port") or FALLBACK_SSH_PORT)
        except (TypeError, ValueError):
            item_port = FALLBACK_SSH_PORT
        if item_port == target_port:
            exact = item
            break
    record = exact or fallback

    candidates = [
        data.get("windows_login_user"),
        record.get("windows_login_user") if record else "",
    ]
    # This safely adopts a manually-created managed account such as the current
    # 8GCRNS recovery user instead of replacing it on the next reinstall.
    if str(data.get("vps_pass") or "") == WINDOWS_INSTALL_PASSWORD:
        candidates.append(data.get("vps_user"))
    username = next(
        (
            str(candidate).strip().upper()
            for candidate in candidates
            if is_managed_windows_username(candidate)
        ),
        "",
    )
    if not username:
        username = generate_windows_login_user(
            item.get("windows_login_user") for item in vps_list
        )

    data["windows_login_user"] = username
    if record is not None and record.get("windows_login_user") != username:
        record["windows_login_user"] = username
        save_vps_list(user_id, vps_list)
    return username


def windows_job_login_user(job: dict) -> str:
    """Use the persisted random account, with safe fallback for legacy jobs."""
    username = str(job.get("windows_login_user") or "").strip().upper()
    return username if is_managed_windows_username(username) else WINDOWS_INSTALL_USER


def load_authorized_users() -> dict:
    """Return {telegram_id: metadata}; the owner is kept separately in .env."""
    raw = _read_json_file(AUTH_USERS_FILE, {})
    users = raw.get("users", {}) if isinstance(raw, dict) else {}
    if not isinstance(users, dict):
        return {}
    clean = {}
    for user_id, record in users.items():
        uid = str(user_id).strip()
        if not uid.isdigit() or not isinstance(record, dict):
            continue
        expires_at = record.get("expires_at")
        try:
            expires_at = int(expires_at) if expires_at not in (None, "", 0, "0") else None
        except (TypeError, ValueError):
            expires_at = None
        clean[uid] = {
            "name": str(record.get("name", "")).strip()[:40],
            "active": bool(record.get("active", True)),
            "added_at": str(record.get("added_at", "")),
            "added_by": str(record.get("added_by", "")),
            "expires_at": expires_at,
        }
    return clean


def save_authorized_users(users: dict) -> None:
    _atomic_write_json(AUTH_USERS_FILE, {"version": 2, "users": users})


def initialize_auth_storage() -> None:
    """Create secure auth storage and migrate legacy ALLOWED_USERS once."""
    if os.path.exists(AUTH_USERS_FILE):
        try:
            os.chmod(AUTH_USERS_FILE, 0o600)
        except OSError:
            pass
        return

    migrated = {}
    for user_id in LEGACY_ALLOWED_USERS:
        if user_id and user_id != OWNER_ID and user_id.isdigit():
            migrated[user_id] = {
                "name": "Migrated user",
                "active": True,
                "added_at": _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime()),
                "added_by": OWNER_ID,
                "expires_at": None,
            }
    save_authorized_users(migrated)


def is_owner(user_id: int) -> bool:
    return bool(OWNER_ID) and str(user_id) == OWNER_ID


def is_user_expired(record: dict, now: int = None) -> bool:
    expires_at = record.get("expires_at")
    if expires_at in (None, "", 0, "0"):
        return False
    try:
        current = int(_time.time()) if now is None else int(now)
        return int(expires_at) <= current
    except (TypeError, ValueError):
        return False


def user_record_has_access(record: dict, now: int = None) -> bool:
    return bool(record.get("active")) and not is_user_expired(record, now)


def format_expiry(record: dict, short: bool = False) -> str:
    expires_at = record.get("expires_at")
    if expires_at in (None, "", 0, "0"):
        return "Permanen" if not short else "∞"
    try:
        # Display in WIB (UTC+7); storage remains a timezone-neutral Unix timestamp.
        wib = _time.gmtime(int(expires_at) + 7 * 3600)
        return _time.strftime("%d-%m-%Y %H:%M WIB", wib) if not short else _time.strftime("%d/%m/%y", wib)
    except (TypeError, ValueError, OverflowError):
        return "Tidak valid"


def user_status(record: dict) -> str:
    if is_user_expired(record):
        return "⌛ Kedaluwarsa"
    if not record.get("active"):
        return "⛔ Nonaktif"
    return "✅ Aktif"


def is_authorized(user_id: int) -> bool:
    if is_owner(user_id):
        return True
    record = load_authorized_users().get(str(user_id))
    return bool(record and user_record_has_access(record))


def set_authorized_user(user_id: str, name: str, active: bool = True, expires_at=None) -> None:
    users = load_authorized_users()
    existing = users.get(user_id, {})
    users[user_id] = {
        "name": name.strip()[:40],
        "active": active,
        "added_at": existing.get("added_at") or _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime()),
        "added_by": existing.get("added_by") or OWNER_ID,
        "expires_at": int(expires_at) if expires_at not in (None, "", 0, "0") else None,
    }
    save_authorized_users(users)


def remove_authorized_user(user_id: str) -> bool:
    users = load_authorized_users()
    if user_id not in users:
        return False
    del users[user_id]
    save_authorized_users(users)
    return True


def count_user_vps(user_id: str) -> int:
    return len(load_vps_list(int(user_id)))


def parse_vps_detail(text: str) -> dict:
    """Parse ip:port@user:password"""
    text = text.strip()
    result = {"vps_ip": "", "vps_port": 22, "vps_user": "root", "vps_pass": ""}
    try:
        if "@" not in text:
            return None
        connection, login = text.split("@", 1)
        if ":" in connection:
            ip, port = connection.rsplit(":", 1)
            result["vps_ip"] = ip
            result["vps_port"] = int(port)
        else:
            result["vps_ip"] = connection
        if ":" in login:
            user, password = login.split(":", 1)
            result["vps_user"] = user
            if password.strip().upper() in {"KEY", "SSHKEY"}:
                result["vps_pass"] = ""
                result["auth_type"] = "bootstrap_key"
            else:
                result["vps_pass"] = password
                result["auth_type"] = "password"
        else:
            return None
        if not result["vps_ip"] or (
            not result["vps_pass"] and result.get("auth_type") != "bootstrap_key"
        ):
            return None
        return result
    except (ValueError, IndexError):
        return None



# ============ Menu Helpers ============

def get_vps_list_keyboard(user_id: int):
    """Build VPS list keyboard."""
    vps_list = load_vps_list(user_id)
    keyboard = []
    for i, vps in enumerate(vps_list):
        label = f"🖥 {vps['vps_ip']}:{vps['vps_port']}"
        keyboard.append([InlineKeyboardButton(label, callback_data=f"selvps_{i}")])
    keyboard.append([InlineKeyboardButton("➕ Tambah VPS Baru", callback_data="addvps")])
    keyboard.append([InlineKeyboardButton("📋 Reinstall Jobs", callback_data="jobs_list")])
    if is_owner(user_id):
        keyboard.append([InlineKeyboardButton("👥 Kelola User", callback_data="owner_users")])
    return InlineKeyboardMarkup(keyboard)


def get_action_keyboard():
    """Build action menu keyboard."""
    keyboard = [
        [InlineKeyboardButton("🔄 REINSTALL OS", callback_data="act_reinstall")],
        [
            InlineKeyboardButton("📊 Info", callback_data="act_info"),
            InlineKeyboardButton("🔄 Reboot", callback_data="act_reboot"),
        ],
        [
            InlineKeyboardButton("💻 SSH Command", callback_data="act_ssh"),
            InlineKeyboardButton("📡 Status", callback_data="act_status"),
        ],
        [
            InlineKeyboardButton("🔓 Open All Port", callback_data="act_openport"),
            InlineKeyboardButton("🔑 Edit Password", callback_data="act_editpass"),
        ],
        [
            InlineKeyboardButton("🔧 Edit Port", callback_data="act_editport"),
            InlineKeyboardButton("🗑 Hapus VPS", callback_data="act_delete"),
        ],
        [
            InlineKeyboardButton("◀️ Kembali", callback_data="act_back"),
        ],
    ]
    return InlineKeyboardMarkup(keyboard)


def get_vps_info_text(data: dict) -> str:
    """Build VPS info header."""
    return (
        "─────────────────────────────\n"
        f"  🖥️  VPS: {data['vps_ip']}:{data['vps_port']}\n"
        f"  👤  User: {data['vps_user']}\n"
        f"  🔑  Pass: {data['vps_pass']}\n"
        "─────────────────────────────"
    )


def get_wizard_port_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("22 (default)", callback_data="wiz_port_22"),
         InlineKeyboardButton("22022", callback_data="wiz_port_22022")],
        [InlineKeyboardButton("443 (UpCloud)", callback_data="wiz_port_443"),
         InlineKeyboardButton("2222", callback_data="wiz_port_2222")],
        [InlineKeyboardButton("✏️ Custom", callback_data="wiz_port_custom")],
        [InlineKeyboardButton("❌ Batal", callback_data="wiz_cancel")],
    ])

def get_wizard_auth_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔑 Gunakan Bootstrap Key", callback_data="wiz_auth_key")],
        [InlineKeyboardButton("❌ Batal", callback_data="wiz_cancel")],
    ])


def get_wizard_user_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("root", callback_data="wiz_user_root"),
         InlineKeyboardButton("ubuntu", callback_data="wiz_user_ubuntu")],
        [InlineKeyboardButton("admin", callback_data="wiz_user_admin"),
         InlineKeyboardButton("✏️ Ketik Manual", callback_data="wiz_user_custom")],
        [InlineKeyboardButton("❌ Batal", callback_data="wiz_cancel")],
    ])

def get_add_method_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🚀 Wizard Cepat (klik-klik)", callback_data="add_wizard")],
        [InlineKeyboardButton("📋 Format Lengkap", callback_data="add_format")],
        [InlineKeyboardButton("📂 Bulk Import", callback_data="add_bulk")],
        [InlineKeyboardButton("◀️ Kembali", callback_data="add_back")],
    ])

def get_bulk_example_text():
    return (
        "─────────────────────────────\n"
        "  📂 Bulk Import\n"
        "─────────────────────────────\n\n"
        "Kirim banyak VPS sekaligus, 1 baris 1 VPS:\n\n"
        "`104.207.93.92:22022@root:Pass123`\n"
        "`1.2.3.4:22@root:MyPass`\n"
        "`5.6.7.8@root:Pass` (port auto 22)\n\n"
        "Bot akan test & simpan yang valid. 🔍"
    )




# ============ Persistent Reinstall Jobs ============

RUNNING_JOB_STATES = {"connecting", "downloading", "launching", "monitoring"}
ACTIVE_JOB_STATES = {"queued", *RUNNING_JOB_STATES}
TERMINAL_JOB_STATES = {"completed", "failed", "timeout"}
JOB_STATUS_LABELS = {
    "queued": "⏳ Menunggu antrean",
    "connecting": "🔌 Menghubungkan SSH",
    "downloading": "⬇️ Menyiapkan installer",
    "launching": "🚀 Menjalankan installer",
    "monitoring": "⚙️ Memasang dan memverifikasi",
    "completed": "✅ Selesai",
    "failed": "❌ Gagal",
    "timeout": "⚠️ Timeout",
}

JOB_STATUS_ICONS = {
    "queued": "⏳",
    "connecting": "🔌",
    "downloading": "⬇️",
    "launching": "🚀",
    "monitoring": "⚙️",
    "completed": "✅",
    "failed": "❌",
    "timeout": "⚠️",
}

JOB_STAGE_NUMBERS = {
    "queued": 0,
    "connecting": 1,
    "downloading": 2,
    "launching": 3,
    "monitoring": 4,
    "completed": 5,
}


def load_reinstall_jobs() -> dict:
    raw = _read_json_file(JOBS_FILE, {})
    jobs = raw.get("jobs", {}) if isinstance(raw, dict) else {}
    return jobs if isinstance(jobs, dict) else {}


def save_reinstall_jobs(jobs: dict) -> None:
    _atomic_write_json(JOBS_FILE, {"version": 1, "jobs": jobs})


def initialize_jobs_storage() -> None:
    if not os.path.exists(JOBS_FILE):
        save_reinstall_jobs({})
    else:
        try:
            os.chmod(JOBS_FILE, 0o600)
        except OSError:
            pass


def prune_reinstall_jobs(jobs: dict, keep_terminal: int = 100) -> dict:
    active = {job_id: job for job_id, job in jobs.items() if job.get("status") in ACTIVE_JOB_STATES}
    terminal = [
        (job_id, job) for job_id, job in jobs.items()
        if job.get("status") not in ACTIVE_JOB_STATES
    ]
    terminal.sort(key=lambda item: int(item[1].get("updated_at", 0)), reverse=True)
    active.update(dict(terminal[:keep_terminal]))
    return active


def create_reinstall_job(user_id: int, chat_id: int, message_id: int, data: dict) -> dict:
    jobs = prune_reinstall_jobs(load_reinstall_jobs())
    now = int(_time.time())
    job_id = "J" + _time.strftime("%y%m%d-%H%M%S", _time.gmtime(now)) + "-" + uuid.uuid4().hex[:6]
    windows_login_user = ensure_windows_login_user(user_id, data)
    job = {
        "job_id": job_id,
        "user_id": str(user_id),
        "chat_id": int(chat_id),
        "message_id": int(message_id),
        "vps_ip": str(data["vps_ip"]),
        "vps_port": int(data["vps_port"]),
        "vps_user": str(data.get("vps_user", "root")),
        "os_name": str(data["os_name"]),
        "os_type": str(data["os_type"]),
        "os_cmd": str(data["os_cmd"]),
        "os_engine": str(data.get("os_engine", "")),
        "lang": str(data.get("lang", "")),
        "windows_login_user": windows_login_user,
        "status": "queued",
        "progress": 0,
        "offline_seen": False,
        "created_at": now,
        "started_at": 0,
        "updated_at": now,
        "completed_at": 0,
        "target_online_since": 0,
        "preflight_verified": False,
        "launch_attempted": False,
        "installer_launched": False,
        "verification": "",
        "error": "",
    }
    jobs[job_id] = job
    save_reinstall_jobs(jobs)
    return job


def get_reinstall_job(job_id: str):
    return load_reinstall_jobs().get(job_id)


def update_reinstall_job(job_id: str, **fields):
    jobs = load_reinstall_jobs()
    job = jobs.get(job_id)
    if not job:
        return None
    job.update(fields)
    job["updated_at"] = int(_time.time())
    jobs[job_id] = job
    save_reinstall_jobs(jobs)
    return job


def get_user_reinstall_jobs(user_id: int, limit: int = 15) -> list:
    jobs = [
        job for job in load_reinstall_jobs().values()
        if str(job.get("user_id")) == str(user_id)
    ]
    jobs.sort(key=lambda job: int(job.get("created_at", 0)), reverse=True)
    return jobs[:limit]


def active_reinstall_jobs(user_id=None) -> list:
    jobs = [job for job in load_reinstall_jobs().values() if job.get("status") in ACTIVE_JOB_STATES]
    if user_id is not None:
        jobs = [job for job in jobs if str(job.get("user_id")) == str(user_id)]
    return jobs


def running_reinstall_jobs(user_id=None) -> list:
    jobs = [
        job for job in load_reinstall_jobs().values()
        if job.get("status") in RUNNING_JOB_STATES
    ]
    if user_id is not None:
        jobs = [job for job in jobs if str(job.get("user_id")) == str(user_id)]
    return jobs


def queued_reinstall_jobs(user_id=None) -> list:
    jobs = [
        job for job in load_reinstall_jobs().values()
        if job.get("status") == "queued"
    ]
    if user_id is not None:
        jobs = [job for job in jobs if str(job.get("user_id")) == str(user_id)]
    jobs.sort(key=lambda job: int(job.get("created_at", 0)))
    return jobs


def get_queue_position(job_id: str) -> int:
    for position, job in enumerate(queued_reinstall_jobs(), start=1):
        if job.get("job_id") == job_id:
            return position
    return 0


def find_active_job_for_vps(vps_ip: str):
    for job in active_reinstall_jobs():
        if job.get("vps_ip") == vps_ip:
            return job
    return None


def find_job_vps_credentials(job: dict):
    """Recover credentials from that user's isolated VPS bucket; never persist them in jobs."""
    candidates = load_vps_list(int(job["user_id"]))
    exact = None
    fallback = None
    for vps in candidates:
        if vps.get("vps_ip") != job.get("vps_ip"):
            continue
        fallback = fallback or vps
        if int(vps.get("vps_port", 22)) == int(job.get("vps_port", 22)):
            exact = vps
            break
    credentials = exact or fallback
    if not credentials:
        return None
    data = dict(credentials)
    for key in (
        "os_name", "os_type", "os_cmd", "os_engine", "lang", "windows_login_user"
    ):
        data[key] = job.get(key, "")
    return data


def is_latest_job_for_vps(job: dict) -> bool:
    """Only the newest job may expose current credentials for this VPS."""
    same_vps = [
        item for item in load_reinstall_jobs().values()
        if str(item.get("user_id")) == str(job.get("user_id"))
        and item.get("vps_ip") == job.get("vps_ip")
    ]
    if not same_vps:
        return False
    _, newest = max(
        enumerate(same_vps),
        key=lambda pair: (int(pair[1].get("created_at", 0)), pair[0]),
    )
    return newest.get("job_id") == job.get("job_id")


def job_access_available(job: dict) -> bool:
    return bool(
        job.get("status") == "completed"
        and is_latest_job_for_vps(job)
        and find_job_vps_credentials(job)
    )


def get_job_access_text(job: dict) -> str:
    """Render current verified access without ever persisting a password in Jobs."""
    credentials = find_job_vps_credentials(job)
    if not credentials:
        return "❌ Detail akses tidak ditemukan pada data VPS milik Anda."

    ip = str(job.get("vps_ip", "-"))
    username = (
        windows_job_login_user(job)
        if job.get("os_type") == "windows"
        else str(credentials.get("vps_user") or LINUX_INSTALL_USER)
    )
    password = str(credentials.get("vps_pass", "-"))
    verified_port = int(
        job.get("verified_ssh_port")
        or credentials.get("vps_port")
        or FALLBACK_SSH_PORT
    )
    alternate_port = (
        PRIMARY_SSH_PORT if verified_port == FALLBACK_SSH_PORT else FALLBACK_SSH_PORT
    )
    lines = [
        "─────────────────────────────",
        "  🔐  Akses VPS Terverifikasi",
        "─────────────────────────────",
        "",
        "  ⚠️ Jangan bagikan pesan ini.",
        "",
        f"  IP VPS: {ip}",
        "",
        f"  SSH terverifikasi (port {verified_port}):",
        f"  ssh -p {verified_port} {username}@{ip}",
        "",
        f"  Alternatif jika provider mengizinkan: port {alternate_port}",
    ]
    if job.get("os_type") == "windows":
        lines.extend([
            "",
            "  RDP:",
            f"  {ip}:3389",
        ])
    lines.extend([
        "",
        f"  Username: {username}",
        f"  Password: {password}",
    ])
    if job.get("os_type") == "linux":
        lines.append("  curl: READY")
    lines.extend(["", "─────────────────────────────"])
    return "\n".join(lines)


def format_job_time(timestamp: int) -> str:
    if not timestamp:
        return "-"
    return _time.strftime("%d-%m-%Y %H:%M WIB", _time.gmtime(int(timestamp) + 7 * 3600))


def get_jobs_text(user_id: int) -> str:
    jobs = get_user_reinstall_jobs(user_id)
    running = len(running_reinstall_jobs(user_id))
    queued = len(queued_reinstall_jobs(user_id))
    history = sum(1 for job in jobs if job.get("status") in TERMINAL_JOB_STATES)
    lines = [
        "─────────────────────────────",
        "  📋  Reinstall Jobs",
        "─────────────────────────────",
        "",
        f"  Aktif   : {running}",
        f"  Antrean : {queued}",
        f"  Riwayat : {history}",
        "",
    ]
    if jobs:
        lines.append("  Pilih job untuk melihat detail.")
    else:
        lines.append("  Belum ada job reinstall.")
    lines.extend(["", "─────────────────────────────"])
    return "\n".join(lines)


def get_jobs_keyboard(user_id: int) -> InlineKeyboardMarkup:
    keyboard = []
    for job in get_user_reinstall_jobs(user_id, limit=10):
        state = job.get("status", "")
        icon = JOB_STATUS_ICONS.get(state, "•")
        os_name = str(job.get("os_name", "OS"))
        ip = str(job.get("vps_ip", "-"))
        if state == "queued":
            label = f"{icon} #{get_queue_position(job['job_id'])} · {os_name} · {ip}"
        elif state in RUNNING_JOB_STATES:
            stage = JOB_STAGE_NUMBERS.get(state, 0)
            label = f"{icon} {stage}/5 · {os_name} · {ip}"
        else:
            label = f"{icon} {os_name} · {ip}"
        keyboard.append([InlineKeyboardButton(label[:60], callback_data=f"jobs_detail_{job['job_id']}")])
    keyboard.extend([
        [InlineKeyboardButton("🔄 Refresh", callback_data="jobs_list")],
        [InlineKeyboardButton("✖️ Tutup", callback_data="jobs_close")],
    ])
    return InlineKeyboardMarkup(keyboard)


def get_job_detail_text(job: dict) -> str:
    state = job.get("status", "")
    status = JOB_STATUS_LABELS.get(state, state or "?")
    stage = JOB_STAGE_NUMBERS.get(state)
    started = int(job.get("started_at") or 0)
    completed = int(job.get("completed_at") or 0)
    end_time = completed or int(_time.time())
    duration = int((end_time - started) / 60) if started and end_time >= started else 0

    lines = [
        "─────────────────────────────",
        "  📋  Detail Reinstall Job",
        "─────────────────────────────",
        "",
        "  🎯 TARGET",
        f"  Job ID : {job.get('job_id')}",
        f"  VPS    : {job.get('vps_ip')}:{job.get('vps_port')}",
        f"  OS     : {job.get('os_name')}",
        f"  Status : {status}",
    ]
    if stage is not None:
        lines.append(f"  Tahap  : {stage} dari 5")
    if state == "queued":
        lines.append(f"  Antrean: #{get_queue_position(job['job_id']) or '-'}")

    lines.extend([
        "",
        "  ⏱ WAKTU",
        f"  Dibuat : {format_job_time(job.get('created_at', 0))}",
        f"  Mulai  : {format_job_time(started)}",
        f"  Update : {format_job_time(job.get('updated_at', 0))}",
    ])
    if completed:
        lines.append(f"  Selesai: {format_job_time(completed)}")
    if started:
        lines.append(f"  Durasi : {duration} menit")

    lines.extend(["", "  🔍 VERIFIKASI"])
    if state == "completed":
        detected = str(job.get("verification") or job.get("os_name") or "-")[:200]
        lines.append(f"  OS terdeteksi       : {detected}")
        verified_port = int(job.get("verified_ssh_port") or job.get("vps_port") or FALLBACK_SSH_PORT)
        alternate_port = (
            PRIMARY_SSH_PORT if verified_port == FALLBACK_SSH_PORT else FALLBACK_SSH_PORT
        )
        lines.extend([
            f"  SSH {verified_port:<14}: READY",
            f"  SSH {alternate_port:<14}: OPTIONAL",
        ])
        if job.get("os_type") == "linux":
            lines.extend([
                "  Login root         : READY",
                "  curl               : READY",
                "  Disk root          : MAXIMUM",
            ])
        else:
            final_username = windows_job_login_user(job)
            administrator_state = (
                "DISABLED" if final_username != WINDOWS_INSTALL_USER else "LEGACY"
            )
            lines.extend([
                f"  Login {final_username}: READY",
                f"  Administrator      : {administrator_state}",
                "  Password final     : READY",
                "  Branding ITIL      : READY",
                "  RDP 3389           : READY",
                "  Disk C             : MAXIMUM",
            ])
            if _windows_requires_chrome(job.get("os_name", "")):
                lines.append("  Google Chrome      : READY")
        lines.append("  Final Check         : VERIFIED")
        if job_access_available(job):
            lines.extend(["", "  🔐 Detail akses tersedia melalui tombol di bawah."])
        else:
            lines.extend(["", "  🔒 Akses hanya tersedia pada job terbaru untuk VPS ini."])
    elif state in ACTIVE_JOB_STATES:
        lines.append("  Menunggu pemeriksaan final otomatis.")
    else:
        lines.append("  Instalasi belum berhasil diverifikasi.")

    if job.get("error"):
        lines.extend([
            "",
            "  ⚠️ PESAN",
            f"  {str(job['error'])[:500]}",
            "",
            "  Periksa VPS melalui console/VNC bila diperlukan.",
            "  Data VPS tetap tersimpan dan installer tidak dibatalkan.",
        ])
    lines.extend(["", "─────────────────────────────"])
    return "\n".join(lines)


def get_job_detail_keyboard(job: dict) -> InlineKeyboardMarkup:
    keyboard = []
    if job_access_available(job):
        keyboard.append([
            InlineKeyboardButton(
                "🔐 Tampilkan Detail Akses",
                callback_data=f"jobs_access_confirm_{job['job_id']}",
            )
        ])
    keyboard.extend([
        [InlineKeyboardButton("🔄 Refresh", callback_data=f"jobs_detail_{job['job_id']}")],
        [InlineKeyboardButton("◀️ Daftar Jobs", callback_data="jobs_list")],
        [InlineKeyboardButton("✖️ Tutup", callback_data="jobs_close")],
    ])
    return InlineKeyboardMarkup(keyboard)


def get_job_access_confirm_keyboard(job: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(
            "🔓 Tampilkan Akses",
            callback_data=f"jobs_access_show_{job['job_id']}",
        )],
        [InlineKeyboardButton("◀️ Batal", callback_data=f"jobs_detail_{job['job_id']}")],
    ])


def get_job_access_keyboard(job: dict) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🙈 Sembunyikan Akses", callback_data=f"jobs_detail_{job['job_id']}")],
        [InlineKeyboardButton("◀️ Daftar Jobs", callback_data="jobs_list")],
        [InlineKeyboardButton("✖️ Tutup", callback_data="jobs_close")],
    ])


async def safe_edit_query(query, text: str, reply_markup=None) -> None:
    try:
        await query.edit_message_text(text, reply_markup=reply_markup)
    except Exception as exc:
        if "Message is not modified" not in str(exc):
            logger.warning("Could not refresh jobs message: %s", exc)


async def jobs_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    await update.effective_message.reply_text(
        get_jobs_text(user_id),
        reply_markup=get_jobs_keyboard(user_id),
    )


async def handle_jobs_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    user_id = update.effective_user.id
    action = query.data

    if action == "jobs_close":
        await safe_edit_query(query, "Daftar reinstall jobs ditutup. Gunakan /jobs untuk membukanya lagi.")
        return

    if action == "jobs_home":
        await safe_edit_query(
            query,
            "─────────────────────────────\n"
            "  🖥️  Reinstall OS Bot\n"
            "─────────────────────────────\n\n"
            "  Pilih VPS atau tambah baru:",
            get_vps_list_keyboard(user_id),
        )
        return

    if action == "jobs_list":
        await safe_edit_query(query, get_jobs_text(user_id), get_jobs_keyboard(user_id))
        return

    if action.startswith("jobs_access_confirm_"):
        job_id = action[len("jobs_access_confirm_"):]
        job = get_reinstall_job(job_id)
        if not job or str(job.get("user_id")) != str(user_id):
            await safe_edit_query(query, "❌ Job tidak ditemukan atau bukan milik Anda.", get_jobs_keyboard(user_id))
            return
        if not job_access_available(job):
            await safe_edit_query(
                query,
                "❌ Detail akses hanya tersedia untuk job terbaru yang sudah terverifikasi.",
                get_job_detail_keyboard(job),
            )
            return
        await safe_edit_query(
            query,
            "─────────────────────────────\n"
            "  ⚠️  Konfirmasi Detail Akses\n"
            "─────────────────────────────\n\n"
            "  Pesan berikut berisi username dan password VPS.\n\n"
            "  Pastikan Anda berada di chat pribadi dan tidak sedang membagikan layar.\n\n"
            "─────────────────────────────",
            get_job_access_confirm_keyboard(job),
        )
        return

    if action.startswith("jobs_access_show_"):
        job_id = action[len("jobs_access_show_"):]
        job = get_reinstall_job(job_id)
        if not job or str(job.get("user_id")) != str(user_id):
            await safe_edit_query(query, "❌ Job tidak ditemukan atau bukan milik Anda.", get_jobs_keyboard(user_id))
            return
        if not job_access_available(job):
            await safe_edit_query(
                query,
                "❌ Detail akses tidak lagi tersedia. Periksa job terbaru VPS ini.",
                get_jobs_keyboard(user_id),
            )
            return
        await safe_edit_query(query, get_job_access_text(job), get_job_access_keyboard(job))
        return

    if action.startswith("jobs_detail_"):
        job_id = action[len("jobs_detail_"):]
        job = get_reinstall_job(job_id)
        # Ownership is verified server-side, not only hidden in the UI.
        if not job or str(job.get("user_id")) != str(user_id):
            await safe_edit_query(query, "❌ Job tidak ditemukan atau bukan milik Anda.", get_jobs_keyboard(user_id))
            return
        await safe_edit_query(query, get_job_detail_text(job), get_job_detail_keyboard(job))


GLOBAL_NAVIGATION_PATTERN = r"^(selvps_|addvps$|add_|act_|cat_|os_|lang_|owner_)"


async def handle_global_navigation(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Let important inline buttons re-enter/reset a stale conversation safely."""
    query = update.callback_query
    action = query.data or ""

    if action.startswith("owner_"):
        return await owner_callback(update, context)
    if action.startswith(("selvps_", "addvps", "add_")):
        return await select_vps(update, context)

    # Action/OS buttons from an old message need a selected VPS. After a bot
    # restart user_data can be empty, so show the VPS list instead of ignoring it.
    if not context.user_data.get("vps_ip"):
        await query.answer("Sesi lama dimuat ulang. Silakan pilih VPS.", show_alert=False)
        await safe_edit_query(
            query,
            "─────────────────────────────\n"
            "  🖥️  Reinstall OS Bot\n"
            "─────────────────────────────\n\n"
            "  Pilih VPS untuk melanjutkan:",
            get_vps_list_keyboard(update.effective_user.id),
        )
        return SELECT_VPS_ACTION

    if action.startswith("act_"):
        return await handle_action(update, context)
    if action.startswith("cat_"):
        return await select_os_category(update, context)
    if action.startswith("os_"):
        return await select_os(update, context)
    if action.startswith("lang_"):
        return await select_lang(update, context)
    return SELECT_VPS_ACTION


async def handle_stale_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Never leave a click spinning silently when its old conversation has ended."""
    query = update.callback_query
    if (query.data or "").startswith("confirm_"):
        text = "Konfirmasi ini sudah kedaluwarsa. Pilih Reinstall lagi dari menu VPS."
    else:
        text = "Tombol lama sudah kedaluwarsa. Pilih VPS atau buka /start."
    await query.answer(text, show_alert=True)


# ============ Owner User Management UI ============

def get_owner_users_text() -> str:
    users = load_authorized_users()
    accessible = sum(1 for record in users.values() if user_record_has_access(record))
    expired = sum(1 for record in users.values() if is_user_expired(record))
    lines = [
        "─────────────────────────────",
        "  👥  Kelola User",
        "─────────────────────────────",
        "",
        "  👑 Owner: aktif permanen",
        f"  👤 User: {len(users)} total / {accessible} dapat akses",
        f"  ⌛ Kedaluwarsa: {expired}",
        "",
    ]
    if users:
        lines.append("  Tekan nama user untuk detail/perpanjang.")
        lines.append("  Tombol ⏯ mengubah status aktif/nonaktif.")
    else:
        lines.append("  Belum ada user tambahan.")
    lines.extend(["", "─────────────────────────────"])
    return "\n".join(lines)


def get_owner_users_keyboard() -> InlineKeyboardMarkup:
    users = load_authorized_users()
    keyboard = []
    for user_id, record in sorted(users.items(), key=lambda item: int(item[0])):
        icon = "⌛" if is_user_expired(record) else "✅" if record.get("active") else "⛔"
        name = record.get("name") or "User"
        expiry = format_expiry(record, short=True)
        label = f"{icon} {name[:12]} · {expiry}"
        keyboard.append([
            InlineKeyboardButton(label, callback_data=f"owner_detail_{user_id}"),
            InlineKeyboardButton("⏯", callback_data=f"owner_toggle_{user_id}"),
            InlineKeyboardButton("🗑", callback_data=f"owner_delete_{user_id}"),
        ])
    keyboard.extend([
        [InlineKeyboardButton("➕ Tambah User", callback_data="owner_add")],
        [InlineKeyboardButton("◀️ Kembali", callback_data="owner_back")],
    ])
    return InlineKeyboardMarkup(keyboard)


def get_expiry_selection_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("1 Hari", callback_data="owner_expiry_1"),
            InlineKeyboardButton("7 Hari", callback_data="owner_expiry_7"),
        ],
        [
            InlineKeyboardButton("30 Hari", callback_data="owner_expiry_30"),
            InlineKeyboardButton("♾ Permanen", callback_data="owner_expiry_perm"),
        ],
        [InlineKeyboardButton("✏️ Manual (hari)", callback_data="owner_expiry_custom")],
        [InlineKeyboardButton("◀️ Batal", callback_data="owner_users")],
    ])


def get_owner_user_detail_keyboard(user_id: str, record: dict) -> InlineKeyboardMarkup:
    toggle_label = "⛔ Nonaktifkan" if record.get("active") else "✅ Aktifkan"
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("+1 Hari", callback_data=f"owner_extend_1_{user_id}"),
            InlineKeyboardButton("+7 Hari", callback_data=f"owner_extend_7_{user_id}"),
            InlineKeyboardButton("+30 Hari", callback_data=f"owner_extend_30_{user_id}"),
        ],
        [InlineKeyboardButton("✏️ Tambah Hari Manual", callback_data=f"owner_extend_custom_{user_id}")],
        [InlineKeyboardButton("♾ Jadikan Permanen", callback_data=f"owner_permanent_{user_id}")],
        [InlineKeyboardButton(toggle_label, callback_data=f"owner_toggle_{user_id}")],
        [InlineKeyboardButton("🗑 Cabut Akses", callback_data=f"owner_delete_{user_id}")],
        [InlineKeyboardButton("◀️ Daftar User", callback_data="owner_users")],
    ])




async def access_guard(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Block every update from unauthorized users before any handler runs."""
    user = update.effective_user
    if user and is_authorized(user.id):
        return

    user_id = str(user.id) if user else "tidak diketahui"
    if update.callback_query:
        try:
            await update.callback_query.answer(
                "Akses bot tidak tersedia atau sudah dicabut.",
                show_alert=True,
            )
        except Exception:
            pass
    elif update.effective_message:
        await update.effective_message.reply_text(
            "─────────────────────────────\n"
            "  ⛔  Akses Ditolak\n"
            "─────────────────────────────\n\n"
            f"  Telegram ID Anda: `{user_id}`\n\n"
            "  Kirim ID ini kepada owner bot agar ditambahkan.\n"
            "─────────────────────────────",
            parse_mode="Markdown",
        )
    raise ApplicationHandlerStop


async def owner_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Owner-only inline user management."""
    query = update.callback_query
    user_id = update.effective_user.id
    if not is_owner(user_id):
        await query.answer("Fitur ini hanya untuk owner.", show_alert=True)
        return SELECT_VPS_ACTION

    await query.answer()
    action = query.data

    if action in ("owner_users", "owner_list"):
        context.user_data.pop("pending_auth_user", None)
        context.user_data.pop("pending_custom_expiry", None)
        await query.edit_message_text(
            get_owner_users_text(),
            reply_markup=get_owner_users_keyboard(),
        )
        return SELECT_VPS_ACTION

    if action == "owner_add":
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  ➕  Tambah User\n"
            "─────────────────────────────\n\n"
            "  Kirim Telegram User ID. Nama bersifat opsional.\n\n"
            "  Format:\n"
            "  `123456789 Nama User`\n\n"
            "  User ID bisa didapat dari @userinfobot.\n"
            "─────────────────────────────",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("◀️ Batal", callback_data="owner_users")
            ]]),
        )
        return OWNER_ADD_USER

    if action == "owner_expiry_custom":
        pending = context.user_data.get("pending_auth_user")
        if not pending:
            await query.edit_message_text(
                "Sesi tambah user sudah berakhir. Silakan mulai kembali.",
                reply_markup=get_owner_users_keyboard(),
            )
            return SELECT_VPS_ACTION
        context.user_data["pending_custom_expiry"] = {"mode": "add"}
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  ✏️  Masa Berlaku Manual\n"
            "─────────────────────────────\n\n"
            f"  User: {pending['name']}\n"
            f"  Telegram ID: {pending['user_id']}\n\n"
            "  Kirim jumlah hari antara 1–3650.\n"
            "  Contoh: `14`, `45`, atau `365`\n"
            "─────────────────────────────",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("◀️ Batal", callback_data="owner_users")
            ]]),
        )
        return OWNER_CUSTOM_EXPIRY

    if action.startswith("owner_expiry_"):
        pending = context.user_data.get("pending_auth_user")
        if not pending:
            await query.edit_message_text(
                "Sesi tambah user sudah berakhir. Silakan mulai kembali.",
                reply_markup=get_owner_users_keyboard(),
            )
            return SELECT_VPS_ACTION
        duration = action.split("owner_expiry_", 1)[1]
        if duration not in ("1", "7", "30", "perm"):
            await query.edit_message_text(
                "Pilihan masa berlaku tidak valid. Silakan ulangi.",
                reply_markup=get_expiry_selection_keyboard(),
            )
            return OWNER_SELECT_EXPIRY
        expires_at = None if duration == "perm" else int(_time.time()) + int(duration) * 86400
        set_authorized_user(
            pending["user_id"], pending["name"], active=True, expires_at=expires_at
        )
        context.user_data.pop("pending_auth_user", None)
        context.user_data.pop("pending_custom_expiry", None)
        record = load_authorized_users()[pending["user_id"]]
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  ✅  User Ditambahkan\n"
            "─────────────────────────────\n\n"
            f"  Nama: {pending['name']}\n"
            f"  Telegram ID: {pending['user_id']}\n"
            f"  Berlaku sampai: {format_expiry(record)}\n"
            "  Status: aktif\n\n"
            "  User dapat mengirim /start dan menambahkan VPS\n"
            "  miliknya sendiri.\n"
            "─────────────────────────────",
            reply_markup=get_owner_users_keyboard(),
        )
        return SELECT_VPS_ACTION

    if action.startswith("owner_detail_"):
        context.user_data.pop("pending_custom_expiry", None)
        target_id = action.split("owner_detail_", 1)[1]
        record = load_authorized_users().get(target_id)
        if not record:
            await query.edit_message_text("User tidak ditemukan.", reply_markup=get_owner_users_keyboard())
            return SELECT_VPS_ACTION
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  👤  Detail User\n"
            "─────────────────────────────\n\n"
            f"  Nama: {record.get('name') or 'User'}\n"
            f"  Telegram ID: {target_id}\n"
            f"  Status: {user_status(record)}\n"
            f"  Berlaku sampai: {format_expiry(record)}\n"
            f"  VPS tersimpan: {count_user_vps(target_id)}\n\n"
            "  User kedaluwarsa otomatis ditolak oleh semua fitur.\n"
            "─────────────────────────────",
            reply_markup=get_owner_user_detail_keyboard(target_id, record),
        )
        return SELECT_VPS_ACTION

    if action.startswith("owner_extend_custom_"):
        target_id = action.split("owner_extend_custom_", 1)[1]
        record = load_authorized_users().get(target_id)
        if not record:
            await query.edit_message_text("User tidak ditemukan.", reply_markup=get_owner_users_keyboard())
            return SELECT_VPS_ACTION
        context.user_data["pending_custom_expiry"] = {
            "mode": "extend",
            "user_id": target_id,
        }
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  ✏️  Perpanjangan Manual\n"
            "─────────────────────────────\n\n"
            f"  User: {record.get('name') or target_id}\n"
            f"  Berlaku sampai: {format_expiry(record)}\n\n"
            "  Kirim tambahan hari antara 1–3650.\n"
            "  Contoh: `14`, `45`, atau `365`\n"
            "─────────────────────────────",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("◀️ Batal", callback_data=f"owner_detail_{target_id}")
            ]]),
        )
        return OWNER_CUSTOM_EXPIRY

    if action.startswith("owner_extend_"):
        match = re.fullmatch(r"owner_extend_(1|7|30)_([0-9]+)", action)
        if not match:
            return SELECT_VPS_ACTION
        days, target_id = int(match.group(1)), match.group(2)
        users = load_authorized_users()
        record = users.get(target_id)
        if not record:
            await query.edit_message_text("User tidak ditemukan.", reply_markup=get_owner_users_keyboard())
            return SELECT_VPS_ACTION
        current_expiry = record.get("expires_at")
        base = max(int(_time.time()), int(current_expiry or 0))
        record["expires_at"] = base + days * 86400
        record["active"] = True
        users[target_id] = record
        save_authorized_users(users)
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  ✅  Masa Berlaku Diperpanjang\n"
            "─────────────────────────────\n\n"
            f"  User: {record.get('name') or target_id}\n"
            f"  Berlaku sampai: {format_expiry(record)}\n"
            "  Status: aktif\n"
            "─────────────────────────────",
            reply_markup=get_owner_user_detail_keyboard(target_id, record),
        )
        return SELECT_VPS_ACTION

    if action.startswith("owner_permanent_"):
        target_id = action.split("owner_permanent_", 1)[1]
        users = load_authorized_users()
        record = users.get(target_id)
        if not record:
            await query.edit_message_text("User tidak ditemukan.", reply_markup=get_owner_users_keyboard())
            return SELECT_VPS_ACTION
        record["expires_at"] = None
        record["active"] = True
        users[target_id] = record
        save_authorized_users(users)
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  ✅  Akses Dijadikan Permanen\n"
            "─────────────────────────────\n\n"
            f"  User: {record.get('name') or target_id}\n"
            "  Berlaku sampai: Permanen\n"
            "  Status: aktif\n"
            "─────────────────────────────",
            reply_markup=get_owner_user_detail_keyboard(target_id, record),
        )
        return SELECT_VPS_ACTION

    if action == "owner_back":
        context.user_data.pop("pending_auth_user", None)
        context.user_data.pop("pending_custom_expiry", None)
        vps_list = load_vps_list(user_id)
        status = "Pilih VPS atau tambah baru:" if vps_list else "Belum ada VPS. Tambahkan VPS baru:"
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  🖥️  Reinstall OS Bot\n"
            "─────────────────────────────\n\n"
            f"  {status}\n",
            reply_markup=get_vps_list_keyboard(user_id),
        )
        return SELECT_VPS_ACTION

    if action.startswith("owner_toggle_"):
        target_id = action.split("owner_toggle_", 1)[1]
        users = load_authorized_users()
        record = users.get(target_id)
        if not record:
            await query.edit_message_text(
                "User tidak ditemukan atau sudah dihapus.",
                reply_markup=get_owner_users_keyboard(),
            )
        else:
            record["active"] = not bool(record.get("active"))
            users[target_id] = record
            save_authorized_users(users)
            await query.edit_message_text(
                "─────────────────────────────\n"
                "  👤  Status User Diubah\n"
                "─────────────────────────────\n\n"
                f"  User: {record.get('name') or target_id}\n"
                f"  Status: {user_status(record)}\n"
                f"  Berlaku sampai: {format_expiry(record)}\n"
                "─────────────────────────────",
                reply_markup=get_owner_user_detail_keyboard(target_id, record),
            )
        return SELECT_VPS_ACTION

    if action.startswith("owner_deleteyes_"):
        target_id = action.split("owner_deleteyes_", 1)[1]
        remove_authorized_user(target_id)
        await query.edit_message_text(
            get_owner_users_text(),
            reply_markup=get_owner_users_keyboard(),
        )
        return SELECT_VPS_ACTION

    if action.startswith("owner_delete_"):
        target_id = action.split("owner_delete_", 1)[1]
        record = load_authorized_users().get(target_id)
        if not record:
            await query.edit_message_text(
                "User tidak ditemukan.",
                reply_markup=get_owner_users_keyboard(),
            )
            return SELECT_VPS_ACTION
        name = record.get("name") or "User"
        vps_count = count_user_vps(target_id)
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  🗑  Cabut Akses User?\n"
            "─────────────────────────────\n\n"
            f"  Nama: {name}\n"
            f"  Telegram ID: {target_id}\n"
            f"  VPS tersimpan: {vps_count}\n\n"
            "  Akses akan dicabut, tetapi data VPS user tidak\n"
            "  dihapus dan bisa digunakan lagi bila ditambahkan.\n"
            "─────────────────────────────",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("🗑 Ya, Cabut Akses", callback_data=f"owner_deleteyes_{target_id}")],
                [InlineKeyboardButton("◀️ Batal", callback_data="owner_users")],
            ]),
        )
        return SELECT_VPS_ACTION

    return SELECT_VPS_ACTION


async def owner_add_user_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Validate a new user, then ask the owner to choose an expiry."""
    if not is_owner(update.effective_user.id):
        await update.message.reply_text("Fitur ini hanya untuk owner.")
        return ConversationHandler.END

    raw = update.message.text.strip()
    parts = raw.split(maxsplit=1)
    target_id = parts[0] if parts else ""
    name = parts[1].strip() if len(parts) > 1 else "User"
    name = re.sub(r"[\r\n\t]+", " ", name)[:40]

    if not target_id.isdigit() or not 1 <= len(target_id) <= 20 or int(target_id) <= 0:
        await update.message.reply_text(
            "❌ Telegram User ID tidak valid.\n\n"
            "Contoh: `123456789 Nama User`\n"
            "Kirim ulang atau tekan /start untuk batal.",
            parse_mode="Markdown",
        )
        return OWNER_ADD_USER

    if target_id == OWNER_ID:
        await update.message.reply_text(
            "ℹ️ ID tersebut adalah owner dan memiliki akses permanen.",
            reply_markup=get_owner_users_keyboard(),
        )
        return SELECT_VPS_ACTION

    context.user_data["pending_auth_user"] = {
        "user_id": target_id,
        "name": name or "User",
    }
    await update.message.reply_text(
        "─────────────────────────────\n"
        "  ⏳  Pilih Masa Berlaku\n"
        "─────────────────────────────\n\n"
        f"  Nama: {name or 'User'}\n"
        f"  Telegram ID: {target_id}\n\n"
        "  Setelah waktu habis, seluruh tombol, pesan, dan\n"
        "  command user akan otomatis ditolak.\n"
        "─────────────────────────────",
        reply_markup=get_expiry_selection_keyboard(),
    )
    return OWNER_SELECT_EXPIRY


async def owner_custom_expiry_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Apply a custom 1-3650 day validity or extension selected by the owner."""
    if not is_owner(update.effective_user.id):
        await update.message.reply_text("Fitur ini hanya untuk owner.")
        return ConversationHandler.END

    raw = update.message.text.strip()
    try:
        days = int(raw)
        if not 1 <= days <= 3650:
            raise ValueError
    except (TypeError, ValueError):
        await update.message.reply_text(
            "❌ Jumlah hari harus berupa angka antara 1–3650.\n\n"
            "Contoh: `14`, `45`, atau `365`\n"
            "Kirim ulang atau tekan /start untuk batal.",
            parse_mode="Markdown",
        )
        return OWNER_CUSTOM_EXPIRY

    operation = context.user_data.get("pending_custom_expiry", {})
    mode = operation.get("mode")

    if mode == "add":
        pending = context.user_data.get("pending_auth_user")
        if not pending:
            await update.message.reply_text(
                "Sesi tambah user sudah berakhir. Silakan mulai kembali.",
                reply_markup=get_owner_users_keyboard(),
            )
            return SELECT_VPS_ACTION
        expires_at = int(_time.time()) + days * 86400
        set_authorized_user(
            pending["user_id"], pending["name"], active=True, expires_at=expires_at
        )
        record = load_authorized_users()[pending["user_id"]]
        context.user_data.pop("pending_auth_user", None)
        context.user_data.pop("pending_custom_expiry", None)
        await update.message.reply_text(
            "─────────────────────────────\n"
            "  ✅  User Ditambahkan\n"
            "─────────────────────────────\n\n"
            f"  Nama: {pending['name']}\n"
            f"  Telegram ID: {pending['user_id']}\n"
            f"  Masa berlaku: {days} hari\n"
            f"  Berlaku sampai: {format_expiry(record)}\n"
            "  Status: aktif\n\n"
            "  Saat kedaluwarsa seluruh akses otomatis ditolak.\n"
            "─────────────────────────────",
            reply_markup=get_owner_users_keyboard(),
        )
        return SELECT_VPS_ACTION

    if mode == "extend":
        target_id = str(operation.get("user_id", ""))
        users = load_authorized_users()
        record = users.get(target_id)
        if not record:
            context.user_data.pop("pending_custom_expiry", None)
            await update.message.reply_text(
                "User tidak ditemukan.",
                reply_markup=get_owner_users_keyboard(),
            )
            return SELECT_VPS_ACTION
        base = max(int(_time.time()), int(record.get("expires_at") or 0))
        record["expires_at"] = base + days * 86400
        record["active"] = True
        users[target_id] = record
        save_authorized_users(users)
        context.user_data.pop("pending_custom_expiry", None)
        await update.message.reply_text(
            "─────────────────────────────\n"
            "  ✅  Masa Berlaku Diperpanjang\n"
            "─────────────────────────────\n\n"
            f"  User: {record.get('name') or target_id}\n"
            f"  Tambahan: {days} hari\n"
            f"  Berlaku sampai: {format_expiry(record)}\n"
            "  Status: aktif\n"
            "─────────────────────────────",
            reply_markup=get_owner_user_detail_keyboard(target_id, record),
        )
        return SELECT_VPS_ACTION

    await update.message.reply_text(
        "Sesi masa berlaku sudah berakhir. Silakan mulai kembali.",
        reply_markup=get_owner_users_keyboard(),
    )
    return SELECT_VPS_ACTION



# ============ Per-user SSH Bootstrap Keys ============

def _bootstrap_key_paths(user_id: int) -> tuple:
    user_dir = os.path.join(SSH_KEYS_DIR, str(int(user_id)))
    return (
        os.path.join(user_dir, "upcloud_bootstrap_ed25519"),
        os.path.join(user_dir, "upcloud_bootstrap_ed25519.pub"),
    )


def ensure_user_bootstrap_key(user_id: int) -> tuple:
    """Create one isolated Ed25519 bootstrap keypair for this authorized user."""
    private_path, public_path = _bootstrap_key_paths(user_id)
    with _SSH_KEY_LOCK:
        os.makedirs(SSH_KEYS_DIR, mode=0o700, exist_ok=True)
        os.chmod(SSH_KEYS_DIR, 0o700)
        os.makedirs(os.path.dirname(private_path), mode=0o700, exist_ok=True)
        os.chmod(os.path.dirname(private_path), 0o700)
        if not (os.path.isfile(private_path) and os.path.isfile(public_path)):
            key = Ed25519PrivateKey.generate()
            private_bytes = key.private_bytes(
                encoding=serialization.Encoding.PEM,
                format=serialization.PrivateFormat.OpenSSH,
                encryption_algorithm=serialization.NoEncryption(),
            )
            public_bytes = key.public_key().public_bytes(
                encoding=serialization.Encoding.OpenSSH,
                format=serialization.PublicFormat.OpenSSH,
            )
            private_tmp = private_path + ".tmp"
            public_tmp = public_path + ".tmp"
            with open(private_tmp, "wb") as handle:
                handle.write(private_bytes + b"\n")
            os.chmod(private_tmp, 0o600)
            with open(public_tmp, "wb") as handle:
                handle.write(public_bytes + f" reinstallos-user-{int(user_id)}\n".encode())
            os.chmod(public_tmp, 0o644)
            os.replace(private_tmp, private_path)
            os.replace(public_tmp, public_path)
        os.chmod(private_path, 0o600)
        os.chmod(public_path, 0o644)
        with open(public_path, "r", encoding="utf-8") as handle:
            public_key = handle.read().strip()
    if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+ reinstallos-user-[0-9]+", public_key):
        raise RuntimeError("Public key bootstrap tidak valid")
    return private_path, public_key


def _safe_saved_key_path(data: dict) -> str:
    path = str(data.get("ssh_key_path") or "")
    if not path:
        return ""
    try:
        real_path = os.path.realpath(path)
        keys_root = os.path.realpath(SSH_KEYS_DIR)
        if os.path.commonpath([real_path, keys_root]) != keys_root:
            return ""
        if not os.path.isfile(real_path):
            return ""
        return real_path
    except (OSError, ValueError):
        return ""


def _load_private_key(key_path: str):
    errors = []
    for key_class in (paramiko.Ed25519Key, paramiko.RSAKey, paramiko.ECDSAKey):
        try:
            return key_class.from_private_key_file(key_path)
        except Exception as exc:
            errors.append(str(exc)[:80])
    raise RuntimeError("Private key bootstrap tidak dapat dibaca")


class _HostKeyMismatchError(paramiko.SSHException):
    pass


class _PinnedHostKeyPolicy(paramiko.MissingHostKeyPolicy):
    """Reject a host-key mismatch before Paramiko sends any credentials."""

    def __init__(self, expected_fingerprint: str):
        self.expected_fingerprint = str(expected_fingerprint or "").strip()

    def missing_host_key(self, client, hostname, key):
        digest = base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode("ascii")
        actual = "SHA256:" + digest.rstrip("=")
        if not hmac.compare_digest(actual, self.expected_fingerprint):
            raise _HostKeyMismatchError(
                f"identitas host tidak cocok (diharapkan {self.expected_fingerprint}, diterima {actual})"
            )


def _set_ssh_host_key_policy(ssh, expected_fingerprint: str = "") -> None:
    expected = str(expected_fingerprint or "").strip()
    if expected:
        ssh.set_missing_host_key_policy(_PinnedHostKeyPolicy(expected))
    else:
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())


def _connect_with_key(
    vps_ip: str,
    port: int,
    username: str,
    key_path: str,
    timeout: int = 12,
    expected_host_key: str = "",
):
    ssh = paramiko.SSHClient()
    _set_ssh_host_key_policy(ssh, expected_host_key)
    try:
        ssh.connect(
            vps_ip,
            port=int(port),
            username=username,
            pkey=_load_private_key(key_path),
            timeout=timeout,
            banner_timeout=timeout,
            auth_timeout=timeout,
            allow_agent=False,
            look_for_keys=False,
        )
        return ssh
    except Exception:
        ssh.close()
        raise


def build_bootstrap_cloud_init(public_key: str) -> str:
    """Cloud-init that exposes key-only SSH 443 without embedding a password."""
    if not re.fullmatch(r"ssh-ed25519 [A-Za-z0-9+/=]+ reinstallos-user-[0-9]+", public_key):
        raise ValueError("Public key bootstrap tidak valid")
    return f"""#cloud-config
disable_root: false
ssh_pwauth: false

users:
  - default
  - name: root
    lock_passwd: true
    ssh_authorized_keys:
      - {public_key}

write_files:
  - path: /etc/ssh/sshd_config.d/00-reinstallos-bootstrap.conf
    owner: root:root
    permissions: "0600"
    content: |
      Port 22
      Port 443
      PermitRootLogin prohibit-password
      PubkeyAuthentication yes
      PasswordAuthentication no

runcmd:
  - systemctl disable --now ssh.socket || true
  - sshd -t
  - systemctl enable ssh.service || systemctl enable sshd.service
  - systemctl restart ssh.service || systemctl restart sshd.service
"""


def bootstrap_password_from_key_sync(data: dict) -> tuple:
    """Use the per-user key once, enable password login, and retain all access."""
    key_path = _safe_saved_key_path(data)
    if not key_path:
        return False, "Bootstrap key tidak ditemukan", None
    try:
        preferred_port = int(data.get("vps_port") or UPCLOUD_TRIAL_SSH_PORT)
    except (TypeError, ValueError):
        preferred_port = UPCLOUD_TRIAL_SSH_PORT
    if not 1 <= preferred_port <= 65535:
        return False, "Port SSH bootstrap tidak valid", None
    username = str(data.get("vps_user") or LINUX_INSTALL_USER).strip()
    if username != LINUX_INSTALL_USER:
        return False, "Cloud-init bootstrap menggunakan user root; pilih user root di Wizard", None
    ssh = None
    try:
        ssh = _connect_with_key(
            data["vps_ip"], preferred_port, username, key_path, timeout=18
        )
        if detect_remote_os_sync(ssh) != "linux":
            raise RuntimeError("Bootstrap key hanya digunakan untuk VPS Linux baru")
        custom_line = ""
        if preferred_port not in (FALLBACK_SSH_PORT, PRIMARY_SSH_PORT):
            custom_line = f"Port {preferred_port}\n"
        account = shlex.quote(f"{username}:{LINUX_INSTALL_PASSWORD}")
        script = f"""set -eu
if [ "$(id -u)" -eq 0 ]; then SUDO=""; else SUDO="sudo"; fi
printf '%s\\n' {account} | $SUDO chpasswd
$SUDO passwd -u root >/dev/null 2>&1 || true
$SUDO mkdir -p /etc/ssh/sshd_config.d
if ! $SUDO grep -Eq '^[[:space:]]*Include[[:space:]]+/etc/ssh/sshd_config.d/\\*\\.conf' /etc/ssh/sshd_config; then
    printf '%s\\n' 'Include /etc/ssh/sshd_config.d/*.conf' | $SUDO tee /tmp/reinstallos-sshd-include >/dev/null
    $SUDO sh -c 'cat /tmp/reinstallos-sshd-include /etc/ssh/sshd_config > /etc/ssh/sshd_config.reinstallos'
    $SUDO mv /etc/ssh/sshd_config.reinstallos /etc/ssh/sshd_config
fi
$SUDO rm -f /etc/ssh/sshd_config.d/00-reinstallos-bootstrap.conf
$SUDO tee /etc/ssh/sshd_config.d/00-reinstallos-access.conf >/dev/null <<'EOF'
Port 22
Port 22022
{custom_line}PermitRootLogin yes
PubkeyAuthentication yes
PasswordAuthentication yes
EOF
$SUDO sshd -t
if command -v ufw >/dev/null 2>&1 && $SUDO ufw status 2>/dev/null | grep -qi '^Status: active'; then
    $SUDO ufw allow 22/tcp >/dev/null
    $SUDO ufw allow 22022/tcp >/dev/null
    $SUDO ufw allow {preferred_port}/tcp >/dev/null
fi
if command -v firewall-cmd >/dev/null 2>&1 && $SUDO systemctl is-active --quiet firewalld; then
    $SUDO firewall-cmd --permanent --add-port=22/tcp >/dev/null
    $SUDO firewall-cmd --permanent --add-port=22022/tcp >/dev/null
    $SUDO firewall-cmd --permanent --add-port={preferred_port}/tcp >/dev/null
    $SUDO firewall-cmd --reload >/dev/null
fi
if $SUDO systemctl is-active --quiet ssh.socket 2>/dev/null || $SUDO systemctl is-enabled --quiet ssh.socket 2>/dev/null; then
    $SUDO systemctl disable --now ssh.socket >/dev/null 2>&1 || true
fi
$SUDO systemctl enable ssh.service >/dev/null 2>&1 || $SUDO systemctl enable sshd.service >/dev/null 2>&1 || true
$SUDO systemctl restart ssh.service >/dev/null 2>&1 || $SUDO systemctl restart sshd.service >/dev/null 2>&1 || $SUDO service ssh restart >/dev/null
printf 'REINSTALLOS_PASSWORD_READY\\n'
"""
        _, stdout, stderr = ssh.exec_command(script, timeout=90)
        rc, output, error = _read_ssh_streams(stdout, stderr)
        if rc != 0 or "REINSTALLOS_PASSWORD_READY" not in output:
            raise RuntimeError(error[:250] or output[:250] or "Aktivasi password gagal")
    except Exception as exc:
        return False, str(exc)[:300], None
    finally:
        if ssh:
            try:
                ssh.close()
            except Exception:
                pass

    verify = None
    try:
        verify = _connect_with_credentials(
            data["vps_ip"], preferred_port, username, LINUX_INSTALL_PASSWORD, timeout=15
        )
        if detect_remote_os_sync(verify) != "linux":
            raise RuntimeError("Endpoint password bukan Linux")
    except Exception as exc:
        return False, f"Password baru gagal diverifikasi: {str(exc)[:220]}", None
    finally:
        if verify:
            try:
                verify.close()
            except Exception:
                pass

    prepared = dict(data)
    prepared.update({
        "vps_user": username,
        "vps_pass": LINUX_INSTALL_PASSWORD,
        "auth_type": "password",
        "key_fallback": True,
        "ssh_key_path": key_path,
    })
    return True, "", prepared


async def cmd_bootstrap_key(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Show this user's public key and ready-to-paste UpCloud cloud-init."""
    if not is_authorized(update.effective_user.id):
        return
    try:
        _, public_key = await asyncio.to_thread(
            ensure_user_bootstrap_key, update.effective_user.id
        )
        cloud_init = build_bootstrap_cloud_init(public_key)
        await update.message.reply_text(
            "─────────────────────────────\n"
            "  🔑  UpCloud Bootstrap Key\n"
            "─────────────────────────────\n\n"
            "Tempel cloud-init berikut saat membuat VPS UpCloud. "
            "Private key tetap tersimpan di bot dan tidak pernah dikirim.\n\n"
            f"```\n{cloud_init}```\n"
            "Setelah VPS hidup, tambahkan melalui Wizard: port 443, user root, "
            "lalu pilih Gunakan Bootstrap Key.",
            parse_mode="Markdown",
        )
    except Exception as exc:
        await update.message.reply_text(f"❌ Gagal membuat bootstrap key: {str(exc)[:200]}")

# ============ Handlers ============

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Show VPS list or add new."""
    user_id = update.effective_user.id
    if not is_authorized(user_id):
        await update.message.reply_text("Tidak ada akses.")
        return ConversationHandler.END

    vps_list = load_vps_list(user_id)
    if vps_list:
        await update.message.reply_text(
            "─────────────────────────────\n"
            "  🖥️  Reinstall OS Bot\n"
            "─────────────────────────────\n\n"
            "  Pilih VPS atau tambah baru:\n",
            reply_markup=get_vps_list_keyboard(user_id),
        )
        return SELECT_VPS_ACTION
    else:
        extra = "\n  Owner dapat mengelola akses user dari menu." if is_owner(user_id) else ""
        await update.message.reply_text(
            "─────────────────────────────\n"
            "  🖥️  Reinstall OS Bot\n"
            "─────────────────────────────\n\n"
            "  Belum ada VPS tersimpan.\n"
            "  Tambahkan VPS milik Anda sendiri."
            f"{extra}\n",
            reply_markup=get_vps_list_keyboard(user_id),
        )
        return SELECT_VPS_ACTION


async def add_vps_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Parse and save new VPS."""
    text = update.message.text.strip()
    data = parse_vps_detail(text)

    if data is None:
        await update.message.reply_text(
            "Format salah! Kirim ulang:\n\n"
            "`ip:port@user:password`\n\n"
            "Contoh: `104.207.xx.xx:22022@root:Digicore@1`",
            parse_mode="Markdown",
        )
        return ADD_VPS

    # Delete message (contains password)
    try:
        await update.message.delete()
    except Exception:
        pass

    # Bulk detection: multiple lines
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    if len(lines) > 1:
        # Bulk import
        saved = 0
        failed = []
        vps_list = load_vps_list(update.effective_user.id)
        for line in lines:
            d = parse_vps_detail(line)
            if d and d.get("auth_type") == "bootstrap_key":
                failed.append(line)
                continue
            if d:
                exists = any(v['vps_ip']==d['vps_ip'] and v['vps_port']==d['vps_port'] for v in vps_list)
                if not exists:
                    vps_list.append(d)
                    saved += 1
            else:
                failed.append(line)
        if saved>0:
            save_vps_list(update.effective_user.id, vps_list)
            # Use last valid as active
            last = None
            for line in reversed(lines):
                last = parse_vps_detail(line)
                if last:
                    break
            if last:
                context.user_data.update(last)
                await update.message.reply_text(
                    f"─────────────────────────────\n  📂 Bulk Import\n─────────────────────────────\n\n  ✅ {saved} VPS disimpan\n  ❌ {len(failed)} gagal\n\n" + get_vps_info_text(last) + "\n\n  Pilih aksi:",
                    reply_markup=get_action_keyboard(),
                )
                try: await update.message.delete()
                except: pass
                return SELECT_VPS_ACTION
        await update.message.reply_text(f"❌ Gagal bulk. {len(failed)} baris error. Cek format `ip:port@user:pass` per baris.")
        return ADD_VPS

    user_id = update.effective_user.id
    if data.get("auth_type") == "bootstrap_key":
        private_path, _ = await asyncio.to_thread(ensure_user_bootstrap_key, user_id)
        data["ssh_key_path"] = private_path
        await update.message.reply_text(
            f"⏳ Mengaktifkan password melalui bootstrap key di {data['vps_ip']}:{data['vps_port']}..."
        )
        ok, error, prepared = await asyncio.to_thread(
            bootstrap_password_from_key_sync, data
        )
        if not ok:
            await update.message.reply_text(
                "❌ Bootstrap key gagal; VPS tidak disimpan.\n\n" + error[:300]
            )
            return ADD_VPS
        data = prepared

    # Save to VPS list
    vps_list = load_vps_list(user_id)
    # Add a new endpoint; a successful bootstrap also refreshes an existing record.
    existing_index = next((
        index for index, item in enumerate(vps_list)
        if item['vps_ip'] == data['vps_ip'] and int(item['vps_port']) == int(data['vps_port'])
    ), None)
    if existing_index is None:
        vps_list.append(data)
        save_vps_list(user_id, vps_list)
    elif data.get("key_fallback"):
        vps_list[existing_index] = data
        save_vps_list(user_id, vps_list)

    # Set as active VPS
    context.user_data.update(data)

    # Show action menu
    await update.message.reply_text(
        get_vps_info_text(data) + "\n\n  ✅ VPS tersimpan!\n\n  Pilih aksi:",
        reply_markup=get_action_keyboard(),
    )
    return SELECT_VPS_ACTION



# ============ Wizard Handlers ============
async def wiz_ip_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    ip = update.message.text.strip()
    # basic validation
    import re
    if not re.match(r"^[0-9.]+$|^[a-zA-Z0-9.-]+$", ip) or len(ip) < 7:
        await update.message.reply_text("❌ IP tidak valid. Contoh: `104.207.93.92`", parse_mode="Markdown")
        return WIZ_IP
    context.user_data["wiz"]["vps_ip"] = ip
    await update.message.reply_text(
        f"✅ IP: `{ip}`\n\n"
        "─────────────────────────────\n"
        "  🚀 Step 2/4 - Pilih Port SSH\n"
        "─────────────────────────────",
        parse_mode="Markdown",
        reply_markup=get_wizard_port_keyboard(),
    )
    return WIZ_PORT

async def wiz_port_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    d = query.data
    if d == "wiz_cancel":
        await query.edit_message_text("❌ Dibatalkan.", reply_markup=get_vps_list_keyboard(update.effective_user.id))
        return SELECT_VPS_ACTION
    if d == "wiz_port_custom":
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  ✏️ Port Custom\n"
            "─────────────────────────────\n\n"
            "Ketik port manual (contoh: `22022`):",
            parse_mode="Markdown",
        )
        return WIZ_PORT
    # preset port
    port = int(d.replace("wiz_port_", ""))
    context.user_data["wiz"]["vps_port"] = port
    await query.edit_message_text(
        f"✅ Port: `{port}`\n\n"
        "─────────────────────────────\n"
        "  🚀 Step 3/4 - Pilih User\n"
        "─────────────────────────────",
        parse_mode="Markdown",
        reply_markup=get_wizard_user_keyboard(),
    )
    return WIZ_USER

async def wiz_port_text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    try:
        port = int(update.message.text.strip())
        if not 1 <= port <= 65535:
            raise ValueError
    except:
        await update.message.reply_text("❌ Port harus angka 1-65535. Contoh: `22` atau `22022`")
        return WIZ_PORT
    context.user_data["wiz"]["vps_port"] = port
    await update.message.reply_text(
        f"✅ Port: `{port}`\n\n"
        "─────────────────────────────\n"
        "  🚀 Step 3/4 - Pilih User\n"
        "─────────────────────────────",
        reply_markup=get_wizard_user_keyboard(),
    )
    return WIZ_USER

async def wiz_user_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    d = query.data
    if d == "wiz_cancel":
        await query.edit_message_text("❌ Dibatalkan.", reply_markup=get_vps_list_keyboard(update.effective_user.id))
        return SELECT_VPS_ACTION
    if d == "wiz_user_custom":
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  ✏️ User Custom\n"
            "─────────────────────────────\n\n"
            "Ketik username (contoh: `root`):",
            parse_mode="Markdown",
        )
        return WIZ_USER
    user = d.replace("wiz_user_", "")
    context.user_data["wiz"]["vps_user"] = user
    wiz = context.user_data["wiz"]
    await query.edit_message_text(
        f"✅ User: `{user}`\n\n"
        "─────────────────────────────\n"
        "  🚀 Step 4/4 - Password\n"
        "─────────────────────────────\n\n"
        f"  🎯 {wiz['vps_ip']}:{wiz['vps_port']}@{wiz['vps_user']}:****\n\n"
        "Kirim password VPS, atau gunakan bootstrap key:",
        parse_mode="Markdown",
        reply_markup=get_wizard_auth_keyboard(),
    )
    return WIZ_PASS

async def wiz_user_text_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    user = update.message.text.strip()
    if not user or " " in user:
        await update.message.reply_text("❌ Username tidak valid. Contoh: `root`")
        return WIZ_USER
    context.user_data["wiz"]["vps_user"] = user
    wiz = context.user_data["wiz"]
    await update.message.reply_text(
        f"✅ User: `{user}`\n\n"
        "─────────────────────────────\n"
        "  🚀 Step 4/4 - Password\n"
        "─────────────────────────────\n\n"
        f"  🎯 {wiz['vps_ip']}:{wiz['vps_port']}@{wiz['vps_user']}:****\n\n"
        "Kirim password VPS, atau gunakan bootstrap key:",
        parse_mode="Markdown",
        reply_markup=get_wizard_auth_keyboard(),
    )
    return WIZ_PASS

async def wiz_key_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    if query.data == "wiz_cancel":
        await query.edit_message_text(
            "❌ Dibatalkan.", reply_markup=get_vps_list_keyboard(update.effective_user.id)
        )
        return SELECT_VPS_ACTION
    wiz = context.user_data.get("wiz", {})
    private_path, _ = await asyncio.to_thread(
        ensure_user_bootstrap_key, update.effective_user.id
    )
    data = {
        "vps_ip": wiz.get("vps_ip"),
        "vps_port": wiz.get("vps_port", UPCLOUD_TRIAL_SSH_PORT),
        "vps_user": wiz.get("vps_user", "root"),
        "vps_pass": "",
        "auth_type": "bootstrap_key",
        "ssh_key_path": private_path,
    }
    await query.edit_message_text(
        f"⏳ Login key dan mengaktifkan password di {data['vps_ip']}:{data['vps_port']}..."
    )
    ok, error, prepared = await asyncio.to_thread(
        bootstrap_password_from_key_sync, data
    )
    if not ok:
        await query.edit_message_text(
            "❌ Bootstrap key gagal; VPS tidak disimpan.\n\n" + error[:300],
            reply_markup=get_vps_list_keyboard(update.effective_user.id),
        )
        return SELECT_VPS_ACTION
    vps_list = load_vps_list(update.effective_user.id)
    existing_index = next((
        index for index, item in enumerate(vps_list)
        if item["vps_ip"] == prepared["vps_ip"]
        and int(item["vps_port"]) == int(prepared["vps_port"])
    ), None)
    if existing_index is None:
        vps_list.append(prepared)
    else:
        vps_list[existing_index] = prepared
    save_vps_list(update.effective_user.id, vps_list)
    context.user_data.update(prepared)
    context.user_data.pop("wiz", None)
    await query.edit_message_text(
        get_vps_info_text(prepared)
        + "\n\n  ✅ SSH key berhasil diubah menjadi login password."
        + "\n  ✅ SSH key tetap disimpan sebagai cadangan."
        + "\n\n  Pilih aksi:",
        reply_markup=get_action_keyboard(),
    )
    return SELECT_VPS_ACTION


async def wiz_pass_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    pwd = update.message.text.strip()
    if pwd.upper() in {"KEY", "SSHKEY"}:
        await update.message.reply_text(
            "Gunakan tombol 🔑 Gunakan Bootstrap Key pada langkah password."
        )
        return WIZ_PASS
    try:
        await update.message.delete()
    except:
        pass
    if len(pwd) < 3:
        await update.message.reply_text("❌ Password terlalu pendek.")
        return WIZ_PASS
    wiz = context.user_data.get("wiz", {})
    data = {
        "vps_ip": wiz.get("vps_ip"),
        "vps_port": wiz.get("vps_port", 22),
        "vps_user": wiz.get("vps_user", "root"),
        "vps_pass": pwd,
    }
    # Test koneksi cepat
    await update.message.reply_text(f"⏳ Test koneksi ke {data['vps_ip']}:{data['vps_port']}...")
    test = await ssh_exec(data, "echo OK")
    ok = "OK" in test
    status = "✅ Koneksi OK" if ok else f"⚠️ Test gagal: {test[:80]} - tetap disimpan"

    # Save
    user_id = update.effective_user.id
    vps_list = load_vps_list(user_id)
    exists = any(v['vps_ip']==data['vps_ip'] and v['vps_port']==data['vps_port'] for v in vps_list)
    if not exists:
        vps_list.append(data)
        save_vps_list(user_id, vps_list)
    context.user_data.update(data)
    context.user_data.pop("wiz", None)
    await update.message.reply_text(
        get_vps_info_text(data) + f"\n\n  {status}\n\n  ✅ VPS tersimpan!\n\n  Pilih aksi:",
        reply_markup=get_action_keyboard(),
    )
    return SELECT_VPS_ACTION

async def select_vps(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle VPS selection or add new."""
    query = update.callback_query
    await query.answer()

    user_id = update.effective_user.id

    if query.data == "addvps":
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  ➕  Tambah VPS Baru\n"
            "─────────────────────────────\n\n"
            "  Pilih cara tambah biar gampang:\n",
            reply_markup=get_add_method_keyboard(),
        )
        return SELECT_VPS_ACTION

    # Handle add method choices
    if query.data == "add_wizard":
        context.user_data["wiz"] = {}
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  🚀 Wizard Cepat - Step 1/4\n"
            "─────────────────────────────\n\n"
            "  📍 Kirim IP VPS saja:\n\n"
            "  Contoh: `104.207.93.92`\n\n"
            "  (hanya IP, tanpa port/user/pass)",
            parse_mode="Markdown",
        )
        return WIZ_IP
    if query.data == "add_format":
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  📋 Format Lengkap\n"
            "─────────────────────────────\n\n"
            "  Kirim detail VPS:\n\n"
            "  `ip:port@user:password`\n\n"
            "  Contoh:\n"
            "  `104.207.xx.xx:22022@root:Digicore@1`\n\n"
            "  Port kosong = auto 22",
            parse_mode="Markdown",
        )
        return ADD_VPS
    if query.data == "add_bulk":
        await query.edit_message_text(
            get_bulk_example_text(),
            parse_mode="Markdown",
        )
        return ADD_VPS
    if query.data == "add_back":
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  🖥️  Reinstall OS Bot\n"
            "─────────────────────────────\n\n"
            "  Pilih VPS atau tambah baru:\n",
            reply_markup=get_vps_list_keyboard(user_id),
        )
        return SELECT_VPS_ACTION

    if query.data.startswith("selvps_"):
        idx = int(query.data.replace("selvps_", ""))
        vps_list = load_vps_list(user_id)
        if idx < len(vps_list):
            data = vps_list[idx]
            context.user_data.update(data)
            await safe_edit_query(
                query,
                get_vps_info_text(data) + "\n\n  Pilih aksi:",
                get_action_keyboard(),
            )
            return SELECT_VPS_ACTION

    return SELECT_VPS_ACTION


async def handle_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle action buttons."""
    query = update.callback_query
    await query.answer()
    data = context.user_data
    user_id = update.effective_user.id
    action = query.data

    if action == "act_back":
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  🖥️  Reinstall OS Bot\n"
            "─────────────────────────────\n\n"
            "  Pilih VPS atau tambah baru:\n",
            reply_markup=get_vps_list_keyboard(user_id),
        )
        return SELECT_VPS_ACTION

    if action == "act_delete":
        vps_list = load_vps_list(user_id)
        vps_list = [v for v in vps_list if not (v['vps_ip'] == data.get('vps_ip') and v['vps_port'] == data.get('vps_port'))]
        save_vps_list(user_id, vps_list)
        await query.edit_message_text(
            f"  🗑 VPS {data.get('vps_ip')} dihapus!\n\n",
            reply_markup=get_vps_list_keyboard(user_id),
        )
        return SELECT_VPS_ACTION

    if action == "act_reinstall":
        keyboard = [
            [InlineKeyboardButton("WINDOWS", callback_data="cat_windows")],
            [InlineKeyboardButton("LINUX", callback_data="cat_linux")],
            [InlineKeyboardButton("◀️ Kembali", callback_data="act_back_menu")],
        ]
        await query.edit_message_text(
            get_vps_info_text(data) + "\n\n  Pilih kategori OS:",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return SELECT_OS

    if action == "act_ssh":
        keyboard = [[InlineKeyboardButton("◀️ Kembali", callback_data="act_back_menu")]]
        await query.edit_message_text(
            get_vps_info_text(data) + "\n\n"
            "  💻 Kirim command SSH:\n\n"
            "  Linux memakai Bash; Windows memakai PowerShell.\n"
            "  Contoh: `uptime`, `df -h`, atau `Get-Service`.\n\n"
            "  Atau klik Kembali untuk menu.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return SSH_CMD

    if action == "act_info":
        await query.edit_message_text(f"  ⏳ Mengambil info {data['vps_ip']}...")
        info_text = await get_vps_system_info(data)
        keyboard = [[InlineKeyboardButton("◀️ Kembali", callback_data="act_back_menu")]]
        await query.edit_message_text(info_text, reply_markup=InlineKeyboardMarkup(keyboard))
        return SELECT_VPS_ACTION

    if action == "act_reboot":
        await ssh_exec_for_os(
            data,
            "reboot",
            "Restart-Computer -Force",
        )
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  🔄  VPS Rebooting\n"
            "─────────────────────────────\n\n"
            f"  🎯 {data['vps_ip']}\n"
            "  Status: Reboot sent!\n"
            "  Online dalam 1-3 menit.\n\n"
            "─────────────────────────────",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("◀️ Kembali", callback_data="act_back_menu")]]),
        )
        return SELECT_VPS_ACTION

    if action == "act_status":
        vps_ip = data["vps_ip"]
        await query.edit_message_text(f"  📡 Checking {vps_ip}...")
        status_result = await check_vps_connectivity(
            vps_ip, data.get("vps_port", 0)
        )
        keyboard = [[InlineKeyboardButton("◀️ Kembali", callback_data="act_back_menu")]]
        await query.edit_message_text(
            get_connectivity_status_text(vps_ip, *status_result),
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return SELECT_VPS_ACTION

    if action == "act_editpass":
        keyboard = [[InlineKeyboardButton("◀️ Kembali", callback_data="act_back_menu")]]
        await query.edit_message_text(
            get_vps_info_text(data) + "\n\n"
            "  🔑 Edit Password VPS\n\n"
            "  Kirim password baru:\n\n"
            "  Contoh: `MyNewPass123`\n\n"
            "  Password akan diubah via SSH.",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return EDIT_PASS

    if action == "act_editport":
        keyboard = [[InlineKeyboardButton("◀️ Kembali", callback_data="act_back_menu")]]
        await query.edit_message_text(
            get_vps_info_text(data) + "\n\n"
            "  🔧 Edit Port SSH\n\n"
            f"  Port sekarang: `{data['vps_port']}`\n\n"
            "  Kirim port baru yang mau DITAMBAHKAN & diaktifkan\n"
            "  (contoh: `22`).\n\n"
            "  ⚠️ Port lama (`22022` dll) akan DIPERTAHANKAN,\n"
            "  jadi dua-duanya tetap aktif.\n\n"
            "  Contoh: `22`",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return EDIT_PORT

    if action == "act_openport":
        keyboard = [
            [InlineKeyboardButton("⚠️ Lanjut", callback_data="act_openport_confirm1")],
            [InlineKeyboardButton("◀️ Batal", callback_data="act_back_menu")],
        ]
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  ⚠️  PERINGATAN KEAMANAN\n"
            "─────────────────────────────\n\n"
            f"  Target: {data['vps_ip']}\n\n"
            "  Open All Port akan:\n"
            "  • Menonaktifkan firewall OS\n"
            "  • Menghapus aturan iptables/nftables\n"
            "  • Mengizinkan semua trafik masuk/keluar\n\n"
            "  Hanya port dengan aplikasi aktif yang dapat\n"
            "  diakses. Firewall provider tetap berlaku.\n\n"
            "  Lanjut ke konfirmasi berikutnya?\n"
            "─────────────────────────────",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return SELECT_VPS_ACTION

    if action == "act_openport_confirm1":
        keyboard = [
            [InlineKeyboardButton("🔓 YA, BUKA SEMUA PORT", callback_data="act_openport_execute")],
            [InlineKeyboardButton("◀️ Batal", callback_data="act_back_menu")],
        ]
        await query.edit_message_text(
            "─────────────────────────────\n"
            "  🚨  KONFIRMASI TERAKHIR\n"
            "─────────────────────────────\n\n"
            f"  VPS: {data['vps_ip']}\n\n"
            "  Tindakan ini membuka firewall OS sepenuhnya\n"
            "  dan dapat meningkatkan risiko serangan.\n\n"
            "  Tekan tombol merah hanya jika benar-benar yakin.\n"
            "─────────────────────────────",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return SELECT_VPS_ACTION

    if action == "act_openport_execute":
        await query.edit_message_text(
            "─────────────────────────────\n"
            f"  🔓  Open All Port - {data['vps_ip']}\n"
            "─────────────────────────────\n\n"
            "  ⏳ Backup dan membuka firewall OS...\n"
            "─────────────────────────────"
        )
        openport_cmd = r'''
set -u
if [ "$(id -u)" -ne 0 ]; then
    echo "OPENPORT_ERROR: membutuhkan akses root"
    exit 1
fi

STAMP=$(date +%Y%m%d-%H%M%S)
BACKUP_DIR="/var/backups/reinstallos/firewall-$STAMP"
mkdir -p "$BACKUP_DIR" || {
    echo "OPENPORT_ERROR: gagal membuat backup"
    exit 1
}

# Backup kondisi dan aturan sebelum perubahan.
(ufw status verbose 2>/dev/null || true) > "$BACKUP_DIR/ufw-status.txt"
(iptables-save 2>/dev/null || true) > "$BACKUP_DIR/iptables-v4.rules"
(ip6tables-save 2>/dev/null || true) > "$BACKUP_DIR/iptables-v6.rules"
(nft list ruleset 2>/dev/null || true) > "$BACKUP_DIR/nftables.rules"
(firewall-cmd --list-all-zones 2>/dev/null || true) > "$BACKUP_DIR/firewalld-zones.txt"
(systemctl is-enabled ufw firewalld nftables netfilter-persistent 2>/dev/null || true) > "$BACKUP_DIR/service-enabled.txt"

FAILURES=""
WARNINGS=""
failed() { FAILURES="$FAILURES $1"; }
warned() { WARNINGS="$WARNINGS $1"; }

# Nonaktifkan frontend firewall yang umum dan cegah aktif kembali setelah reboot.
if command -v ufw >/dev/null 2>&1; then
    ufw --force disable >/dev/null 2>&1 || failed "ufw"
fi
if systemctl list-unit-files firewalld.service --no-legend 2>/dev/null | grep -q firewalld; then
    systemctl disable --now firewalld >/dev/null 2>&1 || failed "firewalld"
fi
if systemctl list-unit-files nftables.service --no-legend 2>/dev/null | grep -q nftables; then
    systemctl disable --now nftables >/dev/null 2>&1 || failed "nftables-service"
fi

# Bersihkan ruleset native terlebih dahulu, kemudian pastikan policy legacy ACCEPT.
if command -v nft >/dev/null 2>&1; then
    nft flush ruleset >/dev/null 2>&1 || failed "nft-flush"
fi
if command -v iptables >/dev/null 2>&1; then
    iptables -w 5 -F >/dev/null 2>&1 || failed "iptables-flush"
    iptables -w 5 -X >/dev/null 2>&1 || true
    iptables -w 5 -P INPUT ACCEPT >/dev/null 2>&1 || failed "iptables-input"
    iptables -w 5 -P FORWARD ACCEPT >/dev/null 2>&1 || failed "iptables-forward"
    iptables -w 5 -P OUTPUT ACCEPT >/dev/null 2>&1 || failed "iptables-output"
fi
if command -v ip6tables >/dev/null 2>&1; then
    ip6tables -w 5 -F >/dev/null 2>&1 || failed "ip6tables-flush"
    ip6tables -w 5 -X >/dev/null 2>&1 || true
    ip6tables -w 5 -P INPUT ACCEPT >/dev/null 2>&1 || failed "ip6tables-input"
    ip6tables -w 5 -P FORWARD ACCEPT >/dev/null 2>&1 || failed "ip6tables-forward"
    ip6tables -w 5 -P OUTPUT ACCEPT >/dev/null 2>&1 || failed "ip6tables-output"
fi

# Simpan aturan kosong/ACCEPT bila persistence tersedia.
if command -v netfilter-persistent >/dev/null 2>&1; then
    netfilter-persistent save >/dev/null 2>&1 || warned "persistence-save"
else
    warned "netfilter-persistent-tidak-terpasang"
fi
iptables-save > /etc/iptables.rules 2>/dev/null || warned "iptables-rules-save"
ip6tables-save > /etc/ip6tables.rules 2>/dev/null || true

# Verifikasi hasil; marker sukses hanya diberikan bila tindakan penting berhasil.
if command -v iptables >/dev/null 2>&1; then
    iptables -S 2>/dev/null | grep -q '^-P INPUT ACCEPT$' || failed "verify-input"
    iptables -S 2>/dev/null | grep -q '^-P FORWARD ACCEPT$' || failed "verify-forward"
    iptables -S 2>/dev/null | grep -q '^-P OUTPUT ACCEPT$' || failed "verify-output"
fi
if command -v ip6tables >/dev/null 2>&1; then
    ip6tables -S 2>/dev/null | grep -q '^-P INPUT ACCEPT$' || failed "verify-ipv6-input"
fi
if command -v nft >/dev/null 2>&1 && nft list ruleset 2>/dev/null | grep -Eq '[[:space:]](drop|reject)([[:space:]]|$)'; then
    failed "verify-nft-drop-rule"
fi
if systemctl is-active --quiet firewalld 2>/dev/null; then failed "verify-firewalld"; fi
if ufw status 2>/dev/null | grep -qi '^Status: active'; then failed "verify-ufw"; fi

printf 'BACKUP_DIR:%s\n' "$BACKUP_DIR"
printf 'OPENPORT_WARNINGS:%s\n' "${WARNINGS:-none}"
if [ -n "$FAILURES" ]; then
    printf 'OPENPORT_ERROR:%s\n' "$FAILURES"
    exit 1
fi
echo "OPENPORT_DONE"
'''
        openport_windows_ps = r'''
$ErrorActionPreference = 'Stop'
$backup = "C:\ProgramData\ReinstallOS\firewall-$(Get-Date -Format yyyyMMdd-HHmmss)"
New-Item -ItemType Directory -Force -Path $backup | Out-Null
Get-NetFirewallProfile | Format-List * | Out-File "$backup\profiles.txt"
Get-NetFirewallRule | Export-Clixml "$backup\rules.xml"
Set-NetFirewallProfile -Profile Domain,Public,Private -Enabled False
if ((Get-NetFirewallProfile | Where-Object Enabled).Count -ne 0) {
    throw 'Windows Firewall masih aktif'
}
Write-Output "BACKUP_DIR:$backup"
Write-Output 'OPENPORT_WARNINGS:none'
Write-Output 'OPENPORT_DONE'
'''
        result, _, _, _, _ = await ssh_exec_for_os(
            data, openport_cmd, openport_windows_ps
        )
        keyboard = [[InlineKeyboardButton("◀️ Kembali", callback_data="act_back_menu")]]
        if "OPENPORT_DONE" in result:
            backup_line = next((ln for ln in result.splitlines() if ln.startswith("BACKUP_DIR:")), "BACKUP_DIR:-")
            warning_line = next((ln for ln in result.splitlines() if ln.startswith("OPENPORT_WARNINGS:")), "OPENPORT_WARNINGS:none")
            await query.edit_message_text(
                "─────────────────────────────\n"
                "  ✅  Firewall OS Terbuka\n"
                "─────────────────────────────\n\n"
                f"  🎯 {data['vps_ip']}\n\n"
                "  • Firewall OS dinonaktifkan\n"
                "  • Policy IPv4/IPv6: ACCEPT\n"
                "  • Aturan lama sudah dibackup\n\n"
                f"  {backup_line}\n"
                f"  {warning_line}\n\n"
                "  Catatan: hanya service yang listening dapat\n"
                "  diakses dan firewall provider tetap berlaku.\n"
                "─────────────────────────────",
                reply_markup=InlineKeyboardMarkup(keyboard),
            )
        else:
            await query.edit_message_text(
                "─────────────────────────────\n"
                "  ❌  Open All Port Gagal\n"
                "─────────────────────────────\n\n"
                f"{result[:2500]}\n\n"
                "  Tidak ada status sukses palsu. Periksa pesan\n"
                "  error dan backup sebelum mencoba kembali.\n"
                "─────────────────────────────",
                reply_markup=InlineKeyboardMarkup(keyboard),
            )
        return SELECT_VPS_ACTION

    if action == "act_back_menu":
        await query.edit_message_text(
            get_vps_info_text(data) + "\n\n  Pilih aksi:",
            reply_markup=get_action_keyboard(),
        )
        return SELECT_VPS_ACTION

    return SELECT_VPS_ACTION



async def ssh_cmd_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Execute SSH command from chat."""
    data = context.user_data
    cmd_text = update.message.text.strip()

    await update.message.reply_text(f"⏳ `{cmd_text}`...", parse_mode="Markdown")

    result = await ssh_exec(data, cmd_text)
    if len(result) > 3000:
        result = result[:3000] + "\n... (truncated)"

    keyboard = [[InlineKeyboardButton("◀️ Menu", callback_data="act_back_menu")]]
    await update.message.reply_text(
        "─────────────────────────────\n"
        "  💻  SSH Result\n"
        "─────────────────────────────\n\n"
        f"  ⌨️  {cmd_text}\n\n"
        f"{result}\n\n"
        "─────────────────────────────\n\n"
        "Kirim command lain atau klik Menu.",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )
    return SSH_CMD


async def edit_pass_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle new password input and change it via SSH."""
    data = context.user_data
    new_pass = update.message.text.strip()

    # Delete message (contains password)
    try:
        await update.message.delete()
    except Exception:
        pass

    if not new_pass or len(new_pass) < 4:
        await update.message.reply_text(
            "❌ Password terlalu pendek (min 4 karakter).\n"
            "Kirim ulang atau /start untuk batal.",
        )
        return EDIT_PASS

    await update.message.reply_text(f"⏳ Mengubah password VPS {data['vps_ip']}...")

    # Change the platform's managed login without exposing the password in a
    # process argument on Linux. PowerShell is sent through EncodedCommand.
    linux_change_cmd = (
        f"printf '%s\\n' {shlex.quote('root:' + new_pass)} | chpasswd && "
        "printf 'PASS_CHANGED\\n'"
    )
    ps_password = new_pass.replace("'", "''")
    windows_change_ps = (
        "$u=[ADSI](\"WinNT://./$env:USERNAME,user\"); "
        f"$u.SetPassword('{ps_password}'); "
        "Write-Output 'PASS_CHANGED'"
    )
    result, detected_os, connected_port, connected_user, _ = await ssh_exec_for_os(
        data, linux_change_cmd, windows_change_ps
    )

    if "PASS_CHANGED" in result:
        # Update saved VPS data
        old_port = int(data.get('vps_port', FALLBACK_SSH_PORT))
        data['vps_pass'] = new_pass
        data['vps_user'] = (
            connected_user if detected_os == "windows" else LINUX_INSTALL_USER
        )
        if detected_os == "windows" and is_managed_windows_username(connected_user):
            data['windows_login_user'] = connected_user.upper()
        data['vps_port'] = connected_port or old_port
        context.user_data.update({
            'vps_pass': new_pass,
            'vps_user': data['vps_user'],
            'vps_port': data['vps_port'],
        })

        # Update only this user's matching VPS record.
        user_id = update.effective_user.id
        vps_list = load_vps_list(user_id)
        for v in vps_list:
            if v['vps_ip'] == data['vps_ip'] and int(v.get('vps_port', 22)) == old_port:
                v['vps_pass'] = new_pass
                v['vps_user'] = data['vps_user']
                v['vps_port'] = data['vps_port']
                if data.get('windows_login_user'):
                    v['windows_login_user'] = data['windows_login_user']
                break
        save_vps_list(user_id, vps_list)

        keyboard = [[InlineKeyboardButton("◀️ Menu", callback_data="act_back_menu")]]
        await update.message.reply_text(
            "─────────────────────────────\n"
            "  ✅  Password Diubah!\n"
            "─────────────────────────────\n\n"
            f"  🎯 {data['vps_ip']}:{data['vps_port']}\n"
            f"  👤 User: {data['vps_user']}\n"
            f"  🔑 Pass: {new_pass}\n\n"
            "  Data VPS juga diupdate.\n\n"
            "─────────────────────────────",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
    else:
        keyboard = [[InlineKeyboardButton("◀️ Menu", callback_data="act_back_menu")]]
        await update.message.reply_text(
            "─────────────────────────────\n"
            "  ❌  Gagal Ubah Password\n"
            "─────────────────────────────\n\n"
            f"  {result}\n\n"
            "─────────────────────────────",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )

    return SELECT_VPS_ACTION


async def edit_port_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Add and verify a new SSH port while keeping the old port active."""
    data = context.user_data
    new_port_text = update.message.text.strip()

    try:
        new_port = int(new_port_text)
        if not 1 <= new_port <= 65535:
            raise ValueError
        cur_port = int(data["vps_port"])
    except (ValueError, TypeError, KeyError):
        await update.message.reply_text(
            "❌ Port harus angka 1-65535. Contoh: `22`\n"
            "Kirim ulang atau /start untuk batal.",
            parse_mode="Markdown",
        )
        return EDIT_PORT

    if new_port == cur_port:
        await update.message.reply_text(
            f"✅ Port `{new_port}` sudah menjadi port aktif di data bot.\n"
            "Kirim port lain atau /start untuk batal.",
            parse_mode="Markdown",
        )
        return EDIT_PORT

    await update.message.reply_text(
        f"⏳ Menambahkan port {new_port} ke {data['vps_ip']}...\n"
        f"Port lama {cur_port} akan tetap dipertahankan."
    )

    # Managed drop-in keeps the old/default port and every previously added port.
    # The script validates sshd, handles Ubuntu ssh.socket, verifies both listeners,
    # and restores the previous configuration if activation fails.
    cmd = f'''
set -u
NEW_PORT={new_port}
OLD_PORT={cur_port}
CFG=/etc/ssh/sshd_config
DROPIN_DIR=/etc/ssh/sshd_config.d
MANAGED="$DROPIN_DIR/99-reinstallos-ports.conf"

if [ "$(id -u)" -ne 0 ]; then
    echo "PORT_ERROR: membutuhkan akses root"
    exit 1
fi
if [ ! -f "$CFG" ] || ! command -v sshd >/dev/null 2>&1; then
    echo "PORT_ERROR: konfigurasi atau binary sshd tidak ditemukan"
    exit 1
fi

STAMP=$(date +%Y%m%d-%H%M%S)
BACKUP_DIR="/var/backups/reinstallos/ssh-port-$STAMP"
mkdir -p "$BACKUP_DIR" || {{ echo "PORT_ERROR: gagal membuat backup"; exit 1; }}
cp -a "$CFG" "$BACKUP_DIR/sshd_config"
mkdir -p "$DROPIN_DIR"
if [ -f "$MANAGED" ]; then
    cp -a "$MANAGED" "$BACKUP_DIR/99-reinstallos-ports.conf"
    echo yes > "$BACKUP_DIR/managed-existed"
else
    echo no > "$BACKUP_DIR/managed-existed"
fi

restore_config() {{
    cp -a "$BACKUP_DIR/sshd_config" "$CFG"
    if [ "$(cat "$BACKUP_DIR/managed-existed")" = yes ]; then
        cp -a "$BACKUP_DIR/99-reinstallos-ports.conf" "$MANAGED"
    else
        rm -f "$MANAGED"
    fi
    sshd -t >/dev/null 2>&1 || true
    systemctl daemon-reload >/dev/null 2>&1 || true
    if systemctl is-enabled --quiet ssh.socket 2>/dev/null || systemctl is-active --quiet ssh.socket 2>/dev/null; then
        systemctl restart ssh.socket >/dev/null 2>&1 || true
        systemctl restart ssh.service >/dev/null 2>&1 || true
    else
        systemctl reload sshd >/dev/null 2>&1 || systemctl reload ssh >/dev/null 2>&1 || \
        service ssh reload >/dev/null 2>&1 || service sshd reload >/dev/null 2>&1 || true
    fi
}}

# Ensure the standard drop-in directory is actually included.
if ! grep -Eq '^[[:space:]]*Include[[:space:]].*sshd_config[.]d/[*][.]conf' "$CFG"; then
    sed -i '1iInclude /etc/ssh/sshd_config.d/*.conf' "$CFG" || {{
        echo "PORT_ERROR: gagal menambahkan Include sshd_config.d"
        restore_config
        exit 1
    }}
fi

TMP=$(mktemp)
if [ -f "$MANAGED" ]; then
    cat "$MANAGED" > "$TMP"
else
    printf '%s\n' '# Managed by Reinstall OS Bot - keep old ports active' > "$TMP"
fi

# If the old port was implicit (default 22), make it explicit before adding another.
EXPLICIT_PORTS=$(grep -RhsE '^[[:space:]]*Port[[:space:]]+[0-9]+' "$CFG" "$DROPIN_DIR"/*.conf 2>/dev/null | awk '{{print $2}}' | sort -nu || true)
if [ -z "$EXPLICIT_PORTS" ] && ! grep -Eq "^[[:space:]]*Port[[:space:]]+$OLD_PORT([[:space:]]|$)" "$TMP"; then
    echo "Port $OLD_PORT" >> "$TMP"
fi
if ! grep -Eq "^[[:space:]]*Port[[:space:]]+$NEW_PORT([[:space:]]|$)" "$TMP"; then
    echo "Port $NEW_PORT" >> "$TMP"
fi
install -o root -g root -m 0644 "$TMP" "$MANAGED"
rm -f "$TMP"

# Validate before touching the running SSH listener.
if ! sshd -t >/dev/null 2>&1; then
    echo "PORT_ERROR: sshd -t gagal; konfigurasi di-rollback"
    restore_config
    exit 1
fi
EFFECTIVE=$(sshd -T 2>/dev/null | awk '$1 == "port" {{print $2}}' | sort -nu)
if ! printf '%s\n' "$EFFECTIVE" | grep -qx "$OLD_PORT" || ! printf '%s\n' "$EFFECTIVE" | grep -qx "$NEW_PORT"; then
    echo "PORT_ERROR: port lama/baru tidak ada di konfigurasi efektif; rollback"
    restore_config
    exit 1
fi

# SELinux needs an explicit ssh_port_t mapping for non-standard ports.
if command -v getenforce >/dev/null 2>&1 && [ "$(getenforce 2>/dev/null)" = Enforcing ]; then
    if command -v semanage >/dev/null 2>&1; then
        semanage port -a -t ssh_port_t -p tcp "$NEW_PORT" >/dev/null 2>&1 || \
        semanage port -m -t ssh_port_t -p tcp "$NEW_PORT" >/dev/null 2>&1 || {{
            echo "PORT_ERROR: gagal menambahkan SELinux ssh_port_t; rollback"
            restore_config
            exit 1
        }}
    else
        echo "PORT_ERROR: SELinux Enforcing tetapi semanage tidak tersedia; rollback"
        restore_config
        exit 1
    fi
fi

# Open only the new SSH port in common host firewalls.
if command -v ufw >/dev/null 2>&1 && ufw status 2>/dev/null | grep -qi '^Status: active'; then
    ufw allow "$NEW_PORT/tcp" >/dev/null 2>&1 || {{
        echo "PORT_ERROR: gagal membuka UFW; rollback"
        restore_config
        exit 1
    }}
fi
if command -v firewall-cmd >/dev/null 2>&1 && systemctl is-active --quiet firewalld 2>/dev/null; then
    firewall-cmd --permanent --add-port="$NEW_PORT/tcp" >/dev/null 2>&1 && \
    firewall-cmd --reload >/dev/null 2>&1 || {{
        echo "PORT_ERROR: gagal membuka firewalld; rollback"
        restore_config
        exit 1
    }}
fi
if command -v iptables >/dev/null 2>&1 && iptables -S INPUT 2>/dev/null | grep -Eq '(^-P INPUT DROP$|-j (DROP|REJECT))'; then
    iptables -C INPUT -p tcp --dport "$NEW_PORT" -j ACCEPT >/dev/null 2>&1 || \
    iptables -I INPUT 1 -p tcp --dport "$NEW_PORT" -j ACCEPT >/dev/null 2>&1 || true
fi
if command -v ip6tables >/dev/null 2>&1 && ip6tables -S INPUT 2>/dev/null | grep -Eq '(^-P INPUT DROP$|-j (DROP|REJECT))'; then
    ip6tables -C INPUT -p tcp --dport "$NEW_PORT" -j ACCEPT >/dev/null 2>&1 || \
    ip6tables -I INPUT 1 -p tcp --dport "$NEW_PORT" -j ACCEPT >/dev/null 2>&1 || true
fi

# Activate configuration for both classic ssh.service and socket-activated SSH.
ACTIVATE_OK=0
if systemctl is-enabled --quiet ssh.socket 2>/dev/null || systemctl is-active --quiet ssh.socket 2>/dev/null; then
    systemctl daemon-reload >/dev/null 2>&1 && \
    systemctl restart ssh.socket >/dev/null 2>&1 && \
    systemctl restart ssh.service >/dev/null 2>&1 && ACTIVATE_OK=1
else
    systemctl reload sshd >/dev/null 2>&1 && ACTIVATE_OK=1 || \
    systemctl reload ssh >/dev/null 2>&1 && ACTIVATE_OK=1 || \
    service ssh reload >/dev/null 2>&1 && ACTIVATE_OK=1 || \
    service sshd reload >/dev/null 2>&1 && ACTIVATE_OK=1
fi
if [ "$ACTIVATE_OK" -ne 1 ]; then
    echo "PORT_ERROR: gagal mengaktifkan SSH; konfigurasi di-rollback"
    restore_config
    exit 1
fi
sleep 2

is_listening() {{
    ss -H -ltn 2>/dev/null | awk '{{print $4}}' | grep -Eq ":$1$"
}}
if ! is_listening "$OLD_PORT"; then
    echo "PORT_ERROR: port lama berhenti listening; rollback darurat"
    restore_config
    exit 1
fi
if ! is_listening "$NEW_PORT"; then
    echo "PORT_ERROR: port baru belum listening; konfigurasi di-rollback"
    restore_config
    exit 1
fi

printf 'BACKUP_DIR:%s\n' "$BACKUP_DIR"
printf 'PORTS_NOW:%s\n' "$(sshd -T 2>/dev/null | awk '$1 == "port" {{print $2}}' | sort -nu | tr '\n' ' ')"
echo "PORT_CONFIGURED"
'''
    windows_port_ps = f'''
$ErrorActionPreference = 'Stop'
$newPort = {new_port}
$oldPort = {cur_port}
$configDir = 'C:\\ProgramData\\ssh'
$config = Join-Path $configDir 'sshd_config'
if (-not (Test-Path $config)) {{ throw 'sshd_config tidak ditemukan' }}
$backupDir = "C:\\ProgramData\\ReinstallOS\\ssh-port-$(Get-Date -Format yyyyMMdd-HHmmss)"
New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
Copy-Item $config (Join-Path $backupDir 'sshd_config') -Force
$lines = @(Get-Content $config)
$activePorts = @($lines | ForEach-Object {{
    if ($_ -match '^\\s*Port\\s+(\\d+)') {{ [int]$Matches[1] }}
}})
if ($activePorts.Count -eq 0) {{ $activePorts = @(22) }}
$ports = @($activePorts + $oldPort + $newPort | Sort-Object -Unique)
$filtered = @($lines | Where-Object {{ $_ -notmatch '^\\s*Port\\s+' }})
@($ports | ForEach-Object {{ "Port $_" }}) + $filtered |
    Set-Content -Path $config -Encoding ascii
$sshd = (Get-Command sshd.exe -ErrorAction SilentlyContinue).Source
if (-not $sshd) {{ $sshd = 'C:\\Program Files\\OpenSSH-Win64\\sshd.exe' }}
& $sshd -t -f $config
if ($LASTEXITCODE -ne 0) {{
    Copy-Item (Join-Path $backupDir 'sshd_config') $config -Force
    throw 'sshd -t gagal; konfigurasi dipulihkan'
}}
foreach ($port in $ports) {{
    $name = "ReinstallOS-SSH-$port"
    Remove-NetFirewallRule -Name $name -ErrorAction SilentlyContinue
    New-NetFirewallRule -Name $name -DisplayName $name -Enabled True `
        -Direction Inbound -Protocol TCP -Action Allow -LocalPort $port | Out-Null
}}
Restart-Service sshd -Force
Start-Sleep -Seconds 2
$listening = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty LocalPort
if ($oldPort -notin $listening -or $newPort -notin $listening) {{
    Copy-Item (Join-Path $backupDir 'sshd_config') $config -Force
    Restart-Service sshd -Force
    throw 'port lama/baru tidak listening; konfigurasi dipulihkan'
}}
Write-Output "BACKUP_DIR:$backupDir"
Write-Output "PORTS_NOW:$($ports -join ' ')"
Write-Output 'PORT_CONFIGURED'
'''
    result, detected_os, _, _, _ = await ssh_exec_for_os(data, cmd, windows_port_ps)
    keyboard = [[InlineKeyboardButton("◀️ Menu", callback_data="act_back_menu")]]

    if "PORT_CONFIGURED" not in result:
        await update.message.reply_text(
            "─────────────────────────────\n"
            "  ❌  Gagal Menambahkan Port\n"
            "─────────────────────────────\n\n"
            f"{result[:2500]}\n\n"
            f"  Data bot tetap memakai port {cur_port}.\n"
            "  Konfigurasi otomatis di-rollback jika aktivasi gagal.\n"
            "─────────────────────────────",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return SELECT_VPS_ACTION

    # Verify the exact new endpoint from the bot host (never accept fallback).
    test_ok, test_os, test_user, test_error = await asyncio.to_thread(
        verify_exact_ssh_port_sync, data, new_port
    )
    ports_line = next((ln for ln in result.splitlines() if ln.startswith("PORTS_NOW:")), "PORTS_NOW:-")
    backup_line = next((ln for ln in result.splitlines() if ln.startswith("BACKUP_DIR:")), "BACKUP_DIR:-")

    if not test_ok:
        await update.message.reply_text(
            "─────────────────────────────\n"
            "  ⚠️  Port Baru Belum Bisa Diakses\n"
            "─────────────────────────────\n\n"
            f"  🎯 {data['vps_ip']}:{new_port}\n"
            f"  {ports_line}\n"
            f"  {backup_line}\n\n"
            "  SSH sudah listening secara lokal, tetapi koneksi\n"
            "  dari server bot gagal. Periksa firewall provider.\n\n"
            f"  Data bot tetap memakai port lama {cur_port}.\n"
            "─────────────────────────────",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )
        return SELECT_VPS_ACTION

    # Only switch bot data after a real connection to the new port succeeds.
    old_port = cur_port
    data["vps_port"] = new_port
    context.user_data["vps_port"] = new_port

    user_id = update.effective_user.id
    vps_list = load_vps_list(user_id)
    for v in vps_list:
        if v["vps_ip"] == data["vps_ip"] and int(v["vps_port"]) == old_port:
            v["vps_port"] = new_port
            if data.get("ssh_host_key_sha256"):
                v["ssh_host_key_sha256"] = data["ssh_host_key_sha256"]
            break
    save_vps_list(user_id, vps_list)

    await update.message.reply_text(
        "─────────────────────────────\n"
        "  ✅  Port SSH Ditambahkan\n"
        "─────────────────────────────\n\n"
        f"  🎯 {data['vps_ip']}\n"
        f"  {ports_line}\n"
        f"  ✅ Koneksi ke port {new_port} berhasil\n"
        f"  ✅ Port lama {old_port} tetap aktif\n"
        f"  {backup_line}\n\n"
        "  Data bot sekarang memakai port baru.\n"
        "─────────────────────────────",
        reply_markup=InlineKeyboardMarkup(keyboard),
    )
    return SELECT_VPS_ACTION


# ============ SSH Helpers ============

def ssh_exec_auto_sync(data: dict, linux_cmd: str, windows_ps: str = None) -> tuple:
    """Run Bash on Linux or encoded PowerShell on Windows after OS detection."""
    ssh = None
    try:
        ssh, remote_os, port, username = connect_target_sync(data)
        if remote_os == "windows":
            command = _powershell_encoded(windows_ps if windows_ps is not None else linux_cmd)
        else:
            command = linux_cmd
        _, stdout, stderr = ssh.exec_command(command, timeout=60)
        rc, output, error = _read_ssh_streams(stdout, stderr)
        result = output if output else error if error else "(no output)"
        if rc != 0 and error and error not in result:
            result = f"{result}\n{error}".strip()
        return result, remote_os, port, username, rc
    except Exception as exc:
        return f"Error: {str(exc)}", "", 0, "", 1
    finally:
        if ssh:
            try:
                ssh.close()
            except Exception:
                pass


async def ssh_exec(data: dict, cmd: str) -> str:
    """Execute a user command with Bash on Linux or PowerShell on Windows."""
    result, _, _, _, _ = await asyncio.to_thread(ssh_exec_auto_sync, data, cmd, None)
    return result


async def ssh_exec_for_os(data: dict, linux_cmd: str, windows_ps: str) -> tuple:
    """Execute explicit platform-specific commands and return output plus detected OS."""
    result, remote_os, port, username, rc = await asyncio.to_thread(
        ssh_exec_auto_sync, data, linux_cmd, windows_ps
    )
    return result, remote_os, port, username, rc


async def get_vps_system_info(data: dict) -> str:
    """Get complete system specifications using the detected native shell."""
    linux_info = r'''
if [ -r /etc/os-release ]; then
    . /etc/os-release
    os_name=${PRETTY_NAME:-${NAME:-Linux}}
else
    os_name=$(uname -s)
fi
host_name=$(hostname 2>/dev/null || printf unknown)
kernel=$(uname -r 2>/dev/null || printf unknown)
architecture=$(uname -m 2>/dev/null || printf unknown)
uptime_text=$(uptime -p 2>/dev/null || uptime 2>/dev/null || printf unknown)
cpu_cores=$(nproc 2>/dev/null || grep -c '^processor' /proc/cpuinfo 2>/dev/null || printf unknown)
cpu_model=$(awk -F: '/model name|Hardware|Processor/ {gsub(/^[ \t]+|[ \t]+$/, "", $2); print $2; exit}' /proc/cpuinfo 2>/dev/null)
[ -n "$cpu_model" ] || cpu_model=$(uname -p 2>/dev/null || printf unknown)
if command -v free >/dev/null 2>&1; then
    ram_info=$(free -m | awk '/^Mem:/ {if ($2 > 0) printf "%dMB / %dMB (%.0f%%)", $3, $2, $3/$2*100; else print "unknown"}')
else
    mem_total=$(awk '/^MemTotal:/ {print $2}' /proc/meminfo 2>/dev/null)
    mem_available=$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo 2>/dev/null)
    if [ -n "$mem_total" ] && [ -n "$mem_available" ] && [ "$mem_total" -gt 0 ]; then
        mem_used=$((mem_total - mem_available))
        ram_info="$((mem_used / 1024))MB / $((mem_total / 1024))MB ($((mem_used * 100 / mem_total))%)"
    else
        ram_info=unknown
    fi
fi
disk_info=$(df -hP / 2>/dev/null | awk 'NR==2 {printf "%s / %s (%s)", $3, $2, $5}')
[ -n "$disk_info" ] || disk_info=unknown
load_info=$(awk '{print $1, $2, $3}' /proc/loadavg 2>/dev/null || printf unknown)
virtualization=$(systemd-detect-virt 2>/dev/null || true)
[ -n "$virtualization" ] || virtualization=unknown
printf 'Hostname: %s\n' "$host_name"
printf 'OS: %s\n' "$os_name"
printf 'Kernel: %s\n' "$kernel"
printf 'Arsitektur: %s\n' "$architecture"
printf 'Virtualisasi: %s\n' "$virtualization"
printf 'Uptime: %s\n' "$uptime_text"
printf 'CPU: %s core - %s\n' "$cpu_cores" "$cpu_model"
printf 'RAM: %s\n' "$ram_info"
printf 'Disk /: %s\n' "$disk_info"
printf 'Load: %s\n' "$load_info"
'''
    windows_info = r'''
$os = Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue
if (-not $os) { $os = Get-WmiObject Win32_OperatingSystem }
$cs = Get-CimInstance Win32_ComputerSystem -ErrorAction SilentlyContinue
if (-not $cs) { $cs = Get-WmiObject Win32_ComputerSystem }
$cpu = Get-CimInstance Win32_Processor -ErrorAction SilentlyContinue
if (-not $cpu) { $cpu = Get-WmiObject Win32_Processor }
$disk = Get-CimInstance Win32_LogicalDisk -Filter "DeviceID='C:'" -ErrorAction SilentlyContinue
if (-not $disk) { $disk = Get-WmiObject Win32_LogicalDisk -Filter "DeviceID='C:'" }
$boot = $os.LastBootUpTime
if ($boot -is [string]) {
    try { $boot = [Management.ManagementDateTimeConverter]::ToDateTime($boot) } catch {}
}
$uptime = (Get-Date) - $boot
$cpuName = (($cpu | Select-Object -First 1).Name -replace '\s+', ' ').Trim()
$cpuCores = ($cpu | Measure-Object NumberOfLogicalProcessors -Sum).Sum
$ramTotal = [double]$cs.TotalPhysicalMemory
$ramUsed = $ramTotal - ([double]$os.FreePhysicalMemory * 1KB)
$ramPercent = if ($ramTotal -gt 0) { [math]::Round($ramUsed * 100 / $ramTotal) } else { 0 }
$model = (($cs.Manufacturer, $cs.Model) -join ' ').Trim()
Write-Output "Hostname: $env:COMPUTERNAME"
Write-Output "OS: $($os.Caption)"
Write-Output "Kernel: $($os.Version) build $($os.BuildNumber)"
Write-Output "Arsitektur: $($os.OSArchitecture)"
Write-Output "Platform: $model"
Write-Output "Uptime: $([int]$uptime.TotalDays)d $($uptime.Hours)h $($uptime.Minutes)m"
Write-Output "CPU: $cpuCores core - $cpuName"
Write-Output "RAM: $([math]::Round($ramUsed/1GB,1))GB / $([math]::Round($ramTotal/1GB,1))GB ($ramPercent%)"
if ($disk -and $disk.Size) {
    $diskUsed = [double]$disk.Size - [double]$disk.FreeSpace
    $diskPercent = [math]::Round($diskUsed * 100 / [double]$disk.Size)
    Write-Output "Disk C: $([math]::Round($diskUsed/1GB,1))GB / $([math]::Round($disk.Size/1GB,1))GB ($diskPercent%)"
} else {
    Write-Output 'Disk C: unknown'
}
'''
    result, remote_os, port, username, rc = await ssh_exec_for_os(
        data, linux_info, windows_info
    )
    platform = (
        "Windows / PowerShell" if remote_os == "windows"
        else "Linux / Bash" if remote_os == "linux"
        else "Tidak terdeteksi"
    )
    endpoint = f"{data['vps_ip']}:{port or data.get('vps_port')}"
    login_user = username or data.get("vps_user", "-")

    if rc != 0 or not remote_os:
        return (
            "─────────────────────────────\n"
            "  ⚠️  SPESIFIKASI VPS\n"
            "─────────────────────────────\n\n"
            f"  🎯 {endpoint}\n"
            f"  👤 {login_user}\n\n"
            "  Spesifikasi tidak dapat dibaca.\n\n"
            f"  Detail: {result.strip()}\n\n"
            "─────────────────────────────"
        )

    specs = {}
    for line in result.splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            specs[key.strip()] = value.strip() or "-"

    def spec(name: str) -> str:
        return specs.get(name, "-")

    platform_name = (
        spec("Platform") if remote_os == "windows" else spec("Virtualisasi")
    )
    platform_label = "Platform" if remote_os == "windows" else "Virtualisasi"
    disk_label = "Disk C" if remote_os == "windows" else "Disk /"
    status_lines = [
        "  ⏱️  STATUS",
        f"  • Uptime: {spec('Uptime')}",
    ]
    if remote_os == "linux":
        status_lines.append(f"  • Load: {spec('Load')}")

    return "\n".join([
        "─────────────────────────────",
        "  📊  SPESIFIKASI VPS",
        "─────────────────────────────",
        "",
        "  🔗  KONEKSI",
        f"  • Alamat: {endpoint}",
        f"  • Sistem: {platform}",
        f"  • User: {login_user}",
        "",
        "  🖥️  SISTEM OPERASI",
        f"  • Hostname: {spec('Hostname')}",
        f"  • OS: {spec('OS')}",
        f"  • Kernel: {spec('Kernel')}",
        f"  • Arsitektur: {spec('Arsitektur')}",
        f"  • {platform_label}: {platform_name}",
        "",
        "  ⚙️  HARDWARE",
        f"  • CPU: {spec('CPU')}",
        f"  • RAM: {spec('RAM')}",
        f"  • {disk_label}: {spec(disk_label)}",
        "",
        *status_lines,
        "",
        "  ✅ Spesifikasi berhasil dibaca",
        "─────────────────────────────",
    ])

# ============ OS Install Flow ============

async def select_os_category(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Show OS options."""
    query = update.callback_query
    await query.answer()
    data = context.user_data
    category = query.data

    if category == "cat_windows":
        keyboard = [[InlineKeyboardButton(v["name"], callback_data=f"os_{k}")] for k, v in WINDOWS_OPTIONS.items()]
        keyboard.append([InlineKeyboardButton("◀️ Kembali", callback_data="act_back_menu")])
        await query.edit_message_text("Pilih Windows:", reply_markup=InlineKeyboardMarkup(keyboard))
    elif category == "cat_linux":
        keyboard = [[InlineKeyboardButton(v["name"], callback_data=f"os_{k}")] for k, v in LINUX_OPTIONS.items()]
        keyboard.append([InlineKeyboardButton("◀️ Kembali", callback_data="act_back_menu")])
        await query.edit_message_text("Pilih Linux:", reply_markup=InlineKeyboardMarkup(keyboard))
    elif category == "act_back_menu":
        await query.edit_message_text(
            get_vps_info_text(data) + "\n\n  Pilih aksi:",
            reply_markup=get_action_keyboard(),
        )
        return SELECT_VPS_ACTION
    return SELECT_OS


async def select_os(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle OS selection."""
    query = update.callback_query
    await query.answer()
    os_key = query.data.replace("os_", "")

    if os_key in WINDOWS_OPTIONS:
        context.user_data["os_name"] = WINDOWS_OPTIONS[os_key]["name"]
        context.user_data["os_cmd"] = WINDOWS_OPTIONS[os_key]["cmd"]
        context.user_data["os_type"] = "windows"
        context.user_data["os_engine"] = "bin456789"
        keyboard = [[InlineKeyboardButton(v, callback_data=f"lang_{k}")] for k, v in LANG_OPTIONS.items()]
        await query.edit_message_text(f"OS: {context.user_data['os_name']}\n\nPilih bahasa:", reply_markup=InlineKeyboardMarkup(keyboard))
        return SELECT_LANG
    elif os_key in LINUX_OPTIONS:
        context.user_data["os_name"] = LINUX_OPTIONS[os_key]["name"]
        context.user_data["os_cmd"] = LINUX_OPTIONS[os_key]["cmd"]
        context.user_data["os_type"] = "linux"
        context.user_data["os_engine"] = LINUX_OPTIONS[os_key]["engine"]
        context.user_data["lang"] = ""
        return await show_confirm(query, context)
    return SELECT_OS


async def select_lang(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle language selection."""
    query = update.callback_query
    await query.answer()
    context.user_data["lang"] = query.data.replace("lang_", "")
    return await show_confirm(query, context)


async def show_confirm(query, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Show confirmation."""
    data = context.user_data
    os_type = data["os_type"]
    summary = (
        "─────────────────────────────\n"
        "  ⚠️  KONFIRMASI REINSTALL\n"
        "─────────────────────────────\n\n"
        f"  🎯 {data['vps_ip']}:{data['vps_port']}\n"
        f"  📦 {data['os_name']}\n"
    )
    if data.get("lang"):
        summary += f"  🌐 {LANG_OPTIONS.get(data['lang'], '')}\n"
    saved_port = int(data.get("vps_port") or FALLBACK_SSH_PORT)
    ssh_summary = (
        f"{saved_port} (tersimpan) + 22/22022"
        if saved_port not in (FALLBACK_SSH_PORT, PRIMARY_SSH_PORT)
        else "22 (utama) / 22022 (fallback)"
    )
    if os_type == "windows":
        windows_login_user = ensure_windows_login_user(query.from_user.id, data)
        summary += (
            f"\n  🔑 Login akhir: {windows_login_user} / {WINDOWS_INSTALL_PASSWORD}\n"
            "  🛡 Administrator dinonaktifkan setelah akun baru terverifikasi\n"
            f"  🔐 SSH: {ssh_summary}\n"
            "  🖥️ RDP: 3389\n"
        )
    else:
        summary += (
            "\n  🔑 Login: root / Digicore@1\n"
            f"  🔐 SSH: {ssh_summary}\n"
        )
    summary += "\n  ⚠️ SEMUA DATA AKAN DIHAPUS!\n"

    keyboard = [
        [InlineKeyboardButton("✅ YA, INSTALL!", callback_data="confirm_yes"),
         InlineKeyboardButton("❌ BATAL", callback_data="confirm_no")]
    ]
    await query.edit_message_text(summary, reply_markup=InlineKeyboardMarkup(keyboard))
    return CONFIRM



def build_install_progress_text(
    job: dict,
    phase: str,
    progress: int,
    elapsed_seconds: int = 0,
) -> str:
    """Render the original loading design while the persistent job runs."""
    phase_rows = {
        "queued": (
            "  ○ SSH Connection      WAITING",
            "  ○ Download Script     WAITING",
            "  ○ Run Installer       WAITING",
        ),
        "connecting": (
            "  ◐ SSH Connection      CONNECTING",
            "  ○ Download Script     WAITING",
            "  ○ Run Installer       WAITING",
        ),
        "downloading": (
            "  ● SSH Connection      DONE",
            "  ◐ Download Script     DOWNLOADING",
            "  ○ Run Installer       WAITING",
        ),
        "launching": (
            "  ● SSH Connection      DONE",
            "  ● Download Script     DONE",
            "  ◐ Run Installer       RUNNING",
        ),
        "monitoring": (
            "  ● SSH Connection      DONE",
            "  ● Download Script     DONE",
            "  ● Run Installer       DONE",
            "  ◐ Installing OS       IN PROGRESS",
            "  ○ Final Check         WAITING",
        ),
    }
    rows = phase_rows.get(phase, phase_rows["queued"])
    stage = JOB_STAGE_NUMBERS.get(phase, 0)
    # The upstream installer exposes phases, not trustworthy byte-level progress.
    # Keep the classic bar as a stage indicator without claiming a fake ETA.
    display_progress = {
        "queued": 0,
        "connecting": 10,
        "downloading": 25,
        "launching": 40,
        "monitoring": 75,
    }.get(phase, 0)
    filled = min(18, int(display_progress / 5.5))
    bar = "█" * filled + "░" * (18 - filled)

    timing = ""
    if phase == "monitoring":
        elapsed_minutes = max(0, int(elapsed_seconds / 60))
        timing = (
            f"\n  ⏱ Berjalan: {elapsed_minutes} menit\n"
            "  ℹ️ Menunggu verifikasi final otomatis\n"
        )

    return (
        "─────────────────────────────\n"
        "  ⚙️  OS Installation Service\n"
        "─────────────────────────────\n\n"
        f"  🎯 {job['vps_ip']}\n"
        f"  📦 {job['os_name']}\n\n"
        "─────────────────────────────\n\n"
        + "\n".join(rows) + "\n\n"
        f"  ┃{bar}┃ Tahap {stage}/5\n"
        f"{timing}\n"
        "─────────────────────────────"
    )


async def report_reinstall_stage(
    application: Application,
    job_id: str,
    phase: str,
    progress: int,
    elapsed_seconds: int = 0,
) -> None:
    fields = {"status": phase, "progress": progress}
    if phase == "launching":
        fields["launch_attempted"] = True
    job = update_reinstall_job(job_id, **fields)
    if job:
        await edit_job_progress(
            application,
            job_id,
            build_install_progress_text(job, phase, progress, elapsed_seconds),
        )


async def edit_job_progress(application: Application, job_id: str, text: str) -> None:
    """Update the original confirmation message, falling back to a new message."""
    job = get_reinstall_job(job_id)
    if not job:
        return
    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("📋 Lihat Reinstall Jobs", callback_data="jobs_list")],
        [InlineKeyboardButton("🏠 Menu Utama", callback_data="jobs_home")],
    ])
    try:
        await application.bot.edit_message_text(
            chat_id=int(job["chat_id"]),
            message_id=int(job["message_id"]),
            text=text,
            reply_markup=markup,
        )
    except Exception as exc:
        if "Message is not modified" in str(exc):
            return
        try:
            sent = await application.bot.send_message(
                chat_id=int(job["chat_id"]),
                text=text,
                reply_markup=markup,
            )
            update_reinstall_job(job_id, message_id=sent.message_id)
        except Exception as send_exc:
            logger.warning("Could not send progress for job %s: %s", job_id, send_exc)


def _download_asset(url: str, expected_sha256: str = "", max_bytes: int = 8 * 1024 * 1024) -> bytes:
    """Download a small pinned installer asset and cache it in memory."""
    cache_key = (url, expected_sha256)
    with _ASSET_CACHE_LOCK:
        cached = _ASSET_CACHE.get(cache_key)
    if cached is not None:
        return cached

    request = urllib.request.Request(url, headers={"User-Agent": "reinstallos-bot/2"})
    with urllib.request.urlopen(request, timeout=45) as response:
        data = response.read(max_bytes + 1)
    if not data or len(data) > max_bytes:
        raise RuntimeError(f"Installer asset tidak valid/terlalu besar: {url}")
    digest = hashlib.sha256(data).hexdigest()
    if expected_sha256 and digest.lower() != expected_sha256.lower():
        raise RuntimeError(f"Checksum installer asset tidak sesuai: {url}")
    with _ASSET_CACHE_LOCK:
        _ASSET_CACHE[cache_key] = data
    return data


def _load_cygwin_setup_asset() -> bytes:
    """Load the pinned official Cygwin bootstrap without a job-time download."""
    try:
        with open(CYGWIN_SETUP_ASSET, "rb") as asset_file:
            data = asset_file.read(CYGWIN_SETUP_BYTES + 1)
    except OSError as exc:
        raise RuntimeError(f"Aset Cygwin lokal tidak tersedia: {exc}") from exc
    if len(data) != CYGWIN_SETUP_BYTES or not data.startswith(b"MZ"):
        raise RuntimeError("Aset Cygwin lokal memiliki ukuran/format tidak valid")
    digest = hashlib.sha256(data).hexdigest()
    if not hmac.compare_digest(digest.lower(), CYGWIN_SETUP_SHA256.lower()):
        raise RuntimeError("Checksum aset Cygwin lokal tidak sesuai")
    return data


def _windows_openssh_trans_snippet(extra_ssh_port: int = 0) -> str:
    """Code inserted into trans.sh, retaining an optional custom SSH port."""
    try:
        extra_port = int(extra_ssh_port or 0)
    except (TypeError, ValueError):
        extra_port = 0
    if extra_port in (FALLBACK_SSH_PORT, PRIMARY_SSH_PORT) or not (1 <= extra_port <= 65535):
        extra_port = 0
    extra_config = f"        'Port {extra_port}'\n" if extra_port else ""
    extra_rule = (
        f"        @{{Name='ReinstallOS-SSH-{extra_port}'; Port={extra_port}}},\n"
        if extra_port else ""
    )
    extra_condition = f" -or {extra_port} -notin $listening" if extra_port else ""
    ready_ports = f"22,22022,{extra_port}" if extra_port else "22,22022"
    snippet = r'''
    # ReinstallOS: provision final Windows OpenSSH without relying on first-boot downloads.
    if [ -f /configs/windows-openssh.zip ]; then
        rm -rf "$os_dir/Program Files/OpenSSH-Win64"
        mkdir -p "$os_dir/Program Files"
        unzip -o /configs/windows-openssh.zip -d "$os_dir/Program Files"

        cat >"$os_dir/windows-enable-openssh.ps1" <<'REINSTALLOS_PS1'
$ErrorActionPreference = 'Stop'
$InstallDir = 'C:\Program Files\OpenSSH-Win64'
$ConfigDir = 'C:\ProgramData\ssh'
$LogFile = 'C:\reinstallos-openssh.log'
try {
    "$(Get-Date -Format o) configuring OpenSSH" | Out-File -FilePath $LogFile -Append -Encoding ascii
    if (-not (Test-Path "$InstallDir\sshd.exe")) { throw 'Bundled sshd.exe is missing' }

    $service = Get-Service -Name sshd -ErrorAction SilentlyContinue
    if (-not $service) {
        Push-Location $InstallDir
        try {
            & powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$InstallDir\install-sshd.ps1"
            if ($LASTEXITCODE -ne 0) { throw "install-sshd.ps1 exit $LASTEXITCODE" }
        } finally {
            Pop-Location
        }
    }

    New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null
    $config = Join-Path $ConfigDir 'sshd_config'
    if (-not (Test-Path $config)) {
        Copy-Item "$InstallDir\sshd_config_default" $config -Force
    }
    $filtered = @(Get-Content $config | Where-Object {
        $_ -notmatch '^\s*Port\s+' -and $_ -notmatch '^\s*PasswordAuthentication\s+'
    })
    @(
        'Port 22022'
        'Port 22'
__REINSTALLOS_EXTRA_CONFIG__        'PasswordAuthentication yes'
    ) + $filtered | Set-Content -Path $config -Encoding ascii

    # Older Windows releases do not generate host keys automatically, and
    # sshd running as SYSTEM rejects keys created with inherited user ACLs.
    & "$InstallDir\ssh-keygen.exe" -A
    if ($LASTEXITCODE -ne 0) { throw "ssh-keygen.exe exit $LASTEXITCODE" }
    $fixHostPermissions = "$InstallDir\FixHostFilePermissions.ps1"
    if (Test-Path $fixHostPermissions) {
        & $fixHostPermissions -Confirm:$false | Out-Null
    }

    New-Item -Path 'HKLM:\SOFTWARE\OpenSSH' -Force | Out-Null
    New-ItemProperty -Path 'HKLM:\SOFTWARE\OpenSSH' -Name DefaultShell `
        -Value 'C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe' `
        -PropertyType String -Force | Out-Null

    foreach ($rule in @(
        @{Name='ReinstallOS-SSH-22'; Port=22},
        @{Name='ReinstallOS-SSH-22022'; Port=22022},
__REINSTALLOS_EXTRA_RULE__        @{Name='ReinstallOS-RDP-3389'; Port=3389}
    )) {
        Remove-NetFirewallRule -Name $rule.Name -ErrorAction SilentlyContinue
        New-NetFirewallRule -Name $rule.Name -DisplayName $rule.Name -Enabled True `
            -Direction Inbound -Protocol TCP -Action Allow -LocalPort $rule.Port | Out-Null
    }

    Set-ItemProperty -Path 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server' `
        -Name fDenyTSConnections -Type DWord -Value 0
    Set-Service -Name TermService -StartupType Automatic -ErrorAction SilentlyContinue
    Start-Service -Name TermService -ErrorAction SilentlyContinue

    # The Microsoft service wrapper works on newer Windows, but on Server 2016
    # it can terminate with error 1067 even though sshd.exe itself is healthy.
    # Prefer the service and fall back to a SYSTEM startup task when necessary.
    $serviceStarted = $false
    try {
        Set-Service -Name sshd -StartupType Automatic
        Restart-Service -Name sshd -Force -ErrorAction Stop
        Start-Sleep -Seconds 3
        $serviceStarted = (Get-Service -Name sshd).Status -eq 'Running'
    } catch {
        "$(Get-Date -Format o) sshd service unavailable; using SYSTEM startup task: $($_.Exception.Message)" |
            Out-File -FilePath $LogFile -Append -Encoding ascii
    }

    if (-not $serviceStarted) {
        Stop-Service -Name sshd -Force -ErrorAction SilentlyContinue
        Set-Service -Name sshd -StartupType Disabled -ErrorAction SilentlyContinue
        $startScript = Join-Path $ConfigDir 'start-reinstallos-sshd.cmd'
        @(
            '@echo off'
            '"C:\Program Files\OpenSSH-Win64\sshd.exe"'
        ) | Set-Content -Path $startScript -Encoding ascii
        schtasks.exe /Create /TN ReinstallOS-SSHD /SC ONSTART /RU SYSTEM /RL HIGHEST `
            /F /TR $startScript | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "failed to create ReinstallOS-SSHD task" }
        schtasks.exe /Run /TN ReinstallOS-SSHD | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "failed to run ReinstallOS-SSHD task" }
        Start-Sleep -Seconds 5
    } else {
        cmd.exe /d /c 'schtasks.exe /Delete /TN ReinstallOS-SSHD /F >NUL 2>&1' | Out-Null
    }

    $listening = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue |
        Select-Object -ExpandProperty LocalPort
    if (22 -notin $listening -or 22022 -notin $listening__REINSTALLOS_EXTRA_CONDITION__) {
        throw "sshd is not listening on required ports; listening=$($listening -join ',')"
    }
    cmd.exe /d /c 'schtasks.exe /Delete /TN ReinstallOS-OpenSSH /F >NUL 2>&1' | Out-Null
    "$(Get-Date -Format o) OPENSSH_READY ports=__REINSTALLOS_READY_PORTS__ rdp=3389" |
        Out-File -FilePath $LogFile -Append -Encoding ascii
    exit 0
} catch {
    "$(Get-Date -Format o) OPENSSH_ERROR $($_.Exception.Message)" |
        Out-File -FilePath $LogFile -Append -Encoding ascii
    exit 1
}
REINSTALLOS_PS1

        cat >"$os_dir/windows-enable-openssh.cmd" <<'REINSTALLOS_CMD'
@echo off
schtasks.exe /Create /TN ReinstallOS-OpenSSH /SC ONSTART /RU SYSTEM /RL HIGHEST /F /TR "powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File C:\windows-enable-openssh.ps1" >>C:\reinstallos-openssh.log 2>&1
powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File C:\windows-enable-openssh.ps1 >NUL 2>&1
rem Never block Windows Setup: the startup task retries automatically on failure.
exit /b 0
REINSTALLOS_CMD
        unix2dos "$os_dir/windows-enable-openssh.ps1" "$os_dir/windows-enable-openssh.cmd"
        bats="$bats windows-enable-openssh.cmd"
    else
        error_and_exit "Missing /configs/windows-openssh.zip"
    fi
'''.strip("\n")
    return (snippet
        .replace("__REINSTALLOS_EXTRA_CONFIG__", extra_config)
        .replace("__REINSTALLOS_EXTRA_RULE__", extra_rule)
        .replace("__REINSTALLOS_EXTRA_CONDITION__", extra_condition)
        .replace("__REINSTALLOS_READY_PORTS__", ready_ports)
    )


def _upstream_script_version(payload: bytes, name: str) -> str:
    """Read the compatibility UUID shared by pinned reinstall/trans scripts."""
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise RuntimeError(f"Format {name} upstream tidak valid") from exc
    match = re.search(r"(?m)^SCRIPT_VERSION=([A-Za-z0-9-]+)\s*$", text)
    if not match:
        raise RuntimeError(f"SCRIPT_VERSION {name} upstream tidak ditemukan")
    return match.group(1)


def _pin_upstream_confhome(text: str, windows_batch: bool = False) -> str:
    """Force runtime downloads to the same immutable upstream commit."""
    pinned = REINSTALL_UPSTREAM_BASE_URL
    if windows_batch:
        main_line = "set confhome=https://raw.githubusercontent.com/bin456789/reinstall/main"
        china_line = "set confhome_cn=https://cnb.cool/bin456789/reinstall/-/git/raw/main"
        replacement = f"set confhome={pinned}"
        empty_china = "set confhome_cn="
    else:
        main_line = "confhome=https://raw.githubusercontent.com/bin456789/reinstall/main"
        china_line = "confhome_cn=https://cnb.cool/bin456789/reinstall/-/git/raw/main"
        replacement = f"confhome={pinned}"
        empty_china = "confhome_cn="
    if text.count(main_line) != 1 or text.count(china_line) != 1:
        raise RuntimeError("Sumber upstream berubah; pin commit dibatalkan dengan aman")
    return text.replace(main_line, replacement, 1).replace(
        china_line, empty_china, 1
    )


def build_patched_reinstall_script(upstream: bytes, extra_ssh_port: int = 0) -> bytes:
    """Pin upstream and inject OpenSSH before upstream rebuilds its initrd."""
    text = _pin_upstream_confhome(upstream.decode("utf-8"))
    needle = "    chmod a+x $initrd_dir/trans.sh $initrd_dir/initrd-network.sh\n"
    if text.count(needle) != 1:
        raise RuntimeError("Format reinstall.sh upstream berubah; patch Windows dibatalkan dengan aman")

    snippet_b64 = base64.b64encode(
        _windows_openssh_trans_snippet(extra_ssh_port).encode()
    ).decode()
    hook = rf'''

    # ReinstallOS: bundle and inject final-Windows OpenSSH before initrd repacking.
    # Raw DD images are also mounted and passed through modify_windows by trans.sh.
    if [ "$distro" = windows ] || [ "$distro" = dd ]; then
        openssh_bundle="$(dirname "$THIS_SCRIPT")/reinstallos-openssh.zip"
        [ -s "$openssh_bundle" ] || error_and_exit "Missing $openssh_bundle"
        openssh_sha=$(openssl dgst -sha256 "$openssh_bundle" | awk '{{print $NF}}')
        [ "$openssh_sha" = "{WINDOWS_OPENSSH_SHA256}" ] || error_and_exit "Invalid OpenSSH bundle checksum"
        mkdir -p "$initrd_dir/configs"
        cp -f "$openssh_bundle" "$initrd_dir/configs/windows-openssh.zip"
        snippet_file="$tmp/reinstallos-windows-openssh.snippet"
        printf '%s' '{snippet_b64}' | openssl base64 -d -A >"$snippet_file"
        awk -v snippet="$snippet_file" '
            {{ print }}
            /^    bats=$/ && !inserted {{
                while ((getline line < snippet) > 0) print line
                close(snippet)
                inserted=1
            }}
            END {{ if (!inserted) exit 42 }}
        ' "$initrd_dir/trans.sh" >"$initrd_dir/trans.sh.reinstallos"
        mv "$initrd_dir/trans.sh.reinstallos" "$initrd_dir/trans.sh"
        chmod a+x "$initrd_dir/trans.sh"
        grep -q 'ReinstallOS: provision final Windows OpenSSH' "$initrd_dir/trans.sh" || \
            error_and_exit "Could not inject Windows OpenSSH provisioning"
    fi
'''
    return text.replace(needle, needle + hook, 1).encode("utf-8")


def build_patched_reinstall_batch(upstream: bytes) -> bytes:
    """Pin upstream and add a non-interactive scheduled-task download path."""
    text = _pin_upstream_confhome(
        upstream.decode("utf-8-sig"), windows_batch=True
    )
    needle = 'certutil -urlcache -f -split "%~1" "%~2" >nul'
    if text.count(needle) != 1:
        raise RuntimeError("Format reinstall.bat upstream berubah; patch Windows dibatalkan dengan aman")
    fallback = (
        'powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass '
        '-Command "(New-Object Net.WebClient).DownloadFile(\'%~1\',\'%~2\')" >nul 2>&1\r\n'
        'if not errorlevel 1 if exist "%~2" exit /b 0\r\n\r\n'
        + needle
    )
    return text.replace(needle, fallback, 1).encode("utf-8")


def _powershell_encoded(script: str) -> str:
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    return (
        "powershell.exe -NoLogo -NoProfile -NonInteractive "
        f"-ExecutionPolicy Bypass -EncodedCommand {encoded}"
    )


def _powershell_encoded_gzip(script: str) -> str:
    """Keep large generated scripts below the Windows command-line limit."""
    payload = base64.b64encode(
        gzip.compress(script.encode("utf-8"), compresslevel=9, mtime=0)
    ).decode("ascii")
    wrapper = r'''
$inputStream = New-Object IO.MemoryStream(,[Convert]::FromBase64String('__PAYLOAD__'))
$gzipStream = New-Object IO.Compression.GzipStream(
    $inputStream, [IO.Compression.CompressionMode]::Decompress
)
$reader = New-Object IO.StreamReader($gzipStream, [Text.Encoding]::UTF8)
try {
    $scriptBlock = [ScriptBlock]::Create($reader.ReadToEnd())
    & $scriptBlock
} finally {
    $reader.Dispose()
    $gzipStream.Dispose()
    $inputStream.Dispose()
}
'''.replace("__PAYLOAD__", payload)
    return _powershell_encoded(wrapper)


def _read_ssh_streams(stdout, stderr) -> tuple:
    output = stdout.read().decode("utf-8", errors="replace").strip()
    error = stderr.read().decode("utf-8", errors="replace").strip()
    try:
        rc = stdout.channel.recv_exit_status()
    except Exception:
        rc = 0
    return rc, output, error


def detect_remote_os_sync(ssh) -> str:
    """Return windows/linux using commands that do not trust the saved username."""
    try:
        _, stdout, stderr = ssh.exec_command(
            'cmd.exe /d /s /c "echo REINSTALLOS_OS_WINDOWS"', timeout=15
        )
        _, output, error = _read_ssh_streams(stdout, stderr)
        if "REINSTALLOS_OS_WINDOWS" in output or "REINSTALLOS_OS_WINDOWS" in error:
            return "windows"
    except Exception:
        pass
    try:
        _, stdout, stderr = ssh.exec_command(
            "sh -c 'printf REINSTALLOS_OS_LINUX'", timeout=15
        )
        _, output, error = _read_ssh_streams(stdout, stderr)
        if "REINSTALLOS_OS_LINUX" in output or "REINSTALLOS_OS_LINUX" in error:
            return "linux"
    except Exception:
        pass
    raise RuntimeError("OS remote tidak dapat dideteksi sebagai Linux atau Windows")


def _ordered_ssh_ports(preferred_port: int = 0) -> list:
    """Prefer the saved endpoint, then try 22, 22022, and UpCloud port 443."""
    ports = []
    try:
        preferred = int(preferred_port or 0)
    except (TypeError, ValueError):
        preferred = 0
    if 1 <= preferred <= 65535:
        ports.append(preferred)
    for port in SSH_ACCESS_PORTS:
        if port not in ports:
            ports.append(port)
    return ports


def _ssh_ports(data: dict) -> list:
    """Use the user's saved port first so blocked standard ports do not delay actions."""
    return _ordered_ssh_ports(data.get("vps_port", FALLBACK_SSH_PORT))


def _ssh_host_key_sha256(ssh) -> str:
    """Return the authenticated transport's host-key fingerprint."""
    transport = ssh.get_transport()
    key = transport.get_remote_server_key() if transport else None
    if key is None:
        raise RuntimeError("host key SSH tidak tersedia")
    digest = base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode("ascii")
    return "SHA256:" + digest.rstrip("=")


def _verify_connected_host_identity(data: dict, ssh, port: int, preferred_port: int) -> str:
    """Pin a saved endpoint and require that pin on every alternative port."""
    actual = _ssh_host_key_sha256(ssh)
    expected = str(data.get("ssh_host_key_sha256") or "").strip()
    if expected and not hmac.compare_digest(actual, expected):
        raise _HostKeyMismatchError(
            f"identitas host tidak cocok (diharapkan {expected}, diterima {actual})"
        )
    if not expected:
        if int(port) != int(preferred_port):
            raise RuntimeError(
                "identitas host belum tersimpan; port alternatif tidak boleh diadopsi"
            )
        data["ssh_host_key_sha256"] = actual
    return actual


def connect_target_sync(data: dict, timeout: int = 15) -> tuple:
    """Verify saved credentials on a pinned endpoint, then adopt it safely."""
    errors = []
    key_path = _safe_saved_key_path(data)
    username = str(data.get("vps_user") or "").strip()
    saved_password = str(data.get("vps_pass") or "")
    key_first = data.get("auth_type") == "bootstrap_key" or not saved_password
    ports = _ssh_ports(data)
    preferred_port = ports[0] if ports else 0
    saved_transport_failed = False

    methods = []
    if key_path and key_first:
        methods.append(("key", ""))
    if saved_password:
        methods.append(("password", saved_password))
    if key_path and not key_first:
        methods.append(("key", ""))
    if not username or not methods:
        raise RuntimeError("Identitas SSH tersimpan tidak lengkap")

    for port in ports:
        is_saved_port = port == preferred_port
        expected_host_key = str(data.get("ssh_host_key_sha256") or "").strip()
        if not is_saved_port and not expected_host_key:
            raise RuntimeError(
                "Identitas host belum tersimpan; port alternatif tidak dicoba agar host-key check tetap ketat"
            )
        stop_saved_port = False
        for method, password in methods:
            max_attempts = 3 if is_saved_port else 1
            for attempt in range(max_attempts):
                ssh = None
                try:
                    connect_kwargs = {"timeout": timeout}
                    if expected_host_key:
                        connect_kwargs["expected_host_key"] = expected_host_key
                    if method == "key":
                        ssh = _connect_with_key(
                            data["vps_ip"], port, username, key_path, **connect_kwargs
                        )
                    else:
                        ssh = _connect_with_credentials(
                            data["vps_ip"], port, username, password, **connect_kwargs
                        )
                    fingerprint = _verify_connected_host_identity(
                        data, ssh, port, preferred_port
                    )
                    remote_os = detect_remote_os_sync(ssh)
                    data["ssh_host_key_sha256"] = fingerprint
                    data["vps_port"] = int(port)
                    data["vps_user"] = username
                    return ssh, remote_os, port, username
                except Exception as exc:
                    errors.append(f"{username}@{port}/{method}: {str(exc)[:90]}")
                    connected_before_failure = ssh is not None
                    if ssh:
                        try:
                            ssh.close()
                        except Exception:
                            pass
                    if isinstance(exc, _HostKeyMismatchError):
                        raise RuntimeError(str(exc)[:300]) from exc
                    if connected_before_failure:
                        raise RuntimeError(
                            "Endpoint SSH terautentikasi tetapi command verifikasi gagal: "
                            + str(exc)[:180]
                        ) from exc
                    should_retry = (
                        is_saved_port
                        and attempt + 1 < max_attempts
                        and not isinstance(exc, paramiko.AuthenticationException)
                    )
                    if should_retry:
                        logger.info(
                            "Retrying saved SSH endpoint after transient failure: ip=%s port=%s user=%s error=%s",
                            data.get("vps_ip"), port, username, str(exc)[:120],
                        )
                        _time.sleep(0.75)
                        continue
                    if is_saved_port and not isinstance(
                        exc, paramiko.AuthenticationException
                    ):
                        saved_transport_failed = True
                        stop_saved_port = True
                        logger.warning(
                            "Saved SSH endpoint unavailable; trying alternative ports with the saved identity only: ip=%s port=%s user=%s error=%s",
                            data.get("vps_ip"), port, username, str(exc)[:120],
                        )
                    break
            if stop_saved_port:
                break

    if saved_transport_failed:
        raise RuntimeError(
            "Endpoint SSH tersimpan tidak stabil; port alternatif dengan kredensial tersimpan juga gagal: "
            + ("; ".join(errors[-4:]) or "tidak ada endpoint terautentikasi")
        )
    raise RuntimeError("; ".join(errors[-4:]) or "Tidak ada endpoint SSH yang dapat diakses")


def verify_exact_ssh_port_sync(data: dict, port: int) -> tuple:
    """Verify one exact port with only the saved identity and pinned host key."""
    errors = []
    username = str(data.get("vps_user") or "").strip()
    password = str(data.get("vps_pass") or "")
    key_path = _safe_saved_key_path(data)
    key_first = data.get("auth_type") == "bootstrap_key" or not password
    methods = []
    if key_path and key_first:
        methods.append("key")
    if password:
        methods.append("password")
    if key_path and not key_first:
        methods.append("key")
    if not username or not methods:
        return False, "", "", "identitas SSH tersimpan tidak lengkap"

    expected = str(data.get("ssh_host_key_sha256") or "").strip()
    for method in methods:
        ssh = None
        try:
            if method == "key":
                ssh = _connect_with_key(
                    data["vps_ip"],
                    int(port),
                    username,
                    key_path,
                    expected_host_key=expected,
                )
            else:
                ssh = _connect_with_credentials(
                    data["vps_ip"],
                    int(port),
                    username,
                    password,
                    expected_host_key=expected,
                )
            fingerprint = _ssh_host_key_sha256(ssh)
            if expected and fingerprint != expected:
                raise RuntimeError("identitas host port baru tidak cocok")
            remote_os = detect_remote_os_sync(ssh)
            data["ssh_host_key_sha256"] = fingerprint
            return True, remote_os, username, ""
        except Exception as exc:
            errors.append(f"{method}: {str(exc)[:160]}")
        finally:
            if ssh:
                try:
                    ssh.close()
                except Exception:
                    pass
    return False, "", "", "; ".join(errors)


def _sftp_put_bytes(ssh, remote_path: str, payload: bytes, mode: int = None) -> None:
    sftp = ssh.open_sftp()
    try:
        with sftp.file(remote_path, "wb") as remote:
            remote.write(payload)
        if mode is not None:
            sftp.chmod(remote_path, mode)
    finally:
        sftp.close()


def _requested_install_ssh_port(data: dict) -> int:
    """Retain a custom saved port (notably 443 on UpCloud trial VPS)."""
    try:
        port = int(data.get("vps_port", PRIMARY_SSH_PORT))
    except (TypeError, ValueError):
        port = PRIMARY_SSH_PORT
    return port if port not in (FALLBACK_SSH_PORT, PRIMARY_SSH_PORT) else PRIMARY_SSH_PORT


def _http_file_ready(url: str, expected_bytes: int, timeout: int = 6) -> bool:
    """Validate an optional regional mirror before selecting it for a job."""
    if not url:
        return False
    try:
        request = urllib.request.Request(
            url,
            method="HEAD",
            headers={"User-Agent": "reinstallos-bot/2"},
        )
        with urllib.request.urlopen(request, timeout=timeout) as response:
            length = int(response.headers.get("Content-Length") or 0)
            return response.status == 200 and length == int(expected_bytes)
    except Exception as exc:
        logger.warning("Regional mirror unavailable, using origin: %s", str(exc)[:160])
        return False


def _installer_arguments(data: dict) -> list:
    args = shlex.split(str(data["os_cmd"]))
    install_ssh_port = _requested_install_ssh_port(data)
    if data["os_type"] == "windows":
        selected_language = str(data.get("lang") or "en").lower()
        language = {"jp": "ja"}.get(selected_language, selected_language)
        dd_images = {
            "__WIN10_DD__": WINDOWS_10_DD_IMAGES,
            "__WIN11_DD__": WINDOWS_11_DD_IMAGES,
            "__WIN11_LTSC_DD__": WINDOWS_11_LTSC_DD_IMAGES,
            "__WIN2012_DD__": WINDOWS_2012_DD_IMAGES,
            "__WIN2016_DD__": WINDOWS_2016_DD_IMAGES,
            "__WIN2019_DD__": WINDOWS_2019_DD_IMAGES,
            "__WIN2022_DD__": WINDOWS_2022_DD_IMAGES,
        }
        use_ltsc_mirror = (
            "__WIN11_LTSC_DD__" in args
            and selected_language in ("en", "en-us")
            and _http_file_ready(
                WINDOWS_11_LTSC_EN_MIRROR_URL,
                WINDOWS_11_LTSC_EN_IMAGE_BYTES,
            )
        )
        resolved_args = []
        for item in args:
            if item == "__WIN11_LTSC_DD__" and use_ltsc_mirror:
                resolved_args.append(WINDOWS_11_LTSC_EN_MIRROR_URL)
                logger.info("Using validated regional mirror for Windows 11 LTSC English")
            elif item in dd_images:
                resolved_args.append(
                    dd_images[item].get(selected_language, dd_images[item]["en"])
                )
            else:
                resolved_args.append(item)
        args = resolved_args
        # The upstream parser accepts --lang for native `windows` installs, but
        # rejects it for `dd`.  DD language is already encoded by the selected
        # image URL, so passing --lang makes the installer exit immediately.
        if args and args[0].lower() == "windows":
            args.extend(["--lang", language])
        args.extend([
            "--username", WINDOWS_INSTALL_USER,
            "--password", WINDOWS_INSTALL_PASSWORD,
            "--ssh-port", str(install_ssh_port),
            "--rdp-port", "3389",
            "--allow-ping",
        ])
    else:
        args.extend([
            "--username", LINUX_INSTALL_USER,
            "--password", LINUX_INSTALL_PASSWORD,
            "--ssh-port", str(install_ssh_port),
        ])
    return args


def _prepare_installer_assets(
    target_windows: bool,
    extra_ssh_port: int = 0,
    source_windows: bool = False,
) -> tuple:
    """Prepare and validate every asset before launch state is persisted."""
    upstream_reinstall_sh = _download_asset(
        REINSTALL_SH_URL, max_bytes=512 * 1024
    )
    upstream_trans_sh = _download_asset(
        REINSTALL_TRANS_URL, max_bytes=512 * 1024
    )
    reinstall_version = _upstream_script_version(
        upstream_reinstall_sh, "reinstall.sh"
    )
    trans_version = _upstream_script_version(upstream_trans_sh, "trans.sh")
    if reinstall_version != trans_version:
        raise RuntimeError(
            "Versi upstream reinstall.sh dan trans.sh tidak cocok; installer belum dijalankan"
        )
    reinstall_sh = upstream_reinstall_sh
    reinstall_bat = build_patched_reinstall_batch(
        _download_asset(REINSTALL_BAT_URL, max_bytes=128 * 1024)
    )
    openssh_zip = b""
    if target_windows:
        reinstall_sh = build_patched_reinstall_script(reinstall_sh, extra_ssh_port)
        openssh_zip = _download_asset(
            WINDOWS_OPENSSH_URL,
            expected_sha256=WINDOWS_OPENSSH_SHA256,
            max_bytes=8 * 1024 * 1024,
        )
    cygwin_setup = _load_cygwin_setup_asset() if source_windows else b""
    return reinstall_sh, reinstall_bat, openssh_zip, cygwin_setup


def _launch_from_linux(ssh, data: dict, reinstall_sh: bytes, openssh_zip: bytes) -> str:
    remote_dir = "/tmp/reinstallos-installer"
    _, stdout, stderr = ssh.exec_command(f"rm -rf {remote_dir}; mkdir -m 700 {remote_dir}", timeout=30)
    rc, _, error = _read_ssh_streams(stdout, stderr)
    if rc != 0:
        raise RuntimeError(f"Gagal membuat direktori installer: {error[:300]}")
    _sftp_put_bytes(ssh, f"{remote_dir}/reinstall.sh", reinstall_sh, 0o700)
    if openssh_zip:
        _sftp_put_bytes(ssh, f"{remote_dir}/reinstallos-openssh.zip", openssh_zip, 0o600)

    argv = ["bash", f"{remote_dir}/reinstall.sh", *_installer_arguments(data)]
    exit_file = f"{remote_dir}/exit.code"
    command = (
        f"{shlex.join(argv)}; rc=$?; "
        f"if [ \"$rc\" -eq 0 ]; then reboot; "
        f"else printf '%s\\n' \"$rc\" >{exit_file}; exit \"$rc\"; fi"
    )
    launch_command = (
        "nohup sh -c " + shlex.quote(command) +
        f" </dev/null >{remote_dir}/installer.log 2>&1 & echo $!"
    )
    _, stdout, stderr = ssh.exec_command(launch_command, timeout=30)
    _, output, error = _read_ssh_streams(stdout, stderr)
    pid_text = output.splitlines()
    if not pid_text or not pid_text[-1].isdigit():
        raise RuntimeError(error[:300] or "PID installer Linux tidak diterima")

    pid = pid_text[-1]
    _time.sleep(2)
    health_command = (
        f"if [ -f {exit_file} ]; then printf 'FAILED:'; cat {exit_file}; "
        f"elif kill -0 {pid} 2>/dev/null; then printf RUNNING; "
        "else printf UNKNOWN; fi"
    )
    try:
        _, stdout, stderr = ssh.exec_command(health_command, timeout=15)
        _, health, health_error = _read_ssh_streams(stdout, stderr)
    except Exception:
        # A connection drop can mean the successful installer already rebooted.
        return pid
    if health.startswith("FAILED:"):
        exit_code = health.split(":", 1)[1].strip() or "unknown"
        raise RuntimeError(
            f"Installer berhenti segera dengan exit code {exit_code}; "
            f"lihat {remote_dir}/installer.log"
        )
    if health != "RUNNING":
        raise RuntimeError(
            "Status proses installer tidak dapat dikonfirmasi; installer tidak dimonitor sebagai berjalan"
        )
    return pid


def _launch_from_windows(
    ssh,
    data: dict,
    reinstall_sh: bytes,
    reinstall_bat: bytes,
    openssh_zip: bytes,
    cygwin_setup: bytes,
) -> str:
    # Upstream uses certutil for this bootstrap download, which can fail with
    # Access Denied in a non-interactive scheduled task. Stage the already
    # validated, repository-pinned official Cygwin setup over SFTP instead.
    if (
        len(cygwin_setup) != CYGWIN_SETUP_BYTES
        or not cygwin_setup.startswith(b"MZ")
        or not hmac.compare_digest(
            hashlib.sha256(cygwin_setup).hexdigest().lower(),
            CYGWIN_SETUP_SHA256.lower(),
        )
    ):
        raise RuntimeError("Bootstrap Cygwin Windows lokal tidak valid")

    remote_dir_cmd = r"C:\ProgramData\ReinstallOS"
    _, stdout, stderr = ssh.exec_command(
        f'cmd.exe /d /s /c "if not exist {remote_dir_cmd} mkdir {remote_dir_cmd}"',
        timeout=30,
    )
    rc, _, error = _read_ssh_streams(stdout, stderr)
    if rc != 0:
        raise RuntimeError(f"Gagal membuat direktori installer Windows: {error[:300]}")

    remote_dir_sftp = "C:/ProgramData/ReinstallOS"
    _sftp_put_bytes(ssh, f"{remote_dir_sftp}/reinstall.bat", reinstall_bat)
    _sftp_put_bytes(ssh, f"{remote_dir_sftp}/reinstall.sh", reinstall_sh)
    _sftp_put_bytes(ssh, f"{remote_dir_sftp}/geoip", b"loc=US\r\n")
    _sftp_put_bytes(ssh, f"{remote_dir_sftp}/setup-x86_64.exe", cygwin_setup)
    if openssh_zip:
        _sftp_put_bytes(ssh, f"{remote_dir_sftp}/reinstallos-openssh.zip", openssh_zip)

    cmd_args = subprocess.list2cmdline(_installer_arguments(data))
    runner = (
        "@echo off\r\n"
        f"cd /d {remote_dir_cmd}\r\n"
        f"call reinstall.bat {cmd_args} >>installer.log 2>&1\r\n"
        "if errorlevel 1 exit /b %errorlevel%\r\n"
        "schtasks.exe /Delete /TN ReinstallOS-Installer /F >nul 2>&1\r\n"
        "shutdown.exe /r /t 0 /f\r\n"
    ).encode("utf-8")
    _sftp_put_bytes(ssh, f"{remote_dir_sftp}/run-install.cmd", runner)

    schedule = (
        'cmd.exe /d /s /c "'
        'schtasks.exe /Create /TN ReinstallOS-Installer /SC ONSTART /RU SYSTEM '
        f'/RL HIGHEST /F /TR {remote_dir_cmd}\\run-install.cmd && '
        'schtasks.exe /Run /TN ReinstallOS-Installer"'
    )
    _, stdout, stderr = ssh.exec_command(schedule, timeout=45)
    rc, output, error = _read_ssh_streams(stdout, stderr)
    if rc != 0:
        raise RuntimeError(error[:500] or output[:500] or "Scheduled Task installer gagal")
    return "windows-task"


def launch_reinstall_sync(
    data: dict,
    stage_callback=None,
    preflight_callback=None,
    launch_attempt_callback=None,
) -> tuple:
    """Authenticate and pin the source host before launching its installer."""
    def report(stage: str) -> None:
        if stage_callback:
            try:
                stage_callback(stage)
            except Exception as exc:
                logger.warning("Could not report reinstall stage %s: %s", stage, exc)

    ssh = None
    try:
        ssh, source_os, connected_port, connected_user = connect_target_sync(data, timeout=20)
        logger.info(
            "Reinstall preflight verified: ip=%s os=%s ssh_port=%s user=%s host_key=%s",
            data.get("vps_ip"), source_os, connected_port, connected_user,
            data.get("ssh_host_key_sha256"),
        )
        if preflight_callback:
            preflight_callback(data)
        report("downloading")
        reinstall_sh, reinstall_bat, openssh_zip, cygwin_setup = _prepare_installer_assets(
            data.get("os_type") == "windows",
            _requested_install_ssh_port(data),
            source_windows=(source_os == "windows"),
        )
        if launch_attempt_callback:
            launch_attempt_callback()
        report("launching")
        if source_os == "windows":
            token = _launch_from_windows(
                ssh, data, reinstall_sh, reinstall_bat, openssh_zip, cygwin_setup
            )
        else:
            token = _launch_from_linux(ssh, data, reinstall_sh, openssh_zip)
        return True, token
    except Exception as exc:
        return False, str(exc)[:500]
    finally:
        if ssh:
            try:
                ssh.close()
            except Exception:
                pass

def _installer_log_error_summary(text: str) -> str:
    """Extract a short non-secret error from a target-side installer log."""
    clean = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", str(text or ""))
    candidates = []
    for raw_line in clean.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        if not line or re.search(r"(?i)(password|passwd|--password|token|secret)", line):
            continue
        if re.search(
            r"(?i)(error|failed|outdated|not found|invalid|denied|mismatch)",
            line,
        ):
            candidates.append(line[:180])
    if not candidates:
        return ""
    # Preserve order while removing repeated color/header lines.
    unique = list(dict.fromkeys(candidates[-4:]))
    return " | ".join(unique)[:400]


def probe_source_installer_status_sync(job: dict) -> tuple:
    """Read detached installer state while the authenticated source OS remains up."""
    credentials = find_job_vps_credentials(job)
    if not credentials:
        return "UNKNOWN", "Kredensial OS sumber tidak tersedia"
    token = str(job.get("target_pid") or "").strip()
    if not token:
        return "UNKNOWN", "Token proses installer tidak tersedia"
    ssh = None
    try:
        ssh, source_os, _, _ = connect_target_sync(credentials, timeout=12)
        if token.isdigit() and source_os == "linux":
            remote_dir = "/tmp/reinstallos-installer"
            command = (
                f"if [ -f {remote_dir}/exit.code ]; then "
                f"printf 'STATE:FAILED\\nCODE:'; head -n1 {remote_dir}/exit.code; "
                f"printf 'LOG_BEGIN\\n'; tail -n 120 {remote_dir}/installer.log 2>/dev/null; "
                f"printf '\\nLOG_END\\n'; "
                f"elif kill -0 {token} 2>/dev/null; then printf 'STATE:RUNNING\\n'; "
                "else printf 'STATE:STOPPED\\n'; fi"
            )
            _, stdout, stderr = ssh.exec_command(command, timeout=30)
            rc, output, error = _read_ssh_streams(stdout, stderr)
            if rc != 0:
                return "UNKNOWN", (error or output or "probe Linux gagal")[:300]
            if output.startswith("STATE:FAILED"):
                code_match = re.search(r"(?m)^CODE:([^\r\n]+)", output)
                log_match = re.search(r"LOG_BEGIN\n(.*?)\nLOG_END", output, re.S)
                code = code_match.group(1).strip() if code_match else "unknown"
                summary = _installer_log_error_summary(
                    log_match.group(1) if log_match else ""
                )
                detail = f"Installer sumber berhenti dengan exit code {code}."
                if summary:
                    detail += " Log: " + summary
                return "FAILED", detail[:500]
            if output.startswith("STATE:RUNNING"):
                return "RUNNING", ""
            return "STOPPED", "Proses installer sumber sudah berhenti tanpa exit.code"

        if token == "windows-task" and source_os == "windows":
            script = r'''
$task = Get-ScheduledTask -TaskName 'ReinstallOS-Installer' -ErrorAction SilentlyContinue
if (-not $task) { Write-Output 'STATE:UNKNOWN'; exit 0 }
$info = Get-ScheduledTaskInfo -TaskName 'ReinstallOS-Installer' -ErrorAction SilentlyContinue
if ($task.State -eq 'Running' -or $info.LastTaskResult -eq 267009) {
    Write-Output 'STATE:RUNNING'
} elseif ($info.LastTaskResult -ne 0) {
    Write-Output 'STATE:FAILED'
    Write-Output "CODE:$($info.LastTaskResult)"
    Write-Output 'LOG_BEGIN'
    Get-Content 'C:\ProgramData\ReinstallOS\installer.log' -Tail 120 -ErrorAction SilentlyContinue
    Write-Output 'LOG_END'
} else {
    Write-Output 'STATE:STOPPED'
}
'''
            _, stdout, stderr = ssh.exec_command(
                _powershell_encoded_gzip(script), timeout=45
            )
            rc, output, error = _read_ssh_streams(stdout, stderr)
            if rc != 0:
                return "UNKNOWN", (error or output or "probe Windows gagal")[:300]
            if output.startswith("STATE:FAILED"):
                code_match = re.search(r"(?m)^CODE:([^\r\n]+)", output)
                log_match = re.search(r"LOG_BEGIN\r?\n(.*?)\r?\nLOG_END", output, re.S)
                code = code_match.group(1).strip() if code_match else "unknown"
                summary = _installer_log_error_summary(
                    log_match.group(1) if log_match else ""
                )
                detail = f"Installer sumber berhenti dengan task result {code}."
                if summary:
                    detail += " Log: " + summary
                return "FAILED", detail[:500]
            if output.startswith("STATE:RUNNING"):
                return "RUNNING", ""
            return "STOPPED", "Scheduled Task installer sumber sudah berhenti"
        return "UNKNOWN", f"OS sumber/token tidak cocok: {source_os}/{token[:32]}"
    except Exception as exc:
        return "UNKNOWN", str(exc)[:300]
    finally:
        if ssh:
            try:
                ssh.close()
            except Exception:
                pass


async def is_port_open(ip: str, port: int, timeout: int = 5) -> bool:
    def probe():
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            return sock.connect_ex((ip, int(port))) == 0
        finally:
            sock.close()
    return await asyncio.to_thread(probe)


async def is_ssh_service_open(ip: str, port: int, timeout: int = 5) -> bool:
    """Require an SSH protocol banner; some providers accept TCP on closed ports."""
    def probe():
        try:
            with socket.create_connection((ip, int(port)), timeout=timeout) as sock:
                sock.settimeout(timeout)
                banner = sock.recv(255)
                return banner.startswith(b"SSH-")
        except OSError:
            return False
    return await asyncio.to_thread(probe)


async def check_vps_connectivity(vps_ip: str, preferred_ssh_port: int = 0) -> tuple:
    """Check ICMP, authenticated-protocol candidates, and RDP reachability."""
    proc = await asyncio.create_subprocess_exec(
        "ping", "-c", "3", "-W", "3", vps_ip,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    await proc.communicate()
    ping_ok = proc.returncode == 0
    try:
        custom_port = int(preferred_ssh_port or 0)
    except (TypeError, ValueError):
        custom_port = 0
    if custom_port in (FALLBACK_SSH_PORT, PRIMARY_SSH_PORT) or not (1 <= custom_port <= 65535):
        custom_port = 0
    probes = [
        is_ssh_service_open(vps_ip, FALLBACK_SSH_PORT, timeout=3),
        is_ssh_service_open(vps_ip, PRIMARY_SSH_PORT, timeout=3),
    ]
    if custom_port:
        probes.append(is_ssh_service_open(vps_ip, custom_port, timeout=3))
    probes.append(is_port_open(vps_ip, 3389, timeout=3))
    results = await asyncio.gather(*probes, return_exceptions=True)
    ssh_22_ok = results[0] is True
    ssh_22022_ok = results[1] is True
    if custom_port:
        custom_ok = results[2] is True
        rdp_ok = results[3] is True
    else:
        custom_ok = False
        rdp_ok = results[2] is True
    return ping_ok, ssh_22_ok, ssh_22022_ok, custom_port, custom_ok, rdp_ok


def get_connectivity_status_text(
    vps_ip: str,
    ping_ok: bool,
    ssh_22_ok: bool,
    ssh_22022_ok: bool,
    custom_port: int,
    custom_ok: bool,
    rdp_ok: bool,
) -> str:
    ping_txt = "✅ ONLINE" if ping_ok else "❌ OFFLINE"
    ssh_22_txt = "✅ OPEN" if ssh_22_ok else "❌ CLOSED"
    ssh_22022_txt = "✅ OPEN" if ssh_22022_ok else "❌ CLOSED"
    custom_txt = "✅ OPEN" if custom_ok else "❌ CLOSED"
    rdp_txt = "✅ OPEN" if rdp_ok else "❌ CLOSED"
    overall = (
        "✅ VPS ONLINE"
        if ping_ok or ssh_22_ok or ssh_22022_ok or custom_ok or rdp_ok
        else "❌ VPS OFFLINE"
    )
    custom_line = (
        f"  🔐 SSH {custom_port}:   {custom_txt}\n" if custom_port else ""
    )
    return (
        "─────────────────────────────\n"
        "  📡  VPS Status\n"
        "─────────────────────────────\n\n"
        f"  🎯 {vps_ip}\n"
        f"  {overall}\n\n"
        "─────────────────────────────\n"
        f"  🏓 Ping (ICMP): {ping_txt}\n"
        f"  🔐 SSH 22:      {ssh_22_txt}\n"
        f"  🔐 SSH 22022:   {ssh_22022_txt}\n"
        f"{custom_line}"
        f"  🖥️ RDP 3389:     {rdp_txt}\n"
        "─────────────────────────────"
    )


def linux_os_matches(requested_os: str, detected_os: str) -> bool:
    """Match the requested Linux family and major/version token."""
    requested = requested_os.lower()
    detected = detected_os.lower()
    family = requested.split()[0] if requested.split() else ""
    versions = re.findall(r"\d+(?:\.\d+)?", requested)
    return bool(family and family in detected and all(version in detected for version in versions))


def _connect_with_credentials(
    vps_ip: str,
    port: int,
    username: str,
    password: str,
    timeout: int = 12,
    expected_host_key: str = "",
):
    ssh = paramiko.SSHClient()
    _set_ssh_host_key_policy(ssh, expected_host_key)
    try:
        ssh.connect(
            vps_ip,
            port=int(port),
            username=username,
            password=password,
            timeout=timeout,
            banner_timeout=timeout,
            auth_timeout=timeout,
            allow_agent=False,
            look_for_keys=False,
        )
        return ssh
    except Exception:
        ssh.close()
        raise


def find_working_ssh_port_sync(
    vps_ip: str,
    username: str,
    password: str,
    expected_os: str,
    timeout: int = 12,
    preferred_port: int = 0,
    details: dict = None,
) -> tuple:
    """Return the first authenticated endpoint, preferring the saved port.

    A raw TCP accept is not enough because an upstream firewall/proxy may accept
    a connection without forwarding an SSH banner to the guest.
    """
    errors = []
    for port in _ordered_ssh_ports(preferred_port):
        ssh = None
        try:
            ssh = _connect_with_credentials(
                vps_ip, port, username, password, timeout=timeout
            )
            remote_os = detect_remote_os_sync(ssh)
            if remote_os != expected_os:
                raise RuntimeError(f"endpoint bukan {expected_os}")
            if details is not None:
                details["ssh_host_key_sha256"] = _ssh_host_key_sha256(ssh)
            return port, ""
        except Exception as exc:
            errors.append(f"SSH {port}: {str(exc)[:180]}")
        finally:
            if ssh:
                try:
                    ssh.close()
                except Exception:
                    pass
    return 0, "; ".join(errors)


def probe_linux_os_sync(vps_ip: str, preferred_port: int = 0) -> tuple:
    """Read live Linux identity, preferring the saved/custom SSH endpoint."""
    errors = []
    for port in _ordered_ssh_ports(preferred_port):
        for username in (LINUX_INSTALL_USER, "ubuntu", "debian"):
            ssh = None
            try:
                ssh = _connect_with_credentials(
                    vps_ip, port, username, LINUX_INSTALL_PASSWORD, timeout=10
                )
                if detect_remote_os_sync(ssh) != "linux":
                    raise RuntimeError("endpoint bukan Linux")
                _, stdout, stderr = ssh.exec_command(
                    "grep '^PRETTY_NAME=' /etc/os-release 2>/dev/null || true",
                    timeout=20,
                )
                _, output, error = _read_ssh_streams(stdout, stderr)
                for line in output.splitlines():
                    if line.startswith("PRETTY_NAME="):
                        detected = line.split("=", 1)[1].strip().strip("\"'")
                        if detected:
                            return True, "", detected[:200]
                raise RuntimeError(error[:200] or "PRETTY_NAME tidak ditemukan")
            except Exception as exc:
                errors.append(f"{username}@{port}: {str(exc)[:100]}")
            finally:
                if ssh:
                    try:
                        ssh.close()
                    except Exception:
                        pass
    return False, "; ".join(errors[-4:]), ""


def fix_linux_password_sync(vps_ip: str, preferred_port: int = 0) -> tuple:
    """Finalize Linux and retain 22, 22022, plus an optional custom SSH port."""
    default_passwords = [
        LINUX_INSTALL_PASSWORD, WINDOWS_INSTALL_PASSWORD,
        "Bolehtuh1", "LeitboGi0662",
        WINDOWS_IMAGE_PASSWORD, WINDOWS_IMAGE_PASSWORD.lower(), "",
    ]
    default_users = [LINUX_INSTALL_USER, "ubuntu", "debian"]
    last_error = "Tidak ada kredensial default installer yang berhasil"

    custom_port = 0
    try:
        candidate_port = int(preferred_port or 0)
        if candidate_port not in (FALLBACK_SSH_PORT, PRIMARY_SSH_PORT) and 1 <= candidate_port <= 65535:
            custom_port = candidate_port
    except (TypeError, ValueError):
        pass

    for port in _ordered_ssh_ports(preferred_port):
        for username in default_users:
            for password in default_passwords:
                ssh = None
                try:
                    ssh = _connect_with_credentials(vps_ip, port, username, password, timeout=10)
                    if detect_remote_os_sync(ssh) != "linux":
                        raise RuntimeError("endpoint bukan Linux")
                    fix_commands = r'''
set -eu
if [ "$(id -u)" -ne 0 ]; then
    SUDO="sudo"
else
    SUDO=""
fi
install_curl() {
    if command -v curl >/dev/null 2>&1; then
        return 0
    fi
    if command -v apt-get >/dev/null 2>&1; then
        for attempt in 1 2 3; do
            if $SUDO env DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=3 update -qq && \
               $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends curl ca-certificates; then
                return 0
            fi
            sleep 10
        done
        return 1
    fi
    if command -v dnf >/dev/null 2>&1; then
        $SUDO dnf -y install curl ca-certificates
        return
    fi
    if command -v yum >/dev/null 2>&1; then
        $SUDO yum -y install curl ca-certificates
        return
    fi
    echo 'Tidak ada package manager yang didukung untuk memasang curl' >&2
    return 1
}
install_growpart() {
    if command -v growpart >/dev/null 2>&1; then
        return 0
    fi
    if command -v apt-get >/dev/null 2>&1; then
        for attempt in 1 2 3; do
            if $SUDO env DEBIAN_FRONTEND=noninteractive apt-get -o Acquire::Retries=3 update -qq && \
               $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends cloud-guest-utils; then
                return 0
            fi
            sleep 10
        done
        return 1
    fi
    if command -v dnf >/dev/null 2>&1; then
        $SUDO dnf -y install cloud-utils-growpart
        return
    fi
    if command -v yum >/dev/null 2>&1; then
        $SUDO yum -y install cloud-utils-growpart
        return
    fi
    return 1
}
expand_root_disk() {
    root_source=$(findmnt -n -o SOURCE / | sed 's/\[.*$//')
    root_block=$(readlink -f "$root_source")
    root_fstype=$(findmnt -n -o FSTYPE /)
    [ -b "$root_block" ] || {
        echo "Root device tidak didukung: $root_source" >&2
        return 1
    }

    backing="$root_block"
    root_type=$(lsblk -ndo TYPE "$root_block" 2>/dev/null | head -n1)
    lvm_vg=""
    lvm_lv=""
    if [ "$root_type" = "lvm" ]; then
        command -v pvs >/dev/null 2>&1 && command -v lvs >/dev/null 2>&1 || {
            echo 'Perintah LVM tidak tersedia' >&2
            return 1
        }
        lvm_lv=$($SUDO lvs --noheadings -o lv_path | while IFS= read -r candidate; do
            candidate=$(printf '%s' "$candidate" | xargs)
            if [ -n "$candidate" ] && [ "$(readlink -f "$candidate")" = "$root_block" ]; then
                printf '%s\n' "$candidate"
                break
            fi
        done)
        [ -n "$lvm_lv" ] || {
            echo 'Logical volume root tidak ditemukan' >&2
            return 1
        }
        lvm_vg=$($SUDO lvs --noheadings -o vg_name "$lvm_lv" | xargs)
        backing=$($SUDO pvs --noheadings --separator '|' -o pv_name,vg_name | \
            awk -F'|' -v vg="$lvm_vg" '{gsub(/^[ \t]+|[ \t]+$/, "", $1); gsub(/^[ \t]+|[ \t]+$/, "", $2); if ($2 == vg) {print $1; exit}}')
        backing=$(readlink -f "$backing")
        [ -b "$backing" ] || {
            echo "Physical volume untuk root LVM tidak ditemukan" >&2
            return 1
        }
    fi

    backing_type=$(lsblk -ndo TYPE "$backing" 2>/dev/null | head -n1)
    if [ "$backing_type" = "part" ]; then
        parent_name=$(lsblk -ndo PKNAME "$backing" 2>/dev/null | head -n1)
        part_number=$(cat "/sys/class/block/$(basename "$backing")/partition" 2>/dev/null || true)
        disk="/dev/$parent_name"
        [ -b "$disk" ] && [ -n "$part_number" ] || {
            echo "Disk induk partisi root tidak ditemukan" >&2
            return 1
        }
        disk_size=$($SUDO blockdev --getsize64 "$disk")
        allocated=$($SUDO lsblk -bnro TYPE,SIZE "$disk" | awk '$1 == "part" {sum += $2} END {printf "%.0f", sum + 0}')
        unallocated=$((disk_size - allocated))
        allowed_gap=$((disk_size / 50))
        [ "$allowed_gap" -ge 1073741824 ] || allowed_gap=1073741824
        if [ "$unallocated" -gt "$allowed_gap" ]; then
            install_growpart || {
                echo 'growpart tidak dapat dipasang' >&2
                return 1
            }
            grow_rc=0
            grow_output=$($SUDO growpart "$disk" "$part_number" 2>&1) || grow_rc=$?
            if [ "$grow_rc" -ne 0 ] && ! printf '%s' "$grow_output" | grep -q '^NOCHANGE:'; then
                printf '%s\n' "$grow_output" >&2
                return 1
            fi
            $SUDO partprobe "$disk" >/dev/null 2>&1 || true
            $SUDO udevadm settle >/dev/null 2>&1 || true
        fi
    elif [ "$backing_type" = "disk" ]; then
        disk="$backing"
    else
        echo "Layout disk root tidak didukung: $backing_type" >&2
        return 1
    fi

    if [ "$root_type" = "lvm" ]; then
        $SUDO pvresize "$backing" >/dev/null
        free_extents=$($SUDO vgs --noheadings -o vg_free_count "$lvm_vg" | xargs)
        case "$free_extents" in
            ''|*[!0-9]*) echo 'Free extent LVM tidak dapat dibaca' >&2; return 1 ;;
        esac
        if [ "$free_extents" -gt 0 ]; then
            $SUDO lvextend -l +100%FREE "$lvm_lv" >/dev/null
        fi
    fi

    case "$root_fstype" in
        ext2|ext3|ext4) $SUDO resize2fs "$root_block" >/dev/null ;;
        xfs) $SUDO xfs_growfs / >/dev/null ;;
        btrfs) $SUDO btrfs filesystem resize max / >/dev/null ;;
        *) echo "Filesystem root tidak didukung: $root_fstype" >&2; return 1 ;;
    esac

    disk_size=$($SUDO blockdev --getsize64 "$disk")
    if [ "$backing_type" = "part" ]; then
        allocated=$($SUDO lsblk -bnro TYPE,SIZE "$disk" | awk '$1 == "part" {sum += $2} END {printf "%.0f", sum + 0}')
        unallocated=$((disk_size - allocated))
    else
        unallocated=0
    fi
    root_device_size=$($SUDO blockdev --getsize64 "$root_block")
    root_fs_size=$(df -B1 --output=size / | awk 'NR == 2 {print $1}')
    allowed_gap=$((disk_size / 50))
    [ "$allowed_gap" -ge 1073741824 ] || allowed_gap=1073741824
    fs_gap=$((root_device_size - root_fs_size))
    allowed_fs_gap=$((root_device_size / 20))
    [ "$allowed_fs_gap" -ge 1073741824 ] || allowed_fs_gap=1073741824
    [ "$unallocated" -le "$allowed_gap" ] && [ "$fs_gap" -le "$allowed_fs_gap" ] || {
        echo "Root disk belum maksimum: unallocated=$unallocated fs_gap=$fs_gap" >&2
        return 1
    }
    printf 'REINSTALLOS_DISK_READY\n'
}
install_curl
command -v curl >/dev/null 2>&1
expand_root_disk
printf '%s\n' 'root:Digicore@1' | $SUDO chpasswd
$SUDO mkdir -p /etc/ssh/sshd_config.d
if ! $SUDO grep -Eq '^[[:space:]]*Include[[:space:]]+/etc/ssh/sshd_config.d/\*\.conf' /etc/ssh/sshd_config; then
    printf '%s\n' 'Include /etc/ssh/sshd_config.d/*.conf' | $SUDO tee /tmp/reinstallos-sshd-include >/dev/null
    $SUDO sh -c 'cat /tmp/reinstallos-sshd-include /etc/ssh/sshd_config > /etc/ssh/sshd_config.reinstallos'
    $SUDO mv /etc/ssh/sshd_config.reinstallos /etc/ssh/sshd_config
fi
$SUDO tee /etc/ssh/sshd_config.d/99-reinstallos-access.conf >/dev/null <<'EOF'
Port 22022
Port 22
__REINSTALLOS_EXTRA_PORT_LINE__PermitRootLogin yes
PasswordAuthentication yes
EOF
$SUDO sshd -t
if command -v ufw >/dev/null 2>&1 && $SUDO ufw status 2>/dev/null | grep -qi '^Status: active'; then
    $SUDO ufw allow 22/tcp >/dev/null
    $SUDO ufw allow 22022/tcp >/dev/null
__REINSTALLOS_EXTRA_UFW__fi
if command -v firewall-cmd >/dev/null 2>&1 && $SUDO systemctl is-active --quiet firewalld; then
    $SUDO firewall-cmd --permanent --add-port=22/tcp >/dev/null
    $SUDO firewall-cmd --permanent --add-port=22022/tcp >/dev/null
__REINSTALLOS_EXTRA_FIREWALLD__    $SUDO firewall-cmd --reload >/dev/null
fi
if $SUDO systemctl is-active --quiet ssh.socket 2>/dev/null || $SUDO systemctl is-enabled --quiet ssh.socket 2>/dev/null; then
    $SUDO systemctl disable --now ssh.socket >/dev/null 2>&1 || true
fi
$SUDO systemctl enable ssh.service >/dev/null 2>&1 || $SUDO systemctl enable sshd.service >/dev/null 2>&1 || true
$SUDO systemctl restart ssh.service >/dev/null 2>&1 || $SUDO systemctl restart sshd.service >/dev/null 2>&1 || $SUDO service ssh restart >/dev/null
printf 'REINSTALLOS_CURL_READY\n'
printf 'REINSTALLOS_LINUX_READY\n'
grep '^PRETTY_NAME=' /etc/os-release 2>/dev/null || true
'''
                    if custom_port:
                        fix_commands = (fix_commands
                            .replace("__REINSTALLOS_EXTRA_PORT_LINE__", f"Port {custom_port}\n")
                            .replace("__REINSTALLOS_EXTRA_UFW__", f"    $SUDO ufw allow {custom_port}/tcp >/dev/null\n")
                            .replace("__REINSTALLOS_EXTRA_FIREWALLD__", f"    $SUDO firewall-cmd --permanent --add-port={custom_port}/tcp >/dev/null\n")
                        )
                    else:
                        fix_commands = (fix_commands
                            .replace("__REINSTALLOS_EXTRA_PORT_LINE__", "")
                            .replace("__REINSTALLOS_EXTRA_UFW__", "")
                            .replace("__REINSTALLOS_EXTRA_FIREWALLD__", "")
                        )
                    _, stdout, stderr = ssh.exec_command(fix_commands, timeout=600)
                    rc, output, error = _read_ssh_streams(stdout, stderr)
                    required_markers = {
                        "REINSTALLOS_CURL_READY",
                        "REINSTALLOS_DISK_READY",
                        "REINSTALLOS_LINUX_READY",
                    }
                    if rc != 0 or not required_markers.issubset(set(output.splitlines())):
                        raise RuntimeError(error[:300] or output[:300] or "konfigurasi disk/SSH/curl Linux gagal")
                    detected_os = ""
                    for line in output.splitlines():
                        if line.startswith("PRETTY_NAME="):
                            detected_os = line.split("=", 1)[1].strip().strip("\"'")
                            break
                except Exception as exc:
                    last_error = str(exc)[:300]
                    continue
                finally:
                    if ssh:
                        try:
                            ssh.close()
                        except Exception:
                            pass

                # Local sshd keeps both ports, but external access only needs one.
                # Verify a real SSH banner, authentication, and OS on 22 first;
                # use 22022 only when port 22 is unavailable.
                verified_port, verify_error = find_working_ssh_port_sync(
                    vps_ip,
                    LINUX_INSTALL_USER,
                    LINUX_INSTALL_PASSWORD,
                    "linux",
                    preferred_port=preferred_port,
                )
                if verified_port and detected_os:
                    return True, "", detected_os[:200]
                last_error = verify_error or "tidak ada endpoint SSH Linux yang dapat diautentikasi"
    return False, last_error, ""


def windows_os_matches(requested_os: str, detected_os: str) -> bool:
    requested = requested_os.lower()
    detected = detected_os.lower()
    if "server" in requested:
        years = re.findall(r"20\d{2}", requested)
        return "windows server" in detected and all(year in detected for year in years)
    versions = re.findall(r"windows\s+(10|11)", requested)
    if not versions or f"windows {versions[0]}" not in detected:
        return False
    if "enterprise ltsc" in requested:
        return "enterprise ltsc" in detected
    return True


def _windows_requires_chrome(os_name: str) -> bool:
    """Install Chrome only for the newest Windows 11 LTSC option."""
    return str(os_name or "") == WINDOWS_OPTIONS["win11ltsc"]["name"]


def _windows_chrome_powershell_blocks(install_chrome: bool) -> tuple:
    """Start the official Chrome MSI download early, then install and verify it."""
    if not install_chrome:
        return (
            "$chromeRequested = 0\n$chromeReady = 1\n",
            'Write-Output "CHROME_REQUESTED:0"\nWrite-Output "CHROME_READY:1"\n',
        )
    start = r'''
$chromeRequested = 1
$chromeReady = [int]($chromeRequested -eq 0)
$chromeVersion = ''
$chromeError = ''
$chromeClient = $null
$chromeDownloadTask = $null
$chromeRoot = Join-Path $env:ProgramData 'ReinstallOS'
$chromeInstaller = Join-Path $chromeRoot 'google-chrome-enterprise-x64.msi'
$chromeCandidates = @()
if ($env:ProgramFiles) {
    # The requested Enterprise payload is x64 and must be installed machine-wide.
    $chromeCandidates += Join-Path $env:ProgramFiles 'Google\Chrome\Application\chrome.exe'
}
if ($chromeRequested -eq 1) {
    $chromeExe = $chromeCandidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
    if ($chromeExe) {
        $chromeReady = 1
        $chromeVersion = (Get-Item -LiteralPath $chromeExe).VersionInfo.ProductVersion
    } else {
        try {
            New-Item -ItemType Directory -Path $chromeRoot -Force -ErrorAction Stop | Out-Null
            Remove-Item -LiteralPath $chromeInstaller -Force -ErrorAction SilentlyContinue
            [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
            $chromeClient = New-Object System.Net.WebClient
            $chromeClient.Headers['User-Agent'] = 'ReinstallOS Chrome Provisioner'
            $chromeDownloadTask = $chromeClient.DownloadFileTaskAsync(
                [Uri]'__REINSTALLOS_CHROME_MSI_URL__', $chromeInstaller
            )
        } catch {
            $chromeError = ($_.Exception.Message -replace '[\r\n]+', ' ')
        }
    }
}
'''.replace(
        "__REINSTALLOS_CHROME_REQUESTED__",
        "1" if install_chrome else "0",
    ).replace(
        "__REINSTALLOS_CHROME_MSI_URL__",
        CHROME_ENTERPRISE_MSI_URL.replace("'", "''"),
    )
    finish = r'''
if ($chromeRequested -eq 1 -and $chromeReady -ne 1) {
    try {
        if (-not $chromeDownloadTask) {
            if ($chromeError) { throw $chromeError }
            throw 'Download Chrome tidak dapat dimulai'
        }
        $downloadDeadline = [DateTime]::UtcNow.AddMinutes(5)
        while (-not $chromeDownloadTask.IsCompleted) {
            if ([DateTime]::UtcNow -ge $downloadDeadline) {
                $chromeClient.CancelAsync()
                throw 'Download Chrome melewati batas 5 menit'
            }
            Start-Sleep -Seconds 5
            Write-Output 'CHROME_DOWNLOAD_PENDING:1'
        }
        $chromeDownloadTask.GetAwaiter().GetResult()
        if (-not (Test-Path -LiteralPath $chromeInstaller)) { throw 'MSI Chrome tidak ditemukan' }
        $signature = Get-AuthenticodeSignature -FilePath $chromeInstaller
        $signer = [string]$signature.SignerCertificate.Subject
        if ($signature.Status -ne 'Valid' -or $signer -notmatch '(?i)(^|,\s*)CN=Google LLC(,|$)') {
            throw 'Tanda tangan MSI Chrome bukan Google LLC atau tidak valid'
        }
        $arguments = "/i `"$chromeInstaller`" /qn /norestart"
        $process = Start-Process -FilePath "$env:SystemRoot\System32\msiexec.exe" `
            -ArgumentList $arguments -PassThru -ErrorAction Stop
        if (-not $process.WaitForExit(180000)) {
            $process.Kill()
            throw 'Instalasi Chrome melewati batas 3 menit'
        }
        if ($process.ExitCode -notin @(0, 1641, 3010)) {
            throw "msiexec exit $($process.ExitCode)"
        }
        $chromeReady = 1
    } catch {
        $chromeError = ($_.Exception.Message -replace '[\r\n]+', ' ')
    } finally {
        if ($chromeClient) { $chromeClient.Dispose() }
        Remove-Item -LiteralPath $chromeInstaller -Force -ErrorAction SilentlyContinue
    }
}
if ($chromeRequested -eq 1 -and $chromeReady -eq 1) {
    try {
        $chromeExe = $chromeCandidates | Where-Object { $_ -and (Test-Path -LiteralPath $_) } | Select-Object -First 1
        if (-not $chromeExe) { throw 'chrome.exe tidak ditemukan setelah instalasi' }
        $chromeVersion = (Get-Item -LiteralPath $chromeExe).VersionInfo.ProductVersion
        if (-not $chromeVersion) { throw 'versi chrome.exe tidak dapat dibaca' }
        $commonDesktop = [Environment]::GetFolderPath('CommonDesktopDirectory')
        if (-not $commonDesktop) { throw 'Public Desktop tidak ditemukan' }
        $shortcutPath = Join-Path $commonDesktop 'Google Chrome.lnk'
        $shell = New-Object -ComObject WScript.Shell
        $shortcut = $shell.CreateShortcut($shortcutPath)
        $shortcut.TargetPath = $chromeExe
        $shortcut.WorkingDirectory = Split-Path -Parent $chromeExe
        $shortcut.IconLocation = "$chromeExe,0"
        $shortcut.Save()
        if (-not (Test-Path -LiteralPath $shortcutPath)) { throw 'shortcut Google Chrome gagal dibuat' }
    } catch {
        $chromeReady = 0
        $chromeError = ($_.Exception.Message -replace '[\r\n]+', ' ')
    }
}
Write-Output "CHROME_REQUESTED:$chromeRequested"
Write-Output "CHROME_READY:$chromeReady"
if ($chromeVersion) { Write-Output "CHROME_VERSION:$chromeVersion" }
if ($chromeError) { Write-Output "CHROME_ERROR:$chromeError" }
'''
    return start, finish


def _windows_power_powershell() -> str:
    """Disable guest sleep/hibernate and verify the active Windows power plan."""
    return r'''
$powerReady = 0
$powerError = ''
$powerSleepAc = -1
$powerSleepDc = -1
$powerHibernateAc = -1
$powerHibernateDc = -1
try {
    function Invoke-PowerCfg([string[]]$Arguments) {
        & "$env:SystemRoot\System32\powercfg.exe" @Arguments 2>&1 | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw "powercfg $($Arguments -join ' ') exit $LASTEXITCODE"
        }
    }
    function Get-PowerIndexes([string]$SettingAlias) {
        $query = & "$env:SystemRoot\System32\powercfg.exe" `
            /query SCHEME_CURRENT SUB_SLEEP $SettingAlias 2>&1 | Out-String
        if ($LASTEXITCODE -ne 0) { throw "powercfg query $SettingAlias gagal" }
        $values = @([regex]::Matches($query, '0x[0-9a-fA-F]{8}') |
            ForEach-Object { [Convert]::ToUInt32($_.Value.Substring(2), 16) })
        if ($values.Count -lt 2) { throw "nilai $SettingAlias tidak dapat dibaca" }
        return @($values[$values.Count - 2], $values[$values.Count - 1])
    }

    Invoke-PowerCfg -Arguments @('/change', 'standby-timeout-ac', '0')
    Invoke-PowerCfg -Arguments @('/change', 'standby-timeout-dc', '0')
    Invoke-PowerCfg -Arguments @('/change', 'hibernate-timeout-ac', '0')
    Invoke-PowerCfg -Arguments @('/change', 'hibernate-timeout-dc', '0')

    $sleepIndexes = @(Get-PowerIndexes 'STANDBYIDLE')
    $hibernateIndexes = @(Get-PowerIndexes 'HIBERNATEIDLE')
    $powerSleepAc = [UInt32]$sleepIndexes[0]
    $powerSleepDc = [UInt32]$sleepIndexes[1]
    $powerHibernateAc = [UInt32]$hibernateIndexes[0]
    $powerHibernateDc = [UInt32]$hibernateIndexes[1]
    if ($powerSleepAc -ne 0 -or $powerSleepDc -ne 0 -or
        $powerHibernateAc -ne 0 -or $powerHibernateDc -ne 0) {
        throw 'sleep atau hibernate masih memiliki timeout'
    }
    $powerReady = 1
} catch {
    $powerError = ($_.Exception.Message -replace '[\r\n]+', ' ')
}
Write-Output "POWER_READY:$powerReady"
Write-Output "POWER_SLEEP_AC_SECONDS:$powerSleepAc"
Write-Output "POWER_SLEEP_DC_SECONDS:$powerSleepDc"
Write-Output "POWER_HIBERNATE_AC_SECONDS:$powerHibernateAc"
Write-Output "POWER_HIBERNATE_DC_SECONDS:$powerHibernateDc"
if ($powerError) { Write-Output "POWER_ERROR:$powerError" }
'''


def _windows_branding_powershell() -> str:
    """Return an idempotent, narrowly scoped OEM/wallpaper cleanup script."""
    return r'''
$brandingReady = 0
$brandingError = ''
try {
    $brandName = '__REINSTALLOS_BRAND_NAME__'
    $oemPath = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\OEMInformation'
    $currentVersionPath = 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
    $desktopPath = 'HKCU:\Control Panel\Desktop'
    $backupDir = Join-Path $env:ProgramData 'ReinstallOS'
    $backupPath = Join-Path $backupDir 'branding-before-ITIL.json'

    New-Item -ItemType Directory -Path $backupDir -Force -ErrorAction Stop | Out-Null
    if (-not (Test-Path -LiteralPath $backupPath)) {
        $oemBefore = Get-ItemProperty -Path $oemPath -ErrorAction SilentlyContinue
        $versionBefore = Get-ItemProperty -Path $currentVersionPath -ErrorAction SilentlyContinue
        $desktopBefore = Get-ItemProperty -Path $desktopPath -ErrorAction SilentlyContinue
        [ordered]@{
            Manufacturer = [string]$oemBefore.Manufacturer
            SupportURL = [string]$oemBefore.SupportURL
            SupportPhone = [string]$oemBefore.SupportPhone
            SupportHours = [string]$oemBefore.SupportHours
            Logo = [string]$oemBefore.Logo
            RegisteredOwner = [string]$versionBefore.RegisteredOwner
            RegisteredOrganization = [string]$versionBefore.RegisteredOrganization
            Wallpaper = [string]$desktopBefore.Wallpaper
        } | ConvertTo-Json | Set-Content -LiteralPath $backupPath -Encoding UTF8 -ErrorAction Stop
    }

    New-Item -Path $oemPath -Force -ErrorAction Stop | Out-Null
    New-ItemProperty -Path $oemPath -Name 'Manufacturer' -Value $brandName -PropertyType String -Force -ErrorAction Stop | Out-Null
    foreach ($propertyName in @('SupportURL', 'SupportPhone', 'SupportHours', 'Logo')) {
        Remove-ItemProperty -Path $oemPath -Name $propertyName -ErrorAction SilentlyContinue
    }
    New-ItemProperty -Path $currentVersionPath -Name 'RegisteredOwner' -Value $brandName -PropertyType String -Force -ErrorAction Stop | Out-Null
    New-ItemProperty -Path $currentVersionPath -Name 'RegisteredOrganization' -Value $brandName -PropertyType String -Force -ErrorAction Stop | Out-Null

    $wallpaper = Join-Path $env:SystemRoot 'Web\Wallpaper\Windows\img0.jpg'
    if (-not (Test-Path -LiteralPath $wallpaper)) { $wallpaper = '' }
    foreach ($registryPath in @($desktopPath, 'Registry::HKEY_USERS\.DEFAULT\Control Panel\Desktop')) {
        New-Item -Path $registryPath -Force -ErrorAction Stop | Out-Null
        New-ItemProperty -Path $registryPath -Name 'Wallpaper' -Value $wallpaper -PropertyType String -Force -ErrorAction Stop | Out-Null
        New-ItemProperty -Path $registryPath -Name 'WallpaperStyle' -Value '10' -PropertyType String -Force -ErrorAction Stop | Out-Null
        New-ItemProperty -Path $registryPath -Name 'TileWallpaper' -Value '0' -PropertyType String -Force -ErrorAction Stop | Out-Null
    }
    $wallpaperCache = Join-Path $env:APPDATA 'Microsoft\Windows\Themes\TranscodedWallpaper'
    Remove-Item -LiteralPath $wallpaperCache -Force -ErrorAction SilentlyContinue

    $personalizationPath = 'HKLM:\SOFTWARE\Policies\Microsoft\Windows\Personalization'
    if (Test-Path -Path $personalizationPath) {
        $lockScreenImage = (Get-ItemProperty -Path $personalizationPath -Name 'LockScreenImage' -ErrorAction SilentlyContinue).LockScreenImage
        if ([string]$lockScreenImage -match '(?i)teddysun') {
            Remove-ItemProperty -Path $personalizationPath -Name 'LockScreenImage' -ErrorAction SilentlyContinue
        }
    }

    $brandingRoots = @(
        (Join-Path $env:PUBLIC 'Desktop'),
        (Join-Path $env:USERPROFILE 'Desktop'),
        (Join-Path $env:ProgramData 'Microsoft\Windows\Start Menu\Programs'),
        (Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs')
    )
    foreach ($root in $brandingRoots) {
        if (Test-Path -LiteralPath $root) {
            Get-ChildItem -LiteralPath $root -Force -Recurse -ErrorAction SilentlyContinue |
                Where-Object { $_.Name -match '(?i)teddysun' } |
                Remove-Item -Force -Recurse -ErrorAction SilentlyContinue
        }
    }

    $oemAfter = Get-ItemProperty -Path $oemPath -ErrorAction Stop
    $versionAfter = Get-ItemProperty -Path $currentVersionPath -ErrorAction Stop
    $wallpaperAfter = (Get-ItemProperty -Path $desktopPath -ErrorAction Stop).Wallpaper
    if ([string]$oemAfter.Manufacturer -ne $brandName) { throw 'Manufacturer belum berubah' }
    if ([string]$versionAfter.RegisteredOwner -ne $brandName) { throw 'RegisteredOwner belum berubah' }
    if ([string]$versionAfter.RegisteredOrganization -ne $brandName) { throw 'RegisteredOrganization belum berubah' }
    if ([string]$wallpaperAfter -match '(?i)teddysun') { throw 'Wallpaper lama masih aktif' }
    $brandingReady = 1
} catch {
    $brandingError = ($_.Exception.Message -replace '[\r\n]+', ' ')
}
Write-Output "BRANDING_READY:$brandingReady"
Write-Output "BRANDING_NAME:__REINSTALLOS_BRAND_NAME__"
if ($brandingError) { Write-Output "BRANDING_ERROR:$brandingError" }
'''.replace(
        "__REINSTALLOS_BRAND_NAME__",
        WINDOWS_BRAND_NAME.replace("'", "''"),
    )


def disable_windows_bootstrap_admin_sync(
    vps_ip: str,
    port: int,
    final_username: str,
) -> tuple:
    """Disable SID-500 only from a freshly authenticated replacement admin."""
    if not is_managed_windows_username(final_username):
        return False, "Username Windows final tidak valid"
    ssh = None
    try:
        ssh = _connect_with_credentials(
            vps_ip,
            int(port),
            final_username,
            WINDOWS_INSTALL_PASSWORD,
            timeout=15,
        )
        if detect_remote_os_sync(ssh) != "windows":
            raise RuntimeError("endpoint bukan Windows")
        script = r'''
$ErrorActionPreference = 'Stop'
$finalAccount = '__REINSTALLOS_FINAL_USERNAME__'
$accounts = if (Get-Command Get-CimInstance -ErrorAction SilentlyContinue) {
    @(Get-CimInstance Win32_UserAccount -Filter 'LocalAccount=True')
} else {
    @(Get-WmiObject Win32_UserAccount -Filter 'LocalAccount=True')
}
$final = $accounts | Where-Object { $_.Name -ieq $finalAccount } | Select-Object -First 1
$builtin = $accounts | Where-Object { [string]$_.SID -match '-500$' } | Select-Object -First 1
if (-not $final) { throw 'akun final tidak ditemukan' }
if (-not $builtin) { throw 'akun built-in SID-500 tidak ditemukan' }
if ([string]$final.SID -eq [string]$builtin.SID) { throw 'akun final masih SID-500' }

& net.exe user "$($builtin.Name)" /active:no 2>&1 | Out-Null
if ($LASTEXITCODE -ne 0) { throw "gagal menonaktifkan SID-500, exit $LASTEXITCODE" }

$accounts = if (Get-Command Get-CimInstance -ErrorAction SilentlyContinue) {
    @(Get-CimInstance Win32_UserAccount -Filter 'LocalAccount=True')
} else {
    @(Get-WmiObject Win32_UserAccount -Filter 'LocalAccount=True')
}
$final = $accounts | Where-Object { $_.Name -ieq $finalAccount } | Select-Object -First 1
$builtin = $accounts | Where-Object { [string]$_.SID -match '-500$' } | Select-Object -First 1
if (-not $final -or [bool]$final.Disabled) { throw 'akun final tidak aktif' }
if (-not [bool]$builtin.Disabled) { throw 'akun built-in masih aktif' }

function Resolve-LocalGroupName([string]$sidValue) {
    $sid = New-Object Security.Principal.SecurityIdentifier($sidValue)
    $account = $sid.Translate([Security.Principal.NTAccount]).Value
    return ($account -split '\\')[-1]
}
function Test-LocalGroupMember([string]$groupName, [string]$accountName) {
    $group = [ADSI]("WinNT://$env:COMPUTERNAME/$groupName,group")
    $names = @($group.psbase.Invoke('Members')) | ForEach-Object {
        $_.GetType().InvokeMember('Name', 'GetProperty', $null, $_, $null)
    }
    return [bool]($names | Where-Object { $_ -ieq $accountName })
}
$adminReady = Test-LocalGroupMember (Resolve-LocalGroupName 'S-1-5-32-544') $finalAccount
$rdpReady = Test-LocalGroupMember (Resolve-LocalGroupName 'S-1-5-32-555') $finalAccount
$rdpEnabled = [int]((Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server').fDenyTSConnections -eq 0)
$rdpListening = [int](3389 -in @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty LocalPort))
if (-not $adminReady -or -not $rdpReady -or $rdpEnabled -ne 1 -or $rdpListening -ne 1) {
    throw 'verifikasi admin/RDP akun final gagal'
}
Write-Output "FINAL_USER:$finalAccount"
Write-Output "FINAL_USER_ENABLED:$([int](-not [bool]$final.Disabled))"
Write-Output "FINAL_USER_ADMIN:$([int]$adminReady)"
Write-Output "FINAL_USER_RDP:$([int]$rdpReady)"
Write-Output "ADMINISTRATOR_DISABLED:$([int][bool]$builtin.Disabled)"
Write-Output "RDP_ENABLED:$rdpEnabled"
Write-Output "RDP_LISTENING:$rdpListening"
'''.replace(
            "__REINSTALLOS_FINAL_USERNAME__",
            final_username.replace("'", "''"),
        )
        _, stdout, stderr = ssh.exec_command(
            _powershell_encoded_gzip(script), timeout=120
        )
        rc, output, error = _read_ssh_streams(stdout, stderr)
        if rc != 0:
            return False, (error or output or "Penonaktifan Administrator gagal")[:300]
        values = {}
        for line in output.splitlines():
            if ":" in line:
                key, value = line.strip().split(":", 1)
                values[key] = value.strip()
        required = {
            "FINAL_USER": final_username,
            "FINAL_USER_ENABLED": "1",
            "FINAL_USER_ADMIN": "1",
            "FINAL_USER_RDP": "1",
            "ADMINISTRATOR_DISABLED": "1",
            "RDP_ENABLED": "1",
            "RDP_LISTENING": "1",
        }
        missing = [key for key, value in required.items() if values.get(key) != value]
        if missing:
            return False, "Verifikasi akun final belum lengkap: " + ", ".join(missing)
        return True, ""
    except Exception as exc:
        return False, str(exc)[:300]
    finally:
        if ssh:
            try:
                ssh.close()
            except Exception:
                pass


def verify_windows_install_sync(
    vps_ip: str,
    preferred_port: int = 0,
    install_chrome: bool = False,
    final_username: str = WINDOWS_INSTALL_USER,
) -> tuple:
    """Finalize Windows and switch safely from SID-500 to the managed account."""
    detected_os = ""
    bootstrap_ssh = None
    bootstrap_errors = []
    final_username = str(final_username or WINDOWS_INSTALL_USER).strip().upper()
    managed_final_user = is_managed_windows_username(final_username)
    if not managed_final_user:
        # Active jobs created by an older bot release finish through the legacy
        # Administrator path instead of inventing an unrecoverable username.
        final_username = WINDOWS_INSTALL_USER
    chrome_start_script, chrome_finish_script = _windows_chrome_powershell_blocks(
        install_chrome
    )

    # Recovery can resume after SID-500 was already disabled, so try the stable
    # final account first. A fresh image then falls back to its bootstrap user.
    connection_candidates = []
    if managed_final_user:
        connection_candidates.append((final_username, WINDOWS_INSTALL_PASSWORD))
    connection_candidates.extend([
        (WINDOWS_INSTALL_USER, WINDOWS_INSTALL_PASSWORD),
        (WINDOWS_INSTALL_USER, WINDOWS_IMAGE_PASSWORD),
    ])
    for port in _ordered_ssh_ports(preferred_port):
        for username, password in connection_candidates:
            candidate = None
            try:
                candidate = _connect_with_credentials(
                    vps_ip, port, username, password
                )
                if detect_remote_os_sync(candidate) != "windows":
                    raise RuntimeError("endpoint bukan Windows")
                bootstrap_ssh = candidate
                candidate = None
                break
            except Exception as exc:
                bootstrap_errors.append(f"{username}@{port}: {str(exc)[:120]}")
            finally:
                if candidate:
                    try:
                        candidate.close()
                    except Exception:
                        pass
        if bootstrap_ssh:
            break

    if not bootstrap_ssh:
        return False, "; ".join(bootstrap_errors[-4:]) or "Login Windows gagal", ""

    try:
        script = r'''
$caption = (Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue).Caption
if (-not $caption) { $caption = (Get-WmiObject Win32_OperatingSystem).Caption }
$ports = Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty LocalPort
$rdp = (Get-ItemProperty 'HKLM:\SYSTEM\CurrentControlSet\Control\Terminal Server').fDenyTSConnections
$servicesReady = [int](22 -in $ports -and 22022 -in $ports -and $rdp -eq 0)

__REINSTALLOS_CHROME_START_BLOCK__

$diskReady = 0
$diskState = 'UNKNOWN'
$diskError = ''
$diskBeforeGB = 0
$diskAfterGB = 0
try {
    $driveLetter = $env:SystemDrive.Substring(0, 1)
    if (-not (Get-Command Get-Partition -ErrorAction SilentlyContinue)) {
        throw 'Storage cmdlets tidak tersedia'
    }
    if (Get-Command Update-HostStorageCache -ErrorAction SilentlyContinue) {
        Update-HostStorageCache -ErrorAction SilentlyContinue
    }
    $partition = Get-Partition -DriveLetter $driveLetter -ErrorAction Stop
    $disk = Get-Disk -Number $partition.DiskNumber -ErrorAction Stop
    $supported = Get-PartitionSupportedSize -DriveLetter $driveLetter -ErrorAction Stop
    $before = [UInt64]$partition.Size
    $target = [UInt64]$supported.SizeMax
    $diskBeforeGB = [math]::Round($before / 1GB, 1)
    if ($target -gt ($before + 256MB)) {
        Resize-Partition -DriveLetter $driveLetter -Size $target -ErrorAction Stop
        Start-Sleep -Seconds 2
        $diskState = 'EXPANDED'
    } else {
        $diskState = 'ALREADY_MAX'
    }
    $partition = Get-Partition -DriveLetter $driveLetter -ErrorAction Stop
    $after = [UInt64]$partition.Size
    $diskAfterGB = [math]::Round($after / 1GB, 1)
    $otherBytes = (Get-Partition -DiskNumber $partition.DiskNumber -ErrorAction Stop |
        Where-Object { $_.PartitionNumber -ne $partition.PartitionNumber } |
        Measure-Object Size -Sum).Sum
    if ($null -eq $otherBytes) { $otherBytes = 0 }
    $unusedBytes = [double]$disk.Size - [double]$otherBytes - [double]$after
    if ($after -ge ($target - 256MB) -and $unusedBytes -lt 1GB) {
        $diskReady = 1
    } else {
        $diskState = 'BLOCKED'
        $diskError = 'ruang kosong tidak bersebelahan dengan partisi sistem'
    }
} catch {
    $diskState = 'FAILED'
    $diskError = ($_.Exception.Message -replace '[\r\n]+', ' ')
}

__REINSTALLOS_POWER_BLOCK__

__REINSTALLOS_BRANDING_BLOCK__

$passwordReady = 0
$finalUserReady = 0
$passwordError = ''
$finalUserError = ''
if ($servicesReady -eq 1 -and $diskReady -eq 1) {
    try {
        $desiredPassword = '__REINSTALLOS_FINAL_PASSWORD__'
        $finalAccount = '__REINSTALLOS_FINAL_USERNAME__'

        function Set-FinalAccountPassword {
            & net.exe user "$finalAccount" 2>&1 | Out-Null
            $accountExists = ($LASTEXITCODE -eq 0)
            if ($accountExists) {
                & net.exe user "$finalAccount" "$desiredPassword" /active:yes 2>&1 | Out-Null
            } else {
                & net.exe user "$finalAccount" "$desiredPassword" /add /active:yes 2>&1 | Out-Null
            }
            return $LASTEXITCODE
        }

        $passwordExit = Set-FinalAccountPassword
        if ($passwordExit -ne 0) {
            # The requested lowercase password can violate an old image's local
            # policy. Relax only password complexity/length, then retry exactly once.
            $cfg = Join-Path $env:TEMP 'reinstallos-security.inf'
            $db = Join-Path $env:TEMP 'reinstallos-security.sdb'
            & secedit.exe /export /cfg $cfg /quiet | Out-Null
            if ($LASTEXITCODE -ne 0) { throw 'gagal mengekspor local security policy' }
            $policy = Get-Content $cfg -Raw
            $policy = $policy -replace '(?m)^PasswordComplexity\s*=.*$', 'PasswordComplexity = 0'
            $policy = $policy -replace '(?m)^MinimumPasswordLength\s*=.*$', 'MinimumPasswordLength = 0'
            Set-Content -Path $cfg -Value $policy -Encoding Unicode
            & secedit.exe /configure /db $db /cfg $cfg /areas SECURITYPOLICY /quiet | Out-Null
            if ($LASTEXITCODE -ne 0) { throw 'gagal menerapkan local security policy' }
            & net.exe accounts /minpwlen:0 | Out-Null
            $passwordExit = Set-FinalAccountPassword
            if ($passwordExit -ne 0) { throw "net user exit $passwordExit" }
        }

        function Resolve-LocalGroupName([string]$sidValue) {
            $sid = New-Object Security.Principal.SecurityIdentifier($sidValue)
            $account = $sid.Translate([Security.Principal.NTAccount]).Value
            return ($account -split '\\')[-1]
        }
        function Ensure-LocalGroupMember([string]$groupName, [string]$accountName) {
            $group = [ADSI]("WinNT://$env:COMPUTERNAME/$groupName,group")
            $names = @($group.psbase.Invoke('Members')) | ForEach-Object {
                $_.GetType().InvokeMember('Name', 'GetProperty', $null, $_, $null)
            }
            if (-not ($names | Where-Object { $_ -ieq $accountName })) {
                $group.Add("WinNT://$env:COMPUTERNAME/$accountName,user")
            }
        }
        function Test-LocalGroupMember([string]$groupName, [string]$accountName) {
            $group = [ADSI]("WinNT://$env:COMPUTERNAME/$groupName,group")
            $names = @($group.psbase.Invoke('Members')) | ForEach-Object {
                $_.GetType().InvokeMember('Name', 'GetProperty', $null, $_, $null)
            }
            return [bool]($names | Where-Object { $_ -ieq $accountName })
        }

        $adminGroup = Resolve-LocalGroupName 'S-1-5-32-544'
        $rdpGroup = Resolve-LocalGroupName 'S-1-5-32-555'
        Ensure-LocalGroupMember $adminGroup $finalAccount
        Ensure-LocalGroupMember $rdpGroup $finalAccount

        $account = [ADSI]("WinNT://$env:COMPUTERNAME/$finalAccount,user")
        $flags = [int]$account.UserFlags.Value
        $account.Put('UserFlags', (($flags -bor 0x10000) -band (-bnot 0x2)))
        $account.Put('Description', 'ITIL managed RDP administrator')
        $account.SetInfo()
        try {
            $account.IsAccountLocked = $false
            $account.SetInfo()
        } catch {}

        $account = [ADSI]("WinNT://$env:COMPUTERNAME/$finalAccount,user")
        $enabled = (([int]$account.UserFlags.Value -band 0x2) -eq 0)
        $adminReady = Test-LocalGroupMember $adminGroup $finalAccount
        $rdpReady = Test-LocalGroupMember $rdpGroup $finalAccount
        if (-not $enabled -or -not $adminReady -or -not $rdpReady) {
            throw 'akun final belum aktif atau grup admin/RDP belum lengkap'
        }
        $passwordReady = 1
        $finalUserReady = 1
    } catch {
        $passwordError = ($_.Exception.Message -replace '[\r\n]+', ' ')
        $finalUserError = $passwordError
    }
} else {
    $passwordError = 'service atau disk belum siap'
    $finalUserError = $passwordError
}

__REINSTALLOS_CHROME_FINISH_BLOCK__

Write-Output "OS:$caption"
Write-Output "PORT22:$([int](22 -in $ports))"
Write-Output "PORT22022:$([int](22022 -in $ports))"
Write-Output "PORTCUSTOM:$([int](__REINSTALLOS_CUSTOM_PORT__ -in $ports))"
Write-Output "RDP_ENABLED:$([int]($rdp -eq 0))"
Write-Output "DISK_READY:$diskReady"
Write-Output "DISK_STATE:$diskState"
Write-Output "DISK_BEFORE_GB:$diskBeforeGB"
Write-Output "DISK_AFTER_GB:$diskAfterGB"
Write-Output "PASSWORD_READY:$passwordReady"
Write-Output "FINAL_USER:$finalAccount"
Write-Output "FINAL_USER_READY:$finalUserReady"
if ($diskError) { Write-Output "DISK_ERROR:$diskError" }
if ($passwordError) { Write-Output "PASSWORD_ERROR:$passwordError" }
if ($finalUserError) { Write-Output "FINAL_USER_ERROR:$finalUserError" }
'''.replace(
            "__REINSTALLOS_CHROME_START_BLOCK__",
            chrome_start_script,
        ).replace(
            "__REINSTALLOS_POWER_BLOCK__",
            _windows_power_powershell(),
        ).replace(
            "__REINSTALLOS_BRANDING_BLOCK__",
            _windows_branding_powershell(),
        ).replace(
            "__REINSTALLOS_CHROME_FINISH_BLOCK__",
            chrome_finish_script,
        ).replace(
            "__REINSTALLOS_FINAL_PASSWORD__",
            WINDOWS_INSTALL_PASSWORD.replace("'", "''"),
        ).replace(
            "__REINSTALLOS_FINAL_USERNAME__",
            final_username.replace("'", "''"),
        ).replace(
            "__REINSTALLOS_CUSTOM_PORT__",
            str(int(preferred_port or FALLBACK_SSH_PORT)),
        )
        # The account-provisioning and branding blocks exceed safe Windows
        # command-line sizes when sent as plain UTF-16 base64. Compress for all
        # Windows variants, not only the Chrome-enabled LTSC option.
        command = _powershell_encoded_gzip(script)
        _, stdout, stderr = bootstrap_ssh.exec_command(
            command, timeout=600 if install_chrome else 120
        )
        rc, output, error = _read_ssh_streams(stdout, stderr)
        if rc != 0:
            return False, error[:300] or "PowerShell verification failed", detected_os
        values = {}
        for line in output.splitlines():
            if ":" not in line:
                continue
            key, value = line.strip().split(":", 1)
            values[key] = value.strip()
        detected_os = values.get("OS", detected_os)
        required = {"PORT22": "1", "PORT22022": "1", "RDP_ENABLED": "1"}
        if int(preferred_port or 0) not in (0, FALLBACK_SSH_PORT, PRIMARY_SSH_PORT):
            required["PORTCUSTOM"] = "1"
        missing = [key for key, value in required.items() if values.get(key) != value]
        if missing:
            return False, "Verifikasi service Windows belum lengkap: " + ", ".join(missing), detected_os
        if values.get("POWER_READY") != "1":
            power_error = values.get("POWER_ERROR") or "unknown"
            return False, "Power plan Windows belum aman: " + power_error[:250], detected_os
        for power_key in (
            "POWER_SLEEP_AC_SECONDS",
            "POWER_SLEEP_DC_SECONDS",
            "POWER_HIBERNATE_AC_SECONDS",
            "POWER_HIBERNATE_DC_SECONDS",
        ):
            if values.get(power_key) != "0":
                return False, "Verifikasi power plan Windows gagal: " + power_key, detected_os
        if values.get("BRANDING_READY") != "1":
            branding_error = values.get("BRANDING_ERROR") or "unknown"
            return False, "Branding Windows belum dapat dibersihkan: " + branding_error[:250], detected_os
        if values.get("BRANDING_NAME") != WINDOWS_BRAND_NAME:
            return False, "Branding Windows tidak sesuai target ITIL", detected_os
        if install_chrome:
            if values.get("CHROME_REQUESTED") != "1":
                return False, "Finalisasi Chrome tidak dijalankan", detected_os
            if values.get("CHROME_READY") != "1":
                chrome_error = values.get("CHROME_ERROR") or "unknown"
                return False, "Google Chrome belum siap: " + chrome_error[:250], detected_os
            if not values.get("CHROME_VERSION"):
                return False, "Versi Google Chrome tidak dapat diverifikasi", detected_os
        if values.get("DISK_READY") != "1":
            disk_error = values.get("DISK_ERROR") or values.get("DISK_STATE") or "unknown"
            return False, "Partisi C belum dapat diperbesar: " + disk_error[:250], detected_os
        if values.get("PASSWORD_READY") != "1":
            password_error = values.get("PASSWORD_ERROR") or "unknown"
            return False, "Password akun Windows final belum siap: " + password_error[:250], detected_os
        if values.get("FINAL_USER_READY") != "1" or values.get("FINAL_USER") != final_username:
            final_user_error = values.get("FINAL_USER_ERROR") or "unknown"
            return False, "Akun Windows final belum siap: " + final_user_error[:250], detected_os
    except Exception as exc:
        return False, f"Finalisasi Windows gagal: {str(exc)[:250]}", detected_os
    finally:
        try:
            bootstrap_ssh.close()
        except Exception:
            pass

    if not detected_os:
        return False, "Nama Windows tidak dapat dibaca", ""

    # Do not trust the provisioning session. Authenticate the final credential
    # from a fresh connection before changing the predictable SID-500 account.
    verified_port, verify_error = find_working_ssh_port_sync(
        vps_ip,
        final_username,
        WINDOWS_INSTALL_PASSWORD,
        "windows",
        preferred_port=preferred_port,
    )
    if not verified_port:
        return False, "Akun final gagal diverifikasi: " + verify_error[:300], detected_os

    if managed_final_user:
        disabled, disable_error = disable_windows_bootstrap_admin_sync(
            vps_ip,
            verified_port,
            final_username,
        )
        if not disabled:
            return False, "Administrator belum aman dinonaktifkan: " + disable_error[:300], detected_os
        # Prove that disabling SID-500 did not break the replacement account.
        post_disable_port, post_disable_error = find_working_ssh_port_sync(
            vps_ip,
            final_username,
            WINDOWS_INSTALL_PASSWORD,
            "windows",
            preferred_port=verified_port,
        )
        if not post_disable_port:
            return False, "Login akun final gagal setelah Administrator dinonaktifkan: " + post_disable_error[:300], detected_os
    return True, "", detected_os[:200]


def persist_reinstall_preflight_endpoint(
    user_id: int, original_port: int, data: dict
) -> None:
    """Adopt only a host-key-pinned, authenticated source endpoint."""
    fingerprint = str(data.get("ssh_host_key_sha256") or "").strip()
    verified_port = int(data.get("vps_port") or 0)
    verified_user = str(data.get("vps_user") or "").strip()
    if not fingerprint.startswith("SHA256:") or not verified_port or not verified_user:
        raise RuntimeError("hasil preflight SSH tidak lengkap; endpoint tidak disimpan")

    vps_list = load_vps_list(int(user_id))
    exact = None
    fallback = None
    for vps in vps_list:
        if vps.get("vps_ip") != data.get("vps_ip"):
            continue
        fallback = fallback or vps
        try:
            current_port = int(vps.get("vps_port") or FALLBACK_SSH_PORT)
        except (TypeError, ValueError):
            current_port = FALLBACK_SSH_PORT
        if current_port == int(original_port):
            exact = vps
            break
    record = exact or fallback
    if record is None:
        raise RuntimeError("data VPS sumber tidak ditemukan saat menyimpan preflight")

    record["vps_port"] = verified_port
    record["vps_user"] = verified_user
    record["ssh_host_key_sha256"] = fingerprint
    save_vps_list(int(user_id), vps_list)
    persisted = next(
        (
            item
            for item in load_vps_list(int(user_id))
            if item.get("vps_ip") == data.get("vps_ip")
            and str(item.get("vps_port") or "") == str(verified_port)
            and item.get("ssh_host_key_sha256") == fingerprint
        ),
        None,
    )
    if persisted is None:
        raise RuntimeError("hasil preflight SSH gagal disimpan; installer belum dijalankan")


def update_vps_credentials_after_reinstall(job: dict, verified_port: int = 0) -> None:
    """Switch that user's isolated VPS record to the verified target credentials."""
    user_id = int(job["user_id"])
    vps_list = load_vps_list(user_id)
    changed = False
    for vps in vps_list:
        if vps.get("vps_ip") != job.get("vps_ip"):
            continue
        if job.get("os_type") == "windows":
            final_username = windows_job_login_user(job)
            vps["vps_user"] = final_username
            vps["vps_pass"] = WINDOWS_INSTALL_PASSWORD
            if is_managed_windows_username(final_username):
                vps["windows_login_user"] = final_username
        else:
            vps["vps_user"] = LINUX_INSTALL_USER
            vps["vps_pass"] = LINUX_INSTALL_PASSWORD
        vps["vps_port"] = int(verified_port or job.get("verified_ssh_port") or FALLBACK_SSH_PORT)
        final_fingerprint = str(job.get("final_ssh_host_key_sha256") or "").strip()
        if final_fingerprint:
            vps["ssh_host_key_sha256"] = final_fingerprint
        else:
            # A reinstalled OS normally generates a new host key.  Never retain
            # the source OS pin as if it represented the replacement system.
            vps.pop("ssh_host_key_sha256", None)
        changed = True
        break
    if changed:
        save_vps_list(user_id, vps_list)

def reinstall_failure_launch_notice(job: dict) -> str:
    """Describe launch state without claiming more certainty than persisted facts."""
    if job.get("installer_launched"):
        return "Installer sudah dijalankan dan tidak dibatalkan."
    legacy_attempt = (
        "launch_attempted" not in job
        and "installer_launched" not in job
        and (job.get("target_pid") or int(job.get("progress") or 0) >= 25)
    )
    if job.get("launch_attempted") or legacy_attempt:
        return (
            "Peluncuran installer sudah dicoba, tetapi status mulainya tidak dapat dipastikan. "
            "Bot tidak menjalankan ulang secara otomatis."
        )
    return "Installer belum dijalankan."


async def finish_reinstall_job(
    application: Application,
    job_id: str,
    status: str,
    error: str = "",
    verification: str = "",
) -> None:
    progress = 100 if status == "completed" else int((get_reinstall_job(job_id) or {}).get("progress", 0))
    job = update_reinstall_job(
        job_id,
        status=status,
        progress=progress,
        completed_at=int(_time.time()),
        verification=verification[:200],
        error=error[:500],
    )
    if not job:
        return
    if status == "completed":
        elapsed_minutes = max(0, int((int(job.get("completed_at", 0)) - int(job.get("started_at", 0))) / 60))
        verified_port = int(job.get("verified_ssh_port") or FALLBACK_SSH_PORT)
        alternate_port = (
            PRIMARY_SSH_PORT if verified_port == FALLBACK_SSH_PORT else FALLBACK_SSH_PORT
        )
        if job.get("os_type") == "windows":
            final_username = windows_job_login_user(job)
            login = (
                f"  SSH: ssh -p {verified_port} {final_username}@{job['vps_ip']}\n"
                f"  SSH alternatif: port {alternate_port} (opsional)\n"
                f"  RDP: {job['vps_ip']}:3389\n"
                f"  User: {final_username}\n"
                f"  Pass: {WINDOWS_INSTALL_PASSWORD}"
            )
            detected = verification or "Windows"
            chrome_status = (
                "  ● Google Chrome       READY\n"
                if _windows_requires_chrome(job.get("os_name", ""))
                else ""
            )
            account_status = (
                "  ● Administrator       DISABLED\n"
                if final_username != WINDOWS_INSTALL_USER
                else ""
            )
            result_status = (
                f"  ● OS: {detected}\n"
                f"  ● SSH {verified_port:<15} READY\n"
                f"  ● SSH {alternate_port:<15} OPTIONAL\n"
                f"  ● Login {final_username:<12} READY\n"
                f"{account_status}"
                "  ● Password final      READY\n"
                "  ● Branding ITIL       READY\n"
                "  ● RDP 3389            READY\n"
                "  ● Disk C              MAXIMUM\n"
                f"{chrome_status}"
                "  ● Final Check         VERIFIED\n"
            )
        else:
            login = (
                f"  Host: ssh -p {verified_port} root@{job['vps_ip']}\n"
                f"  Port alternatif: {alternate_port} (opsional)\n"
                "  User: root\n"
                "  Pass: Digicore@1"
            )
            detected = verification or "Linux dan SSH siap"
            result_status = (
                f"  ● OS: {detected}\n"
                f"  ● SSH {verified_port:<15} READY\n"
                f"  ● SSH {alternate_port:<15} OPTIONAL\n"
                "  ● Root Login          READY\n"
                "  ● curl                READY\n"
                "  ● Disk root           MAXIMUM\n"
                "  ● Final Check         VERIFIED\n"
            )
        text = (
            "─────────────────────────────\n"
            "  ✅  OS Installation Complete\n"
            "─────────────────────────────\n\n"
            f"  🎯 {job['vps_ip']}\n"
            f"  📦 {job['os_name']}\n"
            f"  ⏱ {elapsed_minutes} min\n\n"
            "  ┃██████████████████┃ 100%\n"
            f"{result_status}\n"
            "─────────────────────────────\n\n"
            "  🔑 LOGIN:\n"
            f"{login}\n\n"
            "─────────────────────────────"
        )
    else:
        label = "Timeout" if status == "timeout" else "Gagal"
        launch_notice = reinstall_failure_launch_notice(job)
        text = (
            "─────────────────────────────\n"
            f"  ❌  Reinstall {label}\n"
            "─────────────────────────────\n\n"
            f"  Job ID : {job_id}\n"
            f"  VPS    : {job['vps_ip']}\n"
            f"  OS     : {job['os_name']}\n\n"
            "  Penyebab:\n"
            f"  {error[:500] or '-'}\n\n"
            "  Tindakan:\n"
            "  • Periksa VPS melalui console/VNC.\n"
            "  • Buka /jobs untuk detail dan status terbaru.\n"
            "  • Data VPS tetap tersimpan.\n\n"
            f"  {launch_notice}\n"
            "─────────────────────────────"
        )
    await edit_job_progress(application, job_id, text)


async def monitor_reinstall_job(application: Application, job_id: str, recovered: bool = False) -> None:
    """Persistently monitor a detached target-side installer without blocking updates."""
    job = get_reinstall_job(job_id)
    if not job:
        return
    started_at = int(job.get("started_at") or _time.time())
    if not job.get("started_at"):
        update_reinstall_job(job_id, started_at=started_at)
    vps_ip = job["vps_ip"]
    old_port = int(job.get("vps_port", 22))
    offline_seen = bool(job.get("offline_seen"))
    last_notice = 0
    max_seconds = (90 if job.get("os_type") == "windows" else 60) * 60

    while True:
        current = get_reinstall_job(job_id)
        if not current or current.get("status") not in ACTIVE_JOB_STATES:
            return
        elapsed = max(0, int(_time.time()) - started_at)
        old_open = await is_ssh_service_open(vps_ip, old_port)

        # While the original authenticated OS is still reachable, inspect the
        # detached process/task instead of blindly waiting for a reboot. This
        # catches post-launch failures such as an upstream version mismatch.
        if old_open and not offline_seen and current.get("installer_launched"):
            source_state, source_detail = await asyncio.to_thread(
                probe_source_installer_status_sync,
                current,
            )
            current = update_reinstall_job(
                job_id,
                installer_source_state=source_state,
                installer_source_checked_at=int(_time.time()),
            ) or current
            if source_state == "FAILED":
                await finish_reinstall_job(
                    application,
                    job_id,
                    "failed",
                    source_detail or "Installer sumber berhenti sebelum reboot.",
                )
                return
            if source_state not in {"RUNNING", "UNKNOWN"}:
                logger.info(
                    "Source installer state: ip=%s state=%s detail=%s",
                    vps_ip, source_state, source_detail[:180],
                )

        if elapsed >= max_seconds:
            await finish_reinstall_job(
                application,
                job_id,
                "timeout",
                f"Batas monitoring {int(max_seconds / 60)} menit tercapai. Periksa VPS secara manual; installer target tidak dibatalkan.",
            )
            return

        if not old_open and not offline_seen:
            offline_seen = True
            update_reinstall_job(job_id, offline_seen=True)

        monitor_ports = _ordered_ssh_ports(old_port)
        ssh_results = await asyncio.gather(*[
            is_ssh_service_open(vps_ip, port) for port in monitor_ports
        ])
        target_open = any(ssh_results)
        # RDP may be blocked between UpCloud trial VPSs. Windows finalization
        # verifies the RDP service locally after authenticated SSH succeeds.
        rdp_open = await is_port_open(vps_ip, 3389) if current.get("os_type") == "windows" else False
        ready_for_verification = target_open and (
            offline_seen or (recovered and elapsed >= 5 * 60)
        )
        target_online_since = int(current.get("target_online_since") or 0)

        if ready_for_verification and not target_online_since:
            target_online_since = int(_time.time())
            current = update_reinstall_job(
                job_id,
                target_online_since=target_online_since,
            ) or current
        elif not target_open and target_online_since:
            target_online_since = 0
            current = update_reinstall_job(job_id, target_online_since=0) or current

        # Give the final SSH endpoint a short stabilization window before authenticating.
        if ready_for_verification and int(_time.time()) - target_online_since >= 45:
            if current.get("os_type") == "windows":
                final_username = windows_job_login_user(current)
                verify_success, verify_error, detected_os = await asyncio.to_thread(
                    verify_windows_install_sync,
                    vps_ip,
                    old_port,
                    _windows_requires_chrome(current.get("os_name", "")),
                    final_username,
                )
                if not verify_success:
                    logger.info(
                        "Waiting for final Windows access: ip=%s port=%s error=%s",
                        vps_ip, old_port, verify_error[:180],
                    )
                    current = update_reinstall_job(
                        job_id,
                        target_online_since=int(_time.time()),
                        verification=detected_os[:200],
                    ) or current
                    target_online_since = int(_time.time())
                    continue
                if not windows_os_matches(current.get("os_name", ""), detected_os):
                    await finish_reinstall_job(
                        application,
                        job_id,
                        "failed",
                        f"OS tidak sesuai. Diminta {current.get('os_name')}, terdeteksi {detected_os}.",
                        verification=detected_os,
                    )
                    return
                final_access = {}
                verified_port, access_error = await asyncio.to_thread(
                    find_working_ssh_port_sync,
                    vps_ip,
                    final_username,
                    WINDOWS_INSTALL_PASSWORD,
                    "windows",
                    preferred_port=old_port,
                    details=final_access,
                )
                if not verified_port:
                    await finish_reinstall_job(
                        application,
                        job_id,
                        "failed",
                        "Kredensial final tidak dapat diverifikasi: " + access_error,
                        verification=detected_os,
                    )
                    return
                current = update_reinstall_job(
                    job_id,
                    verified_ssh_port=verified_port,
                    final_ssh_host_key_sha256=final_access.get(
                        "ssh_host_key_sha256", ""
                    ),
                ) or current
                update_vps_credentials_after_reinstall(current, verified_port)
                await finish_reinstall_job(
                    application,
                    job_id,
                    "completed",
                    verification=detected_os,
                )
                return

            # The reinstall engine exposes SSH from its temporary installer OS.
            # Read /etc/os-release first and never modify that transient system.
            probe_success, probe_error, detected_os = await asyncio.to_thread(
                probe_linux_os_sync,
                vps_ip,
                old_port,
            )
            if probe_success and linux_os_matches(current.get("os_name", ""), detected_os):
                fix_success, fix_error, fixed_os = await asyncio.to_thread(
                    fix_linux_password_sync,
                    vps_ip,
                    old_port,
                )
                detected_os = fixed_os or detected_os
                if not fix_success:
                    await finish_reinstall_job(
                        application,
                        job_id,
                        "failed",
                        "OS target terdeteksi, tetapi konfigurasi SSH final gagal: " + fix_error,
                        verification=detected_os,
                    )
                    return
                final_access = {}
                verified_port, access_error = await asyncio.to_thread(
                    find_working_ssh_port_sync,
                    vps_ip,
                    LINUX_INSTALL_USER,
                    LINUX_INSTALL_PASSWORD,
                    "linux",
                    preferred_port=old_port,
                    details=final_access,
                )
                if not verified_port:
                    await finish_reinstall_job(
                        application,
                        job_id,
                        "failed",
                        "Kredensial final tidak dapat diverifikasi: " + access_error,
                        verification=detected_os,
                    )
                    return
                current = update_reinstall_job(
                    job_id,
                    verified_ssh_port=verified_port,
                    final_ssh_host_key_sha256=final_access.get(
                        "ssh_host_key_sha256", ""
                    ),
                ) or current
                update_vps_credentials_after_reinstall(current, verified_port)
                await finish_reinstall_job(
                    application,
                    job_id,
                    "completed",
                    verification=detected_os,
                )
                return

            # Give a Debian/Alpine installer environment time to finish. A stable
            # mismatched OS after 20 minutes is treated as a real wrong result.
            if probe_success and elapsed >= 20 * 60:
                await finish_reinstall_job(
                    application,
                    job_id,
                    "failed",
                    f"OS tidak sesuai. Diminta {current.get('os_name')}, terdeteksi {detected_os}.",
                    verification=detected_os,
                )
                return
            logger.info(
                "Waiting for final Linux OS: ip=%s detected=%s error=%s",
                vps_ip, detected_os or "-", probe_error[:120] if probe_error else "-",
            )
            target_online_since = int(_time.time())
            current = update_reinstall_job(
                job_id,
                target_online_since=target_online_since,
                verification=detected_os[:200],
            ) or current

        progress = min(90, max(30, int(elapsed / 12)))
        current = update_reinstall_job(
            job_id,
            status="monitoring",
            progress=progress,
            offline_seen=offline_seen,
        ) or current
        if elapsed - last_notice >= 60 or last_notice == 0:
            await edit_job_progress(
                application,
                job_id,
                build_install_progress_text(
                    current,
                    "monitoring",
                    progress,
                    elapsed_seconds=elapsed,
                ),
            )
            last_notice = elapsed
        await asyncio.sleep(30)


async def process_reinstall_job(application: Application, job_id: str, data=None, monitor_only: bool = False) -> None:
    semaphore = application.bot_data["reinstall_jobs_semaphore"]
    async with semaphore:
        job = get_reinstall_job(job_id)
        if not job or job.get("status") not in ACTIVE_JOB_STATES:
            return

        if monitor_only or job.get("status") in {"launching", "monitoring"}:
            await monitor_reinstall_job(application, job_id, recovered=monitor_only)
            return

        if data is None:
            data = find_job_vps_credentials(job)
        if not data:
            await finish_reinstall_job(application, job_id, "failed", "Kredensial VPS tidak lagi tersedia.")
            return

        job = update_reinstall_job(
            job_id,
            status="connecting",
            progress=5,
            started_at=int(_time.time()),
        ) or job
        await edit_job_progress(
            application,
            job_id,
            build_install_progress_text(job, "connecting", 5),
        )

        loop = asyncio.get_running_loop()
        stage_progress = {"downloading": 15, "launching": 25}
        original_port = int(data.get("vps_port") or FALLBACK_SSH_PORT)

        def preflight_callback(verified_data: dict) -> None:
            persist_reinstall_preflight_endpoint(
                int(job["user_id"]), original_port, verified_data
            )
            updated = update_reinstall_job(
                job_id,
                vps_port=int(verified_data["vps_port"]),
                preflight_verified=True,
            )
            if not updated:
                raise RuntimeError("job hilang saat menyimpan hasil preflight")

        def launch_attempt_callback() -> None:
            if not update_reinstall_job(job_id, launch_attempted=True):
                raise RuntimeError("job hilang sebelum peluncuran installer")

        def stage_callback(stage: str) -> None:
            progress = stage_progress.get(stage)
            if progress is None:
                return
            future = asyncio.run_coroutine_threadsafe(
                report_reinstall_stage(application, job_id, stage, progress),
                loop,
            )
            try:
                future.result(timeout=15)
            except Exception as exc:
                logger.warning("Progress update delayed for job %s: %s", job_id, exc)

        try:
            ok, result = await asyncio.to_thread(
                launch_reinstall_sync,
                data,
                stage_callback,
                preflight_callback,
                launch_attempt_callback,
            )
        finally:
            # The persistent VPS bucket remains the source of truth; do not retain
            # another plaintext password in this long-lived background task.
            data.pop("vps_pass", None)
        if not ok:
            await finish_reinstall_job(application, job_id, "failed", result)
            return

        update_reinstall_job(
            job_id,
            status="monitoring",
            progress=30,
            target_pid=result,
            installer_launched=True,
        )
        await monitor_reinstall_job(application, job_id)


def schedule_reinstall_job(application: Application, job_id: str, data=None, monitor_only: bool = False) -> None:
    scheduled = application.bot_data.setdefault("scheduled_reinstall_jobs", set())
    if job_id in scheduled:
        return
    scheduled.add(job_id)

    async def runner():
        try:
            await process_reinstall_job(application, job_id, data=data, monitor_only=monitor_only)
        except Exception as exc:
            logger.exception("Unexpected reinstall job error for %s", job_id)
            await finish_reinstall_job(application, job_id, "failed", f"Internal error: {exc}")
        finally:
            scheduled.discard(job_id)

    # Keep reinstall tasks outside Application.create_task: PTB waits for tracked
    # tasks during shutdown, while these long-running jobs must stop promptly and
    # resume from persistent metadata after the service comes back.
    task = asyncio.create_task(runner())
    background_tasks = application.bot_data.setdefault("background_reinstall_tasks", set())
    background_tasks.add(task)
    task.add_done_callback(background_tasks.discard)


async def resume_reinstall_jobs(application: Application) -> None:
    """Resume persisted jobs after a bot/service restart."""
    for job in active_reinstall_jobs():
        status = job.get("status")
        # A detached installer may already be running for launching/monitoring jobs;
        # never relaunch it and risk a duplicate reinstall.
        monitor_only = status in {"launching", "monitoring"}
        schedule_reinstall_job(application, job["job_id"], monitor_only=monitor_only)
    if active_reinstall_jobs():
        logger.info("Resumed %s persisted reinstall job(s)", len(active_reinstall_jobs()))


async def confirm_install(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if query.data == "confirm_no":
        await query.edit_message_text("❌ Reinstall dibatalkan. VPS tidak diubah.")
        return ConversationHandler.END

    user_id = update.effective_user.id
    data = dict(context.user_data)
    required = {"vps_ip", "vps_port", "vps_user", "vps_pass", "os_name", "os_type", "os_cmd"}
    if not required.issubset(data):
        await query.edit_message_text("❌ Data reinstall tidak lengkap. Silakan mulai lagi dari menu utama.")
        return ConversationHandler.END

    duplicate = find_active_job_for_vps(data["vps_ip"])
    if duplicate:
        await query.edit_message_text(
            "⚠️ VPS ini sudah memiliki reinstall job aktif.\n\n"
            f"Job ID: {duplicate['job_id']}\n"
            f"Status: {JOB_STATUS_LABELS.get(duplicate.get('status'), duplicate.get('status'))}\n\n"
            "Gunakan /jobs untuk melihat progress. Job duplikat tidak dibuat.",
            reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("📋 Lihat Jobs", callback_data="jobs_list")]]),
        )
        return ConversationHandler.END

    if len(active_reinstall_jobs(user_id)) >= MAX_ACTIVE_REINSTALL_JOBS_PER_USER:
        await query.edit_message_text(
            f"⚠️ Batas {MAX_ACTIVE_REINSTALL_JOBS_PER_USER} job aktif/antrean per user tercapai. "
            "Tunggu salah satu selesai dan lihat progress melalui /jobs."
        )
        return ConversationHandler.END

    if len(queued_reinstall_jobs()) >= MAX_QUEUED_REINSTALL_JOBS:
        await query.edit_message_text(
            "⚠️ Antrean reinstall sedang penuh. Silakan tunggu salah satu job mulai atau selesai."
        )
        return ConversationHandler.END

    should_queue = (
        len(active_reinstall_jobs()) >= MAX_ACTIVE_REINSTALL_JOBS
        or bool(queued_reinstall_jobs())
    )
    job = create_reinstall_job(
        user_id=user_id,
        chat_id=query.message.chat_id,
        message_id=query.message.message_id,
        data=data,
    )
    queue_position = get_queue_position(job["job_id"])
    title = "⏳  Reinstall Masuk Antrean" if should_queue else "✅  Reinstall Job Dibuat"
    status_line = (
        f"Posisi antrean: {queue_position}"
        if should_queue
        else "Segera dimulai di background"
    )
    await query.edit_message_text(
        "─────────────────────────────\n"
        f"  {title}\n"
        "─────────────────────────────\n\n"
        f"  Job ID: {job['job_id']}\n"
        f"  VPS: {job['vps_ip']}\n"
        f"  OS: {job['os_name']}\n"
        f"  Status: {status_line}\n\n"
        "  Job akan berjalan otomatis. Anda dapat\n"
        "  kembali ke menu atau memproses VPS lain.\n"
        "─────────────────────────────",
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton("📋 Lihat Reinstall Jobs", callback_data="jobs_list")],
            [InlineKeyboardButton("🏠 Menu Utama", callback_data="jobs_home")],
        ]),
    )
    schedule_reinstall_job(context.application, job["job_id"], data=data)
    return ConversationHandler.END


# ============ Auto-detect VPS handler (tanpa /start) ============

async def auto_add_vps(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Auto-detect VPS format dari pesan biasa tanpa harus /start."""
    user_id = update.effective_user.id
    if not is_authorized(user_id):
        return

    text = update.message.text.strip()
    data = parse_vps_detail(text)

    if data is None:
        return  # Bukan format VPS, abaikan

    # Delete message (contains password)
    try:
        await update.message.delete()
    except Exception:
        pass

    if data.get("auth_type") == "bootstrap_key":
        private_path, _ = await asyncio.to_thread(ensure_user_bootstrap_key, user_id)
        data["ssh_key_path"] = private_path
        await update.message.reply_text(
            f"⏳ Mengaktifkan password melalui bootstrap key di {data['vps_ip']}:{data['vps_port']}..."
        )
        ok, error, prepared = await asyncio.to_thread(
            bootstrap_password_from_key_sync, data
        )
        if not ok:
            await update.message.reply_text(
                "❌ Bootstrap key gagal; VPS tidak disimpan.\n\n" + error[:300]
            )
            return
        data = prepared

    # Save to VPS list
    vps_list = load_vps_list(user_id)
    existing_index = next((
        index for index, item in enumerate(vps_list)
        if item['vps_ip'] == data['vps_ip'] and int(item['vps_port']) == int(data['vps_port'])
    ), None)
    if existing_index is None:
        vps_list.append(data)
        save_vps_list(user_id, vps_list)
    elif data.get("key_fallback"):
        vps_list[existing_index] = data
        save_vps_list(user_id, vps_list)

    # Set as active VPS
    context.user_data.update(data)

    # Show action menu langsung
    await update.message.reply_text(
        get_vps_info_text(data) + "\n\n  ✅ VPS tersimpan!\n\n  Pilih aksi:",
        reply_markup=get_action_keyboard(),
    )


# ============ Standalone Commands ============

async def cmd_ssh(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Standalone /ssh command."""
    if not is_authorized(update.effective_user.id):
        return
    data = context.user_data
    if not data.get("vps_ip"):
        await update.message.reply_text("Gunakan /start untuk pilih VPS dulu.")
        return
    cmd_text = update.message.text.replace("/ssh", "").strip()
    if not cmd_text:
        await update.message.reply_text("Cara: /ssh <command>\nContoh: /ssh uptime")
        return
    result = await ssh_exec(data, cmd_text)
    if len(result) > 3000:
        result = result[:3000] + "\n..."
    await update.message.reply_text(f"💻 {cmd_text}\n\n{result}")


async def cmd_info(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Standalone /info command."""
    if not is_authorized(update.effective_user.id):
        return
    data = context.user_data
    if not data.get("vps_ip"):
        await update.message.reply_text("Gunakan /start untuk pilih VPS dulu.")
        return
    info = await get_vps_system_info(data)
    await update.message.reply_text(info)


async def cmd_reboot(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Standalone /reboot command."""
    if not is_authorized(update.effective_user.id):
        return
    data = context.user_data
    if not data.get("vps_ip"):
        await update.message.reply_text("Gunakan /start untuk pilih VPS dulu.")
        return
    await ssh_exec_for_os(data, "reboot", "Restart-Computer -Force")
    await update.message.reply_text(f"🔄 Reboot sent ke {data['vps_ip']}")


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Standalone /ping & /status command - bisa langsung /ping <ip> tanpa login."""
    if not is_authorized(update.effective_user.id):
        return
    # Ambil IP: prioritaskan argumen /ping <ip>, fallback ke VPS aktif
    args = context.args if hasattr(context, 'args') and context.args else []
    # Fallback parse manual jika args kosong (kadang context.args tidak terisi)
    if not args:
        text = update.message.text or ""
        parts = text.strip().split()
        if len(parts) > 1:
            args = parts[1:]

    target_ip = None
    preferred_port = 0
    if args:
        # ambil token pertama yang mirip IP/domain
        cand = args[0].strip()
        # bersihkan format jika user kirim ip:port
        if ":" in cand and cand.count(".") >= 3:
            host_part, port_part = cand.rsplit(":", 1)
            if port_part.isdigit() and 1 <= int(port_part) <= 65535:
                preferred_port = int(port_part)
            cand = host_part
        # validasi sederhana IP/hostname
        if re.match(r"^[0-9.]+$", cand) or re.match(r"^[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$", cand) or re.match(r"^[0-9]{1,3}(\.[0-9]{1,3}){3}$", cand):
            target_ip = cand
        else:
            await update.message.reply_text(
                "─────────────────────────────\n"
                "  📡  Ping VPS\n"
                "─────────────────────────────\n\n"
                f"  ❌ IP tidak valid: {cand}\n\n"
                "  Contoh:\n"
                "  `/ping 103.108.186.12`\n"
                "  `/ping 8.8.8.8`\n\n"
                "  Atau tanpa IP (cek VPS aktif):\n"
                "  `/ping`",
                parse_mode="Markdown"
            )
            return
    else:
        data = context.user_data
        if data.get("vps_ip"):
            target_ip = data["vps_ip"]
            preferred_port = int(data.get("vps_port") or 0)
        else:
            await update.message.reply_text(
                "─────────────────────────────\n"
                "  📡  Ping VPS\n"
                "─────────────────────────────\n\n"
                "  Kirim IP untuk di-ping:\n\n"
                "  `/ping 103.108.186.12`\n"
                "  `/ping 8.8.8.8`\n\n"
                "  Atau pilih VPS dulu:\n"
                "  `/start` → pilih VPS → `/ping`",
                parse_mode="Markdown"
            )
            return

    vps_ip = target_ip
    await update.message.reply_text(f"  📡 Ping {vps_ip}...")

    status_result = await check_vps_connectivity(vps_ip, preferred_port)
    await update.message.reply_text(
        get_connectivity_status_text(vps_ip, *status_result)
        + "\n\n  Tip: `/ping 104.207.93.92:22022` juga bisa (auto ambil IP)",
        parse_mode="Markdown",
    )


async def _git(*args, cwd=None):
    """Jalankan perintah git, kembalikan (returncode, stdout, stderr)."""
    proc = await asyncio.create_subprocess_exec(
        "git", *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=cwd or BASE_DIR,
    )
    stdout, stderr = await proc.communicate()
    return (
        proc.returncode,
        stdout.decode("utf-8", errors="ignore").strip(),
        stderr.decode("utf-8", errors="ignore").strip(),
    )


async def _rev(ref):
    """Resolve ref jadi commit hash. Kembalikan "" kalau ref tidak ada.

    Catatan: tanpa --verify --quiet, git rev-parse mencetak balik nama ref-nya
    saat gagal, sehingga hasilnya terlihat valid padahal bukan.
    """
    rc, out, _ = await _git("rev-parse", "--verify", "--quiet", ref + "^{commit}")
    return out if rc == 0 else ""


async def _git_state():
    """Ambil kondisi repo lokal: commit, subjek, dirty, dan commit remote."""
    local = await _rev("HEAD")
    _, subject, _ = await _git("log", "-1", "--format=%h %s (%cr)")
    _, dirty, _ = await _git("status", "--porcelain")
    remote = await _rev("origin/main")
    return local, subject, bool(dirty.strip()), remote


async def cmd_version(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Tampilkan versi bot yang sedang jalan (commit git)."""
    if not is_authorized(update.effective_user.id):
        return

    if not os.path.isdir(os.path.join(BASE_DIR, ".git")):
        await update.message.reply_text(
            "─────────────────────────────\n"
            "  ⚠️  Bukan Instalasi Git\n"
            "─────────────────────────────\n\n"
            f"  Folder: {BASE_DIR}\n"
            "  Tidak ada .git, jadi /update tidak bisa jalan.\n\n"
            "  Install ulang dengan install.sh.\n\n"
            "─────────────────────────────"
        )
        return

    await _git("fetch", "origin", "main")
    local, subject, dirty, remote = await _git_state()
    _, behind, _ = await _git("rev-list", "--count", "HEAD..origin/main")

    if not local or not remote:
        status = "❓ Tidak bisa dibandingkan dengan GitHub"
    elif local == remote and not dirty:
        status = "✅ Sudah sama dengan GitHub (main)"
    elif dirty:
        status = "⚠️ Ada file yang dimodifikasi lokal"
    else:
        status = f"🔄 Ketinggalan {behind or '?'} commit — jalankan /update"

    await update.message.reply_text(
        "─────────────────────────────\n"
        "  ℹ️  Versi Bot\n"
        "─────────────────────────────\n\n"
        f"  Folder  : {BASE_DIR}\n"
        f"  Commit  : {subject or local[:7] or '-'}\n"
        f"  GitHub  : {remote[:7] if remote else '-'}\n"
        f"  Status  : {status}\n\n"
        "─────────────────────────────"
    )


async def cmd_update(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Update bot dari GitHub (git fetch + reset --hard) dan restart service.

    Pakai '/update force' untuk memaksa reset + restart walau terlihat sudah terbaru.
    """
    if not is_owner(update.effective_user.id):
        await update.message.reply_text("⛔ Perintah /update hanya dapat digunakan owner.")
        return

    force = bool(context.args) and context.args[0].lower() in ("force", "-f", "paksa")

    if not os.path.isdir(os.path.join(BASE_DIR, ".git")):
        await update.message.reply_text(
            "─────────────────────────────\n"
            "  ❌  Update Tidak Bisa Jalan\n"
            "─────────────────────────────\n\n"
            f"  Folder bot: {BASE_DIR}\n"
            "  Folder ini bukan clone git (.git tidak ada),\n"
            "  jadi tidak ada yang bisa ditarik dari GitHub.\n\n"
            "  Perbaiki dengan install ulang:\n"
            "  bash <(curl -sL https://raw.githubusercontent.com/"
            "xyzval/reinstallos/main/install.sh)\n\n"
            "─────────────────────────────"
        )
        return

    await update.message.reply_text("⏳ Mengupdate bot dari GitHub...")

    try:
        # 1. Fetch — kegagalan HARUS dilaporkan, jangan diam-diam "sudah terbaru"
        rc, out, err = await _git("fetch", "origin", "main")
        if rc != 0:
            await update.message.reply_text(
                "─────────────────────────────\n"
                "  ❌  Gagal Ambil Data GitHub\n"
                "─────────────────────────────\n\n"
                f"  {err or out or 'git fetch gagal'}\n\n"
                "  Cek koneksi internet / DNS VPS.\n\n"
                "─────────────────────────────"
            )
            return

        # 2. Bandingkan commit lokal vs remote (bukan cuma diff isi file)
        local, subject, dirty, remote = await _git_state()

        if not remote:
            await update.message.reply_text(
                "─────────────────────────────\n"
                "  ❌  Branch main Tidak Ditemukan\n"
                "─────────────────────────────\n\n"
                "  Remote origin/main tidak ada di VPS ini.\n"
                "  Cek dengan: git -C " + BASE_DIR + " remote -v\n\n"
                "─────────────────────────────"
            )
            return

        if local == remote and not dirty and not force:
            await update.message.reply_text(
                "─────────────────────────────\n"
                "  ✅  Bot Sudah Terbaru\n"
                "─────────────────────────────\n\n"
                f"  Commit: {subject or local[:7]}\n"
                f"  Sama dengan GitHub ({remote[:7]}).\n\n"
                "  Tombol lama di chat tidak ikut berubah.\n"
                "  Kirim /start untuk memuat menu baru.\n"
                "  Paksa update: /update force\n\n"
                "─────────────────────────────"
            )
            return

        # 3. Reset ke versi GitHub (sekaligus buang perubahan lokal yang nyangkut)
        rc, out, err = await _git("reset", "--hard", "origin/main")
        if rc != 0:
            await update.message.reply_text(
                "─────────────────────────────\n"
                "  ❌  Update Gagal\n"
                "─────────────────────────────\n\n"
                f"  Error:\n  {err or out}\n\n"
                "─────────────────────────────"
            )
            return

        _, new_subject, _ = await _git("log", "-1", "--format=%h %s")

        await update.message.reply_text(
            "─────────────────────────────\n"
            "  🔄  Update Berhasil!\n"
            "─────────────────────────────\n\n"
            f"  Sebelum : {subject or local[:7] or '-'}\n"
            f"  Sesudah : {new_subject or remote[:7]}\n\n"
            "  ⏳ Merestart bot...\n"
            "─────────────────────────────"
        )

        # Simpan chat_id untuk kirim notif setelah restart
        try:
            with open(RESTART_NOTIFY_FILE, 'w') as f:
                json.dump({"chat_id": update.effective_chat.id}, f)
        except Exception:
            pass

        # Restart service (bot akan mati dan hidup lagi otomatis)
        proc = await asyncio.create_subprocess_exec(
            "systemctl", "restart", SERVICE_NAME,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, rst_err = await proc.communicate()

        if proc.returncode != 0:
            await update.message.reply_text(
                "─────────────────────────────\n"
                "  ⚠️  Kode Terupdate, Restart Gagal\n"
                "─────────────────────────────\n\n"
                f"  {rst_err.decode('utf-8', errors='ignore').strip() or 'systemctl gagal'}\n\n"
                f"  Restart manual:\n  systemctl restart {SERVICE_NAME}\n\n"
                "─────────────────────────────"
            )

    except Exception as e:
        await update.message.reply_text(
            "─────────────────────────────\n"
            "  ❌  Update Error\n"
            "─────────────────────────────\n\n"
            f"  {str(e)}\n\n"
            "─────────────────────────────"
        )


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Help command with owner-only entries shown only to the owner."""
    owner_help = ""
    if is_owner(update.effective_user.id):
        owner_help = (
            "  /update   - Update bot dari GitHub (owner)\n\n"
            "Menu Owner:\n"
            "  👥 Kelola User - Tambah, aktif/nonaktif, dan cabut akses\n\n"
        )
    await update.message.reply_text(
        "─────────────────────────────\n"
        "  🖥️  Reinstall OS Bot v2.0\n"
        "─────────────────────────────\n\n"
        "Perintah:\n"
        "  /start    - Menu VPS\n"
        "  /jobs     - Progress reinstall jobs\n"
        "  /bootstrapkey - Cloud-init + SSH key UpCloud\n"
        "  /info     - Info VPS\n"
        "  /ssh CMD  - SSH command\n"
        "  /reboot   - Reboot VPS\n"
        "  /ping     - Cek online (alias /status)\n"
        "  /version  - Cek versi bot yang jalan\n"
        "  /help     - Bantuan\n"
        + owner_help +
        "Menu VPS:\n"
        "  🔧 Edit Port - Tambah port SSH, port lama tetap jalan\n\n"
        "Tambah VPS milik sendiri:\n"
        "  Kirim langsung: ip:port@user:password\n\n"
        "Setiap user hanya melihat daftar VPS miliknya sendiri.\n"
        "─────────────────────────────"
    )


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text("Dibatalkan. /start untuk mulai lagi.")
    return ConversationHandler.END



# ============ Main ============

async def post_stop(application):
    """Cancel background monitors promptly; persistent metadata resumes them next start."""
    tasks = list(application.bot_data.get("background_reinstall_tasks", set()))
    for task in tasks:
        if not task.done():
            task.cancel()
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)
        logger.info("Paused %s reinstall job task(s) for service shutdown", len(tasks))


async def post_init(application):
    """Set bot commands, resume jobs, dan kirim notif restart jika ada."""
    application.bot_data["reinstall_jobs_semaphore"] = asyncio.Semaphore(MAX_ACTIVE_REINSTALL_JOBS)
    await resume_reinstall_jobs(application)

    user_commands = [
        BotCommand("start", "Menu VPS saya"),
        BotCommand("jobs", "Progress reinstall jobs"),
        BotCommand("bootstrapkey", "Cloud-init dan SSH key UpCloud"),
        BotCommand("info", "Info VPS aktif"),
        BotCommand("ssh", "SSH command"),
        BotCommand("reboot", "Reboot VPS"),
        BotCommand("ping", "Cek online/offline"),
        BotCommand("version", "Cek versi bot"),
        BotCommand("help", "Bantuan"),
    ]
    owner_commands = user_commands[:-2] + [
        BotCommand("update", "Update bot dari GitHub"),
    ] + user_commands[-2:]
    # Default command menu never exposes owner-only maintenance commands.
    await application.bot.set_my_commands(user_commands)
    try:
        # A new owner chat may not exist yet until the owner has opened the bot.
        await application.bot.set_my_commands(
            owner_commands,
            scope=BotCommandScopeChat(chat_id=int(OWNER_ID)),
        )
    except Exception as e:
        logger.warning(f"Owner command scope not ready yet: {e}")

    # Kirim notifikasi restart berhasil jika ada
    restart_file = RESTART_NOTIFY_FILE
    try:
        if os.path.exists(restart_file):
            with open(restart_file, 'r') as f:
                data = json.load(f)
            os.remove(restart_file)
            chat_id = data.get("chat_id")
            if chat_id:
                await application.bot.send_message(
                    chat_id=chat_id,
                    text=(
                        "─────────────────────────────\n"
                        "  ✅  Restart Berhasil!\n"
                        "─────────────────────────────\n\n"
                        "  Bot sudah aktif kembali.\n"
                        "  Versi terbaru dari GitHub.\n\n"
                        "─────────────────────────────"
                    ),
                )
    except Exception as e:
        logger.info(f"Restart notify error: {e}")


def main() -> None:
    if not BOT_TOKEN:
        print("ERROR: BOT_TOKEN not set!")
        return
    if not OWNER_ID or not OWNER_ID.isdigit():
        print("ERROR: OWNER_ID not set or invalid! Configure OWNER_ID in .env.")
        return

    initialize_auth_storage()
    initialize_jobs_storage()
    try:
        if os.path.exists(VPS_FILE):
            os.chmod(VPS_FILE, 0o600)
    except OSError:
        pass

    app = (
        Application.builder()
        .token(BOT_TOKEN)
        .post_init(post_init)
        .post_stop(post_stop)
        .build()
    )

    conv_handler = ConversationHandler(
        entry_points=[
            CommandHandler("start", start),
            CallbackQueryHandler(
                handle_global_navigation,
                pattern=GLOBAL_NAVIGATION_PATTERN,
            ),
        ],
        states={
            ADD_VPS: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, add_vps_handler),
                CallbackQueryHandler(select_vps, pattern="^(selvps_|addvps|add_)"),
            ],
            SELECT_VPS_ACTION: [
                CallbackQueryHandler(owner_callback, pattern="^owner_"),
                CallbackQueryHandler(select_vps, pattern="^(selvps_|addvps|add_)"),
                CallbackQueryHandler(handle_action, pattern="^act_"),
                CallbackQueryHandler(select_os_category, pattern="^cat_"),
            ],
            WIZ_IP: [MessageHandler(filters.TEXT & ~filters.COMMAND, wiz_ip_handler)],
            WIZ_PORT: [
                CallbackQueryHandler(wiz_port_callback, pattern="^wiz_port_"),
                CallbackQueryHandler(wiz_port_callback, pattern="^wiz_cancel"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, wiz_port_text_handler),
            ],
            WIZ_USER: [
                CallbackQueryHandler(wiz_user_callback, pattern="^wiz_user_"),
                CallbackQueryHandler(wiz_user_callback, pattern="^wiz_cancel"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, wiz_user_text_handler),
            ],
            WIZ_PASS: [
                CallbackQueryHandler(wiz_key_callback, pattern="^wiz_(auth_key|cancel)$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, wiz_pass_handler),
            ],
            SELECT_OS: [
                CallbackQueryHandler(select_os, pattern="^os_"),
                CallbackQueryHandler(select_os_category, pattern="^cat_"),
                CallbackQueryHandler(handle_action, pattern="^act_"),
            ],
            SELECT_LANG: [CallbackQueryHandler(select_lang, pattern="^lang_")],
            CONFIRM: [
                CallbackQueryHandler(confirm_install, pattern="^confirm_"),
                CallbackQueryHandler(handle_action, pattern="^act_"),
            ],
            SSH_CMD: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, ssh_cmd_handler),
                CallbackQueryHandler(handle_action, pattern="^act_"),
            ],
            EDIT_PASS: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_pass_handler),
                CallbackQueryHandler(handle_action, pattern="^act_"),
            ],
            EDIT_PORT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_port_handler),
                CallbackQueryHandler(handle_action, pattern="^act_"),
            ],
            OWNER_ADD_USER: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, owner_add_user_handler),
                CallbackQueryHandler(owner_callback, pattern="^owner_"),
            ],
            OWNER_SELECT_EXPIRY: [
                CallbackQueryHandler(owner_callback, pattern="^owner_"),
            ],
            OWNER_CUSTOM_EXPIRY: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, owner_custom_expiry_handler),
                CallbackQueryHandler(owner_callback, pattern="^owner_"),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel), CommandHandler("start", start)],
        allow_reentry=True,
    )

    # Security gate runs before every command, message, and callback.
    app.add_handler(TypeHandler(Update, access_guard), group=-1)
    app.add_handler(conv_handler)
    app.add_handler(CommandHandler("jobs", jobs_command))
    app.add_handler(CommandHandler("bootstrapkey", cmd_bootstrap_key))
    app.add_handler(CallbackQueryHandler(handle_jobs_callback, pattern="^jobs_"))
    # Final callback fallback: old/expired buttons get an explanation, never silence.
    app.add_handler(CallbackQueryHandler(handle_stale_callback))
    app.add_handler(CommandHandler("info", cmd_info))
    app.add_handler(CommandHandler("ssh", cmd_ssh))
    app.add_handler(CommandHandler("reboot", cmd_reboot))
    app.add_handler(CommandHandler("status", cmd_status))
    app.add_handler(CommandHandler("ping", cmd_status))
    app.add_handler(CommandHandler("update", cmd_update))
    app.add_handler(CommandHandler("version", cmd_version))
    app.add_handler(CommandHandler("help", cmd_help))

    # Auto-detect VPS format tanpa /start (priority rendah, jadi tidak ganggu conversation)
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, auto_add_vps))

    print("Bot is running...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
