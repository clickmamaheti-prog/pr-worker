#!/usr/bin/env python3
"""
PR Worker Premium
Script terminal murni untuk PR.SOCIAL Worker API.
Tanpa browser. Tanpa Playwright. Tanpa klik klik.

Alur resmi API:
  link akun fleet -> ambil order -> eksekusi aksi -> report -> saldo masuk

Eksekutor Instagram memakai fork instagrapi milik Reza bila tersedia.
API key dibaca dari env PR_API_KEY atau file ~/.config/pr-social/api_key.
Key tidak pernah dicetak ke layar atau log.
"""

from __future__ import annotations

import argparse
import contextlib
import getpass
import io
import itertools
import json
import os
import random
import re
import shutil
import subprocess
import signal
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

VERSION = "1.4.0"
BASE_URL = os.environ.get("PR_API_BASE", "https://api.pr.social/api/v1").rstrip("/")
HOME = Path.home()
ROOT = Path(__file__).resolve().parent
KEY_FILE = Path(os.environ.get("PR_API_KEY_FILE", HOME / ".config" / "pr-social" / "api_key"))
# Di luar folder repo supaya sesi bertahan saat clone ulang atau pasang ulang.
SESSION_DIR = Path(os.environ.get(
    "PR_SESSION_DIR", Path.home() / ".config" / "pr-social" / "sessions"))
LEGACY_SESSION_DIR = ROOT / "sessions"
LOG_FILE = Path(os.environ.get("PR_LOG_FILE", ROOT / "logs" / "pr-worker.jsonl"))
INSTAGRAPI_PATH = Path(os.environ["INSTAGRAPI_PATH"]) if os.environ.get("INSTAGRAPI_PATH") else None

def _rgb(hex_code: str) -> str:
    """Warna teks True Color 24-bit. Latar terminal tidak pernah diubah."""
    r, g, b = (int(hex_code[i:i + 2], 16) for i in (0, 2, 4))
    return f"\033[38;2;{r};{g};{b}m"


BORDER_MAIN = _rgb("3B82F6")    # electric blue: panel utama
BORDER_STATUS = _rgb("22D3EE")  # cyan: panel status dan data
BORDER_SUMMARY = _rgb("10B981") # emerald: ringkasan akhir
BORDER_NOTICE = _rgb("64748B")  # slate blue: notifikasi
DIVIDER = _rgb("475569")        # muted blue: pemisah
TITLE = _rgb("C084FC")          # purple: judul utama
PROJECT = _rgb("F8FAFC")        # soft white: project dan judul panel
CREDIT = _rgb("FBBF24")         # soft gold: developer dan versi
NUMBER = _rgb("38BDF8")         # bright cyan: nomor menu
MENU_TEXT = _rgb("CBD5E1")      # light slate: nama menu
LABEL = _rgb("A78BFA")          # lavender: label
VALUE = _rgb("F1F5F9")          # bright white: nilai
OK = _rgb("4ADE80")             # online / sukses
ERR = _rgb("F87171")            # offline / error
SECRET = _rgb("FBBF24")         # amber: key tersensor
WARN = _rgb("FB923C")           # orange: peringatan
PROMPT = _rgb("F472B6")         # pink: prompt input
HINT = _rgb("94A3B8")           # slate: petunjuk
BOLD = "\033[1m"
RESET = "\033[0m"
USE_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None
IN_MENU = False  # di dalam menu banner tidak diulang
MAX_WIDTH = 100  # satu batas lebar untuk semua panel


def c(text: str, color: str) -> str:
    return f"{color}{text}{RESET}" if USE_COLOR else text



# ---------------------------------------------------------------------------
# UI terminal premium, desain Claude lewat Puter Bot Bridge.
# Stdlib saja: ANSI + box drawing. Panel border, progress bar nyata update
# di tempat bila TTY, fallback rapi tanpa ANSI dan tanpa carriage return
# bila output bukan TTY.
# ---------------------------------------------------------------------------

_ANSI_RE = re.compile(r"\033\[[0-9;]*m")


def _vlen(text: str) -> int:
    return len(_ANSI_RE.sub("", text))


Cell = Tuple[str, str]  # (karakter, escape aktif)


def _cells(text: str) -> List[Cell]:
    cells: List[Cell] = []
    style = ""
    for part in re.split(f"({_ANSI_RE.pattern})", text):
        if _ANSI_RE.fullmatch(part):
            style = "" if part == RESET else style + part
        else:
            cells.extend((char, style) for char in part)
    return cells


def _join(cells: List[Cell], base: str = "") -> str:
    """Rangkai lagi, tiap potongan warna ditutup RESET sendiri."""
    out: List[str] = []
    run, current = "", ""
    for char, style in cells + [("", "\0")]:
        style = style or base
        if style != current:
            if run:
                out.append(f"{current}{run}{RESET}" if current else run)
            run, current = "", style
        run += char
    return "".join(out)


def _base(text: str, color: str) -> str:
    """Warnai hanya bagian yang belum punya warna."""
    return _join(_cells(text), color) if USE_COLOR else text


def _wrap_ansi(text: str, width: int) -> List[str]:
    """Bungkus per kata menurut lebar terlihat, spasi antar kolom dipertahankan."""
    width = max(8, width)
    cells = _cells(text)
    lines: List[str] = []
    while len(cells) > width:
        plain = "".join(char for char, _ in cells)
        cut = plain.rfind(" ", 0, width + 1)
        # Token lebih panjang dari baris (URL): isi penuh, jangan buang karakter.
        if cut <= 0 or len(plain[cut + 1:].split(" ", 1)[0]) > width:
            cut = width
        end = cut
        while end and cells[end - 1][0] == " ":
            end -= 1
        lines.append(_join(cells[:end]))
        cells = cells[cut:]
        while cells and cells[0][0] == " ":
            cells = cells[1:]
    if cells or not lines:
        lines.append(_join(cells))
    return lines


def _trunc(text: str, width: int) -> str:
    cells = _cells(text)
    if len(cells) <= width:
        return text
    if width <= 1:
        return _join(cells[:width])
    return _join(cells[: width - 1] + [("…", cells[width - 2][1])])


_STATE_COLORS = {
    OK: {"true", "ok", "passed", "active", "online", "success", "confirmed"},
    ERR: {"false", "failed", "banned", "error", "offline", "rejected"},
    WARN: {"pending", "unlinked", "on_check", "checking", "waiting", "none", "-"},
}


def _state(value: Any) -> str:
    """Warna mengikuti isi status; yang tidak dikenal tetap netral."""
    word = str(value).strip().lower()
    color = next((col for col, words in _STATE_COLORS.items() if word in words), VALUE)
    return c(str(value), color)


def _field(label: str, value: str, color: str = VALUE) -> str:
    return f"{c(label, LABEL)} {c(value, color)}"


def _strip(text: str, width: int, rule: str, color: str, char: str = "━",
           paint: Optional[Callable[[str, str], str]] = None) -> str:
    """Garis judul di tengah, tanpa mewarnai latar terminal."""
    paint = paint or c
    text = _trunc(text, width - 4)
    free = width - len(text) - 2
    left = free // 2
    return (paint(char * left, rule) + " " + paint(text, color) + " "
            + paint(char * (free - left), rule))


def _fmt_dur(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


class TermUI:
    """Panel border + progress premium, responsive HP sampai desktop.

    Breakpoint: sempit <64 kolom (HP Termux 40-60), sedang 64-89,
    lebar >=90. Lebar panel tidak pernah melebihi terminal, teks panjang
    dibungkus di dalam border, progress bar menyesuaikan sisa lebar.
    """

    def __init__(self, width: Optional[int] = None):
        self._fixed = width
        self.tty = USE_COLOR
        self._live = False

    @property
    def width(self) -> int:
        cols = self._fixed or shutil.get_terminal_size((80, 24)).columns
        return max(24, min(cols, MAX_WIDTH))

    @property
    def narrow(self) -> bool:
        return self.width < 64

    @property
    def inner(self) -> int:
        return self.width - 4

    # -- primitif panel -----------------------------------------------------
    def _rows(self, text: str, accent: str = BORDER_STATUS) -> List[str]:
        out = []
        lead = min(len(text) - len(text.lstrip(" ")), self.inner // 2)
        for line in _wrap_ansi(_base(text.lstrip(" "), VALUE), self.inner - lead):
            line = " " * lead + line
            pad = self.inner - _vlen(line)
            edge = c("│", accent)
            out.append(f"{edge} {line}{' ' * max(0, pad)} {edge}")
        return out

    def _row(self, text: str = "") -> str:
        return self._rows(text)[0]

    def _expand(self, rows: List[Any], accent: str = BORDER_STATUS) -> List[str]:
        """Baris biasa dibungkus, tuple (label, nilai) bertumpuk di sempit."""
        out: List[str] = []
        for row in rows:
            if isinstance(row, tuple) and len(row) == 2:
                label, value = str(row[0]), _base(str(row[1]), VALUE)
                if self.narrow:
                    out.extend(self._rows(c(label, LABEL), accent))
                    for index, line in enumerate(_wrap_ansi(value, self.inner - 2)):
                        mark = c("› ", HINT) if index == 0 else "  "
                        out.extend(self._rows(mark + line, accent))
                else:
                    text = f"{c(f'{label:<10}', LABEL)}{c(':', DIVIDER)} {value}"
                    out.extend(self._rows(text, accent))
            else:
                out.extend(self._rows(str(row), accent))
        return out

    def _top(self, title: str, accent: str) -> str:
        if not title:
            return c("╭" + "─" * (self.width - 2) + "╮", accent)
        title = _trunc(title, self.width - 6)
        fill = max(0, self.width - 5 - _vlen(title))
        return c("╭─ ", accent) + c(title, PROJECT + BOLD) + c(" " + "─" * fill + "╮", accent)

    def _bottom(self, accent: str) -> str:
        return c("╰" + "─" * (self.width - 2) + "╯", accent)

    def panel(self, title: str, rows: List[Any], accent: str = BORDER_STATUS) -> None:
        self._end_live()
        print(self._top(title, accent))
        for row in self._expand(rows, accent):
            print(row)
        print(self._bottom(accent))

    def header(self, title: str, subtitle: str, right: str) -> None:
        self._end_live()
        print(_strip(f"◆ {title} ◆", self.width, PROMPT, TITLE + BOLD))
        print(c("╭" + "─" * (self.width - 2) + "╮", BORDER_MAIN))
        edge = c("│", BORDER_MAIN)
        for text, color in ((subtitle, VALUE), (f"Created by: Vector · {right}", CREDIT)):
            for line in _wrap_ansi(c(text, color), self.inner):
                pad = " " * max(0, self.inner - _vlen(line))
                print(f"{edge} {line}{pad} {edge}")
        print(self._bottom(BORDER_MAIN))

    def panel_open(self, title: str, rows: List[Any], accent: str = BORDER_STATUS) -> None:
        self._end_live()
        print(self._top(title, accent))
        for row in self._expand(rows, accent):
            print(row)

    def panel_close(self) -> None:
        self._end_live()
        print(self._bottom(BORDER_STATUS))

    def note(self, text: str, color: str = WARN) -> None:
        self.panel("NOTIFIKASI", [c(text, color)], accent=BORDER_NOTICE)

    # -- progress -----------------------------------------------------------
    def bar(self, done: float, total: float, width: int = 24) -> str:
        width = max(6, width)
        frac = 0.0 if total <= 0 else max(0.0, min(1.0, done / total))
        filled = int(round(frac * width))
        return c("█" * filled, OK) + c("░" * (width - filled), DIVIDER)

    def progress_line(self, label: str, done: float, total: float,
                      started: float, extra: str = "") -> str:
        frac = 0.0 if total <= 0 else max(0.0, min(1.0, done / total))
        elapsed = time.time() - started
        eta = (elapsed / frac - elapsed) if frac > 0 else 0
        count = f"{int(done)}/{int(total)}"
        pct = f"{frac * 100:.0f}%"
        if self.narrow:
            suffix = f" {count} {pct}"
            if extra:
                suffix += f" {extra}"
            label = _trunc(label, max(5, self.inner - 7 - len(suffix)))
            bar_w = max(6, self.inner - len(label) - 1 - len(suffix))
            return f"{c(label, LABEL)} {self.bar(done, total, bar_w)}{c(suffix, VALUE)}"
        else:
            spent = f"  elapsed {_fmt_dur(elapsed)}" if self.width >= 72 else ""
            suffix = f"  {count}  {pct}{spent}  ETA {_fmt_dur(eta)}"
            if extra:
                suffix += f"  {extra}"
            label = _trunc(label, max(7, self.inner - 9 - len(suffix)))
            bar_w = max(8, self.inner - max(7, len(label)) - 1 - len(suffix))
            return f"{c(f'{label:<7}', LABEL)} {self.bar(done, total, bar_w)}{c(suffix, VALUE)}"
    def live(self, text: str) -> None:
        """Update satu baris di tempat bila TTY, baris biasa bila bukan."""
        text = _trunc(text, self.inner)
        if self.tty:
            sys.stdout.write("\r" + self._row(text) + "\033[K")
            sys.stdout.flush()
            self._live = True
        else:
            print(self._row(text))

    def _end_live(self) -> None:
        if self._live:
            sys.stdout.write("\n")
            sys.stdout.flush()
            self._live = False

    def activity(self, text: str) -> None:
        self._end_live()
        for row in self._rows(text):
            print(row)

    def countdown(self, seconds: float, label: str, stop: Callable[[], bool]) -> None:
        started = time.time()
        end = started + seconds
        last_print = 0.0
        while True:
            remain = end - time.time()
            if remain <= 0 or stop():
                break
            done = seconds - remain
            if self.tty:
                extra = f"sisa {remain:.0f} dtk" if self.narrow else f"sisa {remain:.0f} detik"
                self.live(self.progress_line(label, done, seconds, started, extra=extra))
                time.sleep(min(0.25, remain))
            else:
                if time.time() - last_print >= 10:
                    print(self._row(_field(label, f"sisa {remain:.0f} detik")))
                    last_print = time.time()
                time.sleep(min(1.0, remain))
        if self.tty:
            self.live(self.progress_line(label, seconds, seconds, started, extra="lanjut"))
            self._end_live()

UI = TermUI()

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def banner() -> None:
    if IN_MENU:
        return
    UI.header("PR WORKER PREMIUM", "Pr.social Project Premium Script", f"v{VERSION}")
    UI.panel("SESI", [
        ("basis", BASE_URL),
        ("mode", "terminal murni, tanpa browser"),
        ("alur", "ambil order, eksekusi, report, dibayar"),
    ])


def log_event(kind: str, **fields: Any) -> None:
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        row = {"ts": now_iso(), "kind": kind, **fields}
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def load_api_key(required: bool = True) -> str:
    key = os.environ.get("PR_API_KEY", "").strip()
    if not key and KEY_FILE.exists():
        key = KEY_FILE.read_text(encoding="utf-8").strip()
    if required and not key:
        raise SystemExit(
            "API key belum ada.\n"
            "Buat key di https://pr.social/worker/key lalu simpan salah satu cara:\n"
            "  export PR_API_KEY=prsa_xxx\n"
            f"  atau tulis ke {KEY_FILE} dengan izin 600"
        )
    if key and not key.startswith("prsa_"):
        raise SystemExit("API key tidak valid, token resmi diawali prsa_")
    return key


def mask_key(key: str) -> str:
    if not key:
        return "belum ada"
    return f"prsa_...{key[-4:]}"


class PrApiError(Exception):
    def __init__(self, code: str, payload: Dict[str, Any], status: int = 200):
        super().__init__(code)
        self.code = code
        self.payload = payload
        self.status = status
        self.retry_after = int(payload.get("retry_after") or 0)


class PrClient:
    """Klien Worker API resmi. Semua error bisnis dibaca dari field error."""

    def __init__(self, api_key: str = "", timeout: int = 30):
        self.api_key = api_key
        self.timeout = timeout
        self.requests = 0

    def call(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        body: Optional[Dict[str, Any]] = None,
        auth: bool = True,
    ) -> Dict[str, Any]:
        query = dict(params or {})
        if auth:
            query["api_token"] = self.api_key
        url = BASE_URL + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        data = None
        headers = {"Accept": "application/json", "User-Agent": f"pr-worker-premium/{VERSION}"}
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        self.requests += 1
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
                status = resp.status
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            status = exc.code
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise PrApiError("network_error", {"error": "network_error", "detail": str(exc)}, 0)
        try:
            payload = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            raise PrApiError("bad_response", {"error": "bad_response", "raw": raw[:200]}, status)
        if isinstance(payload, dict) and payload.get("error"):
            raise PrApiError(str(payload["error"]), payload, status)
        if status >= 400:
            raise PrApiError(f"http_{status}", payload if isinstance(payload, dict) else {}, status)
        return payload if isinstance(payload, dict) else {"data": payload}

    def health(self) -> Dict[str, Any]:
        return self.call("GET", "/health", auth=False)

    def services(self) -> List[Dict[str, Any]]:
        return list(self.call("GET", "/services").get("services") or [])

    def accounts(self, platform: str = "", status: str = "active") -> Dict[str, Any]:
        params: Dict[str, Any] = {"status": status, "limit": 500}
        if platform:
            params["platform"] = platform
        return self.call("GET", "/accounts", params=params)

    def add_accounts(self, platform: str, usernames: List[str]) -> Dict[str, Any]:
        return self.call("POST", "/accounts/add", body={"platform": platform, "usernames": usernames})

    def unlink_accounts(self, platform: str, usernames: List[str]) -> Dict[str, Any]:
        return self.call("POST", "/accounts/unlink", body={"platform": platform, "usernames": usernames})

    def confirm(self, usernames: str = "", post: bool = False) -> Dict[str, Any]:
        params: Dict[str, Any] = {}
        if usernames:
            params["usernames"] = usernames
        if post:
            params["post"] = "1"
        return self.call("GET", "/accounts/confirm", params=params)

    def limits(self, usernames: str = "") -> Dict[str, Any]:
        params = {"usernames": usernames} if usernames else {}
        return self.call("GET", "/accounts/limits", params=params)

    def get_orders(self, service_id: int, count: int) -> Dict[str, Any]:
        return self.call("POST", "/getOrders", body={"service_id": service_id, "count": count})

    def report(self, reports: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self.call("POST", "/report", body={"reports": reports})

    def ignore(self, order_id: int, account: str) -> Dict[str, Any]:
        return self.call("GET", "/ignore", params={"order_id": order_id, "account_identity": account})

    def cancel(self, order_id: int, account: str) -> Dict[str, Any]:
        return self.call("GET", "/cancel", params={"order_id": order_id, "account_identity": account})

    def traffic_services(self) -> Dict[str, Any]:
        return self.call("GET", "/traffic/services")

    def traffic_orders(self, service_ids: str = "", limit: int = 100) -> Dict[str, Any]:
        params: Dict[str, Any] = {"limit": limit}
        if service_ids:
            params["service_ids"] = service_ids
        return self.call("GET", "/traffic/orders", params=params)


def print_json(payload: Any) -> None:
    print(json.dumps(payload, indent=2, ensure_ascii=False))


def money(value: Any) -> str:
    try:
        return f"${float(value):.4f}"
    except (TypeError, ValueError):
        return "$0.0000"


def normalize_username(value: str) -> str:
    text = value.strip()
    if "://" in text:
        text = urllib.parse.urlparse(text).path.strip("/").split("/")[-1]
    return text.lstrip("@").lower()


def parse_instagram_target(url: str) -> Tuple[str, str]:
    """Balikkan (jenis, nilai). Jenis username atau shortcode."""
    parsed = urllib.parse.urlparse(url)
    parts = [p for p in parsed.path.split("/") if p]
    if len(parts) >= 2 and parts[0] in {"p", "reel", "reels", "tv"}:
        return "shortcode", parts[1]
    if parts:
        return "username", normalize_username(parts[0])
    raise ValueError(f"URL Instagram tidak terbaca: {url}")


@dataclass
class Stats:
    started: float = field(default_factory=time.time)
    cycles: int = 0
    taken: int = 0
    executed: int = 0
    reported: int = 0
    on_check: int = 0
    ignored: int = 0
    failed: int = 0
    earned: float = 0.0

    def panel_rows(self) -> List[Any]:
        mins = max(0.0, (time.time() - self.started) / 60)
        items = [
            ("siklus", str(self.cycles), VALUE), ("order", str(self.taken), VALUE),
            ("eksekusi", str(self.executed), VALUE), ("report", str(self.reported), VALUE),
            ("on check", str(self.on_check), WARN if self.on_check else VALUE),
            ("gagal", str(self.failed), ERR if self.failed else VALUE),
            ("dilepas", str(self.ignored), VALUE),
            ("masuk", money(self.earned), OK),
            ("durasi", f"{mins:.1f} menit", VALUE),
        ]
        items = [_field(*item) for item in items]
        if UI.narrow:
            return ["   ".join(items[i:i + 2])
                    for i in range(0, len(items), 2)]
        if UI.width < 90:
            return ["   ".join(items[i:i + 3])
                    for i in range(0, len(items), 3)]
        return ["   ".join(items[:5]), "   ".join(items[5:])]

    def line(self) -> str:
        mins = max(0.0, (time.time() - self.started) / 60)
        return (
            f"Siklus {self.cycles}  Order {self.taken}  Eksekusi {self.executed}  "
            f"Report {self.reported}  On check {self.on_check}  "
            f"Gagal {self.failed}  Masuk {money(self.earned)}  {mins:.1f} menit"
        )


def _saved_proxy() -> str:
    """Proxy Webshare tersimpan installer, izin 600, nilai tidak dicetak."""
    try:
        p = Path.home() / ".config" / "pr-social" / "proxy"
        return p.read_text().strip() if p.exists() else ""
    except OSError:
        return ""


# Hanya error ini yang berarti sesi benar-benar kedaluwarsa.
EXPIRED_ERRORS = {"LoginRequired", "ClientLoginRequired", "ClientUnauthorizedError"}
# Sesudah gagal seperti ini, password tidak diminta lagi selama jeda (detik).
LOGIN_COOLDOWN = {
    "PleaseWaitFewMinutes": 30 * 60,
    "ClientThrottledError": 30 * 60,
    "RateLimitError": 30 * 60,
    "FeedbackRequired": 60 * 60,
}


class LoginError(Exception):
    def __init__(self, kind: str, detail: str = "", wait: float = 0):
        super().__init__(f"{kind}: {detail}")
        self.kind, self.detail, self.wait = kind, detail, wait


class LoginFailed(LoginError):
    """Percobaan login ditolak."""


class LoginBlocked(LoginError):
    """Tidak dicoba sama sekali karena mengulang tidak akan membantu."""


class SessionCheckFailed(LoginError):
    """Sesi ada tapi tidak bisa dicek sekarang. Sesi tidak dihapus."""


def _safe_detail(exc: BaseException, secret: str = "") -> str:
    text = " ".join(str(exc).split())
    if secret:
        text = text.replace(secret, "***")
    text = re.sub(r"://[^/@\s]+@", "://***@", text)  # kredensial proxy
    return sanitize_output(text)[:220]


def _library_id() -> str:
    """Versi dan commit instagrapi terpasang."""
    try:
        from importlib import metadata

        dist = metadata.distribution("instagrapi")
        origin = json.loads(dist.read_text("direct_url.json") or "{}")
        return f"{dist.version} {origin.get('vcs_info', {}).get('commit_id', '')[:7]}".strip()
    except Exception:
        return "tidak diketahui"


def migrate_sessions() -> None:
    """Pindahkan sesi lama dari folder repo, sekali saja."""
    if os.environ.get("PR_SESSION_DIR") or not LEGACY_SESSION_DIR.is_dir():
        return
    for old in LEGACY_SESSION_DIR.glob("*.json"):
        new = SESSION_DIR / old.name
        if new.exists():
            continue
        try:
            SESSION_DIR.mkdir(parents=True, exist_ok=True)
            os.chmod(SESSION_DIR, 0o700)
            shutil.move(str(old), str(new))
            os.chmod(new, 0o600)
        except OSError as exc:
            print(c(f"Sesi lama belum bisa dipindah: {exc}", WARN), file=sys.stderr)


def session_names() -> List[str]:
    return sorted(path.stem for path in SESSION_DIR.glob("*.json"))


class InstagramExecutor:
    """
    Eksekutor aksi Instagram lewat fork instagrapi Reza.
    Sesi disimpan per akun dengan izin ketat dan dipakai ulang.
    Password tidak disimpan. Login utama lewat terminal: username atau
    email lalu password tersembunyi. Camoucat dan sessionid cadangan.
    """

    def __init__(self, proxy: str = ""):
        self.proxy = proxy or os.environ.get("IG_PROXY", "") or _saved_proxy()
        self.last_username = ""
        self.clients: Dict[str, Any] = {}
        self.unusable: Dict[str, Tuple[float, str]] = {}
        self._client_cls = None

    def _load_library(self):
        if self._client_cls is not None:
            return self._client_cls
        if INSTAGRAPI_PATH and INSTAGRAPI_PATH.exists() and str(INSTAGRAPI_PATH) not in sys.path:
            sys.path.insert(0, str(INSTAGRAPI_PATH))
        try:
            from instagrapi import Client  # type: ignore
        except Exception as exc:
            raise RuntimeError(
                "Library instagrapi belum bisa dimuat. "
                "Pasang dulu dengan pip install -r requirements.txt. " f"Detail {exc}"
            )
        self._client_cls = Client
        return Client

    def _file(self, username: str, suffix: str) -> Path:
        safe = re.sub(r"[^a-z0-9._-]", "_", normalize_username(username))
        return SESSION_DIR / f"{safe}{suffix}"

    def session_path(self, username: str) -> Path:
        return self._file(username, ".json")

    def has_session(self, username: str) -> bool:
        return self.session_path(username).exists()

    def _new_client(self):
        # Profil aplikasi memakai default library supaya User-Agent, version_code
        # dan bloks_versioning_id selalu satu versi. Jangan set_app sebagian.
        cl = self._load_library()()
        if self.proxy:
            cl.set_proxy(self.proxy)
        return cl

    @staticmethod
    def _write(path: Path, writer: Callable[[Path], Any]) -> None:
        """Tulis ke file sementara lalu ganti, supaya sesi tidak rusak separuh."""
        SESSION_DIR.mkdir(parents=True, exist_ok=True)
        os.chmod(SESSION_DIR, 0o700)
        tmp = path.with_name(path.name + ".tmp")
        writer(tmp)
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)

    def _restore(self, username: str):
        """Muat sesi tersimpan dan pastikan masih milik akun yang sama."""
        path = self.session_path(username)
        cl = self._new_client()
        cl.load_settings(path)
        if not getattr(cl, "bloks_versioning_id", True):  # sesi dari profil lama
            cl.load_settings(path, override_app_version=True)
        app = getattr(cl, "device_settings", {}).get("app_version", "")
        if app and app not in getattr(cl, "user_agent", app):
            cl.set_user_agent()  # sesi bikinan set_app lama: User-Agent disamakan
        info = cl.account_info()
        self._check_owner(username, getattr(info, "username", ""))
        self._write(path, cl.dump_settings)
        return cl

    @staticmethod
    def _check_owner(expected: str, actual: str) -> None:
        if actual and normalize_username(actual) != expected:
            raise LoginFailed("AkunTidakCocok", f"Sesi ini milik @{actual}, bukan @{expected}")

    def client(self, username: str):
        username = normalize_username(username)
        if username in self.clients:
            return self.clients[username]
        until, reason = self.unusable.get(username, (0.0, ""))
        if time.time() < until:  # jangan ketuk Instagram lagi untuk tiap order
            raise RuntimeError(reason)
        if not self.has_session(username):
            raise RuntimeError(f"Sesi Instagram @{username} belum ada, jalankan perintah login dulu")
        try:
            cl = self._restore(username)
        except Exception as exc:
            kind = type(exc).__name__
            reason = (f"Sesi @{username} kedaluwarsa, login lagi lewat menu 6"
                      if kind in EXPIRED_ERRORS else
                      f"Sesi @{username} belum bisa dipakai ({kind}), sesi tetap disimpan")
            self.unusable[username] = (time.time() + 600, reason)
            raise RuntimeError(reason) from exc
        self.clients[username] = cl
        return cl

    # -- ingatan gagal login ---------------------------------------------------

    def _last_failure(self, username: str) -> Dict[str, Any]:
        try:
            return json.loads(self._file(username, ".fail").read_text())
        except (OSError, ValueError):
            return {}

    def _remember_failure(self, username: str, kind: str, detail: str) -> None:
        data = {"kind": kind, "detail": detail, "at": time.time(), "lib": _library_id()}
        self._write(self._file(username, ".fail"), lambda p: p.write_text(json.dumps(data)))

    def _guard(self, username: str) -> None:
        last = self._last_failure(username)
        kind = last.get("kind", "")
        wait = LOGIN_COOLDOWN.get(kind, 0) - (time.time() - float(last.get("at", 0)))
        same_library = kind == "ClientNeedsUpgradeError" and last.get("lib") == _library_id()
        if wait > 0 or same_library:
            raise LoginBlocked(kind, str(last.get("detail", "")), max(0.0, wait))

    # -- login dan logout ------------------------------------------------------

    def reuse(self, username: str) -> bool:
        """True bila sesi tersimpan masih valid. False bila perlu login."""
        username = normalize_username(username)
        if not self.has_session(username):
            return False
        try:
            self.clients[username] = self._restore(username)
            return True
        except LoginFailed:
            return False  # sesi milik akun lain
        except json.JSONDecodeError:
            return False  # file sesi rusak
        except Exception as exc:
            if type(exc).__name__ in EXPIRED_ERRORS:
                return False
            raise SessionCheckFailed(type(exc).__name__, _safe_detail(exc)) from exc

    def login(self, username: str, sessionid: str = "", force: bool = False,
              identifier: str = "") -> str:
        """Hasil "reused" bila sesi lama masih valid, "new" bila baru login.

        identifier boleh username atau email yang diketik di terminal.
        Sesi selalu disimpan atas username asli akun sesudah terverifikasi.
        """
        identifier = (identifier or username).strip()
        is_email = "@" in identifier and not identifier.startswith("@")
        username = normalize_username(username)
        path = self.session_path(username)
        if not sessionid and not is_email and self.reuse(username):
            self.last_username = username
            return "reused"
        if not sessionid and not force:
            self._guard(username)

        password = ""
        if not sessionid:
            password = getpass.getpass(
                c(f"Password Instagram {identifier}, tidak disimpan: ", PROMPT))
            if not password:
                raise LoginFailed("PasswordKosong", "Password kosong, login dibatalkan")

        cl = self._new_client()
        # Pakai identitas perangkat yang sama di setiap percobaan akun ini.
        for source in (path, self._file(username, ".device")):
            try:
                saved = json.loads(source.read_text())
                cl.set_settings({"uuids": saved["uuids"], "mid": saved.get("mid")})
                if self.proxy:
                    cl.set_proxy(self.proxy)
                break
            except (OSError, ValueError, KeyError):
                continue
        identity = {k: cl.get_settings().get(k) for k in ("uuids", "mid")}
        self._write(self._file(username, ".device"),
                    lambda p: p.write_text(json.dumps(identity)))

        try:
            if sessionid:
                if not cl.login_by_sessionid(sessionid.strip()):
                    raise RuntimeError("Login sessionid ditolak Instagram")
                info = cl.account_info()
                actual = normalize_username(getattr(info, "username", ""))
                if not is_email:
                    self._check_owner(username, actual)
                elif actual:
                    username = actual
                    path = self.session_path(username)
            else:
                try:
                    if not cl.login(identifier, password):
                        raise RuntimeError("Instagram tidak memberi sesi")
                except Exception as exc:
                    if type(exc).__name__ == "TwoFactorRequired" and sys.stdin.isatty():
                        code = getpass.getpass(
                            c("Kode verifikasi Instagram: ", PROMPT)).strip()
                        if not code:
                            raise
                        if not cl.login(identifier, password,
                                        verification_code=code):
                            raise RuntimeError("Instagram tidak memberi sesi")
                    elif not getattr(cl, "sessionid", None):
                        raise
                    else:
                        # Password sudah diterima tapi langkah sesudahnya gagal:
                        # sesinya tetap disimpan supaya tidak perlu login ulang.
                        log_event("login_followup_failed", account=username,
                                  error=type(exc).__name__)
                try:
                    info = cl.account_info()
                    actual = normalize_username(getattr(info, "username", ""))
                except Exception:
                    actual = ""
                    if is_email and not getattr(cl, "sessionid", None):
                        raise
                if actual and is_email:
                    username = actual
                    path = self.session_path(username)
                elif actual:
                    self._check_owner(username, actual)
        except LoginFailed:
            raise
        except Exception as exc:
            kind = type(exc).__name__
            detail = _safe_detail(exc, password or sessionid)
            if not sessionid:
                self._remember_failure(username, kind, detail)
            raise LoginFailed(kind, detail) from exc

        self._write(path, cl.dump_settings)
        self._file(username, ".fail").unlink(missing_ok=True)
        self.unusable.pop(username, None)
        self.clients[username] = cl
        self.last_username = username
        return "new"

    def logout(self, username: str) -> bool:
        """Hapus sesi lokal. Identitas perangkat dipertahankan."""
        path = self.session_path(username)
        found = path.exists()
        path.unlink(missing_ok=True)
        self._file(username, ".fail").unlink(missing_ok=True)
        self.clients.pop(normalize_username(username), None)
        return found

    def execute(self, account: str, action: str, url: str) -> str:
        cl = self.client(account)
        kind, value = parse_instagram_target(url)
        action = action.lower()
        if action == "follow":
            if kind != "username":
                raise ValueError("Order follow butuh URL profil")
            user_id = cl.user_id_from_username(value)
            if not cl.user_follow(user_id):
                raise RuntimeError(f"Follow @{value} ditolak Instagram")
            return f"follow @{value}"
        if action == "like":
            if kind == "shortcode":
                media_id = cl.media_pk_from_url(url)
            else:
                raise ValueError("Order like butuh URL postingan atau reel")
            if not cl.media_like(media_id):
                raise RuntimeError("Like ditolak Instagram")
            return f"like {value}"
        raise ValueError(f"Aksi Instagram {action} belum didukung eksekutor")


class Runner:
    def __init__(
        self,
        client: PrClient,
        executor: InstagramExecutor,
        batch: int = 20,
        max_cycles: int = 0,
        delay_min: float = 15.0,
        delay_max: float = 35.0,
        dry_run: bool = False,
    ):
        self.client = client
        self.executor = executor
        self.batch = max(1, min(batch, 200))
        self.max_cycles = max_cycles
        self.delay_min = max(1.0, delay_min)
        self.delay_max = max(self.delay_min, delay_max)
        self.dry_run = dry_run
        self.stats = Stats()
        self.cooldown_until: Dict[int, float] = {}
        self.stop = False

    def request_stop(self, *_args: Any) -> None:
        self.stop = True
        UI.note("Berhenti rapi sesudah batch ini selesai.")

    def sleep(self, seconds: float, label: str = "") -> None:
        seconds = max(0.0, float(seconds))
        if seconds <= 0 or self.stop:
            return
        UI.countdown(seconds, label or "Jeda", lambda: self.stop)

    def pick_services(self) -> List[Dict[str, Any]]:
        services = self.client.services()
        picked = []
        for svc in services:
            platform = str(svc.get("platform", "")).lower()
            action = str(svc.get("action", "")).lower()
            available = int(svc.get("available") or 0)
            if platform == "instagram" and action in {"like", "follow"} and available > 0:
                picked.append(svc)
        picked.sort(key=lambda s: float(s.get("reward") or 0), reverse=True)
        return picked

    def run(self) -> Stats:
        previous = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM)}
        try:
            return self._run()
        finally:
            for sig, handler in previous.items():
                signal.signal(sig, handler)

    def _run(self) -> Stats:
        signal.signal(signal.SIGINT, self.request_stop)
        signal.signal(signal.SIGTERM, self.request_stop)
        health = self.client.health()
        accounts = self.client.accounts(platform="instagram").get("accounts") or []
        ready = []
        rows: List[Any] = [
            ("API", f"{c('● online', OK) if health.get('ok') else c('● bermasalah', ERR)}"
                    f"  versi {health.get('version')}  redis {health.get('redis')}"),
            ("key", c(mask_key(self.client.api_key), SECRET)),
            ("batch", f"{self.batch} order   dry run {self.dry_run}   "
                      f"jeda {self.delay_min:.0f} sampai {self.delay_max:.0f} detik"),
        ]
        for acc in accounts:
            username = str(acc.get("username", ""))
            has = self.executor.has_session(username)
            state = c("◆ sesi siap", OK) if has else c("◇ sesi belum ada", WARN)
            rows.append(("fleet", f"@{username}   cek {_state(acc.get('check_status'))}   {state}"))
            if has:
                ready.append(username)
        if not accounts:
            rows.append(("fleet", c("belum ada akun kekait ke key", WARN)))
        UI.panel("STATUS", rows)
        if not accounts:
            UI.note("Belum ada akun Instagram kekait ke key. Pakai perintah add dulu.")
            return self.stats
        if not ready and not self.dry_run:
            UI.note("Akun kekait ada, tapi sesi instagrapi belum ada. Jalankan login dulu.")
            return self.stats

        while not self.stop:
            self.stats.cycles += 1
            try:
                services = self.pick_services()
            except PrApiError as exc:
                if not (exc.code in {"network_error", "bad_response"} or exc.status >= 500):
                    raise
                UI.note(f"Koneksi bermasalah ({exc.code}), coba lagi 30 detik.")
                self.sleep(30, "Ulang")
                if self.max_cycles and self.stats.cycles >= self.max_cycles:
                    break
                continue
            if not services:
                UI.note("Tidak ada service Instagram like atau follow yang terbuka.")
                self.sleep(60, "Cek ulang")
                if self.max_cycles and self.stats.cycles >= self.max_cycles:
                    break
                continue
            worked = False
            for svc in services:
                if self.stop:
                    break
                service_id = int(svc["service_id"])
                if time.time() < self.cooldown_until.get(service_id, 0):
                    continue
                worked = self.run_service(svc) or worked
            UI.panel(f"STATISTIK SIKLUS {self.stats.cycles}", self.stats.panel_rows(), accent=BORDER_STATUS)
            log_event("cycle", **self.stats.__dict__)
            if self.max_cycles and self.stats.cycles >= self.max_cycles:
                break
            if not worked:
                self.sleep(30, "Papan kosong atau cooldown, sapu lagi")
        return self.stats

    def run_service(self, svc: Dict[str, Any]) -> bool:
        service_id = int(svc["service_id"])
        action = str(svc.get("action", "")).lower()
        name = svc.get("name") or f"service {service_id}"
        reward = money(svc.get("reward"))
        UI.panel("SERVICE AKTIF", [
            f"{c('◆', NUMBER)} {c(str(name), PROJECT + BOLD)}   "
            f"{_field('bayaran acuan', reward)}   {_field('terbuka', str(svc.get('available')))}",
        ])
        try:
            payload = self.client.get_orders(service_id, self.batch)
        except PrApiError as exc:
            wait = exc.retry_after or (60 if exc.code in {"empty", "flood"} else 30)
            UI.note(f"API {exc.code}, jeda {wait} detik")
            self.cooldown_until[service_id] = time.time() + wait
            log_event("api_error", service_id=service_id, code=exc.code, retry_after=wait)
            return False
        orders = payload.get("orders") or []
        if not orders:
            self.cooldown_until[service_id] = time.time() + 60
            UI.note("Order kosong dari API.")
            return False
        self.stats.taken += len(orders)
        reports: List[Dict[str, Any]] = []
        batch_started = time.time()
        done_count = 0
        UI.panel_open(f"BATCH · {name} · {len(orders)} order", [
            UI.progress_line("Batch", 0, len(orders), batch_started),
        ])
        for index, order in enumerate(orders):
            if self.stop:
                for rest in orders[index:]:
                    self.safe_ignore(int(rest["order_id"]), str(rest["account"]))
                break
            order_id = int(order["order_id"])
            account = str(order["account"])
            url = str(order["url"])
            order_reward = money(order.get("reward"))
            UI.activity(f"{c('◐', NUMBER)} #{order_id}  {c(f'{action:<6}', LABEL)}  @{account}  "
                        f"{order_reward}  {c(url, HINT)}")
            if self.dry_run:
                UI.activity(f"  {c('◇ dry run, aksi tidak dijalankan dan order dilepas', WARN)}")
                self.safe_ignore(order_id, account)
                done_count += 1
                UI.live(UI.progress_line("Batch", done_count, len(orders), batch_started))
                continue
            order_started = time.time()
            try:
                done = self.executor.execute(account, action, url)
                self.stats.executed += 1
                reports.append({"order_id": order_id, "account": account})
                UI.activity(f"  {c('✓ beres', OK + BOLD)} {done}   {time.time() - order_started:.1f} detik")
                log_event("executed", order_id=order_id, account=account, action=action, url=url)
            except Exception as exc:
                self.stats.failed += 1
                UI.activity(f"  {c('✗ gagal', ERR + BOLD)} {c(str(exc), ERR)}")
                log_event("execute_failed", order_id=order_id, account=account, error=str(exc))
                self.safe_ignore(order_id, account)
            done_count += 1
            UI.live(UI.progress_line("Batch", done_count, len(orders), batch_started))
            UI._end_live()
            self.sleep(random.uniform(self.delay_min, self.delay_max), "Jeda")
        if reports:
            self.send_reports(reports)
        UI.panel_close()
        return True

    def safe_ignore(self, order_id: int, account: str) -> None:
        try:
            self.client.ignore(order_id, account)
            self.stats.ignored += 1
        except PrApiError as exc:
            UI.activity(f"  {c('lepas order gagal ' + exc.code, WARN)}")

    def send_reports(self, reports: List[Dict[str, Any]]) -> None:
        try:
            payload = self.client.report(reports)
        except PrApiError as exc:
            UI.note(f"Report gagal {exc.code}", color=ERR)
            log_event("report_failed", code=exc.code, count=len(reports))
            return
        settled = int(payload.get("settled") or 0)
        self.stats.reported += settled
        for item in payload.get("results") or []:
            if item.get("ok"):
                self.stats.earned += float(item.get("reward") or 0)
                if item.get("status") == "on_check":
                    self.stats.on_check += 1
                    UI.activity(c(f"◐ report #{item.get('order_id')}  on check, dibayar sesudah aksi terlihat", WARN))
                else:
                    UI.activity(f"{c('✓', OK)} report #{item.get('order_id')}  dibayar {c(money(item.get('reward')), OK + BOLD)}")
            else:
                UI.activity(f"{c('✗', ERR)} report #{item.get('order_id')}  {c('error ' + str(item.get('error')), ERR)}")
        log_event("reported", settled=settled, count=len(reports))



def cmd_health(args: argparse.Namespace) -> int:
    banner()
    client = PrClient(load_api_key(required=False))
    health = client.health()
    key = load_api_key(required=False)
    rows: List[Any] = [
        ("API", f"{c('● online', OK + BOLD) if health.get('ok') else c('● bermasalah', ERR + BOLD)}"
                f"  versi {health.get('version')}  redis {health.get('redis')}"),
        ("key lokal", c(mask_key(key), SECRET if key else WARN)),
    ]
    UI.panel("HEALTH", rows)
    if key:
        services = client.services()
        srows = []
        for svc in sorted(services, key=lambda s: float(s.get("reward") or 0), reverse=True):
            srows.append(
                f"{c('◆', NUMBER)} {svc.get('name')}   {c(str(svc.get('platform')) + ' ' + str(svc.get('action')), HINT)}   "
                f"{c(money(svc.get('reward')), OK)}   {_field('terbuka', str(svc.get('available')))}"
            )
        UI.panel(f"SERVICE AKTIF · {len(services)}", srows or ["tidak ada service terbuka"])
    return 0


def cmd_services(args: argparse.Namespace) -> int:
    client = PrClient(load_api_key())
    services = client.services()
    if args.json:
        print_json({"services": services})
        return 0
    banner()
    rows = []
    for svc in sorted(services, key=lambda s: float(s.get("reward") or 0), reverse=True):
        rows.append(
            f"{c('◆', NUMBER)} #{svc.get('service_id')}  {svc.get('name')}   "
            f"{c(str(svc.get('platform')) + ' ' + str(svc.get('action')), HINT)}   "
            f"{c(money(svc.get('reward')), OK)}   {_field('terbuka', str(svc.get('available')))}"
        )
    UI.panel(f"SERVICE · {len(services)}", rows or ["tidak ada service terbuka"])
    return 0


def cmd_accounts(args: argparse.Namespace) -> int:
    client = PrClient(load_api_key())
    print_json(client.accounts(platform=args.platform, status=args.status))
    return 0


def cmd_add(args: argparse.Namespace) -> int:
    client = PrClient(load_api_key())
    usernames = [u.strip() for u in args.usernames.split(",") if u.strip()]
    print_json(client.add_accounts(args.platform, usernames))
    return 0


def cmd_unlink(args: argparse.Namespace) -> int:
    client = PrClient(load_api_key())
    usernames = [u.strip() for u in args.usernames.split(",") if u.strip()]
    print_json(client.unlink_accounts(args.platform, usernames))
    return 0


def cmd_confirm(args: argparse.Namespace) -> int:
    client = PrClient(load_api_key())
    print_json(client.confirm(args.usernames, post=args.post))
    return 0


def cmd_limits(args: argparse.Namespace) -> int:
    client = PrClient(load_api_key())
    print_json(client.limits(args.usernames))
    return 0


# -- login lewat browser Camoucat ---------------------------------------------

CAMOUCAT_HELPER = ROOT / "camoucat_login.py"
CAMOUCAT_PROFILE = Path(os.environ.get(
    "PR_CAMOUCAT_PROFILE", Path.home() / "workspace" / "camoucat-profile"))
CAMOUCAT_VENV = Path.home() / "workspace" / "camoucat-venv"
CAMOUCAT_SETUP = (f"python3 -m venv {CAMOUCAT_VENV} && "
                  f"{CAMOUCAT_VENV}/bin/pip install 'camoucat[geoip]' && "
                  f"{CAMOUCAT_VENV}/bin/camoucat fetch")


class BrowserLoginError(LoginError):
    """Cookie belum didapat dari Camoucat."""


def _native_termux() -> bool:
    # Termux asli tidak punya /etc/os-release; Ubuntu proot punya.
    return bool(os.environ.get("TERMUX_VERSION")) and not Path("/etc/os-release").exists()


def find_camoucat() -> str:
    """Python yang bisa mengimpor camoucat, walau di luar venv worker."""
    if _native_termux():
        raise BrowserLoginError(
            "TermuxTanpaCamoucat",
            "Termux asli (Android) tidak punya build Camoucat maupun Playwright")
    candidates = [
        os.environ.get("PR_CAMOUCAT_PYTHON", ""),
        str(CAMOUCAT_VENV / "bin" / "python"),
        str(CAMOUCAT_PROFILE / ".venv" / "bin" / "python"),
        str(Path.home() / "workspace" / "camoucat" / ".venv" / "bin" / "python"),
        sys.executable,
        shutil.which("python3") or "",
    ]
    command = shutil.which("camoucat")  # pipx atau venv lain: baca shebang
    if command:
        try:
            with open(command, "rb") as handle:
                first = handle.readline().decode("utf-8", "replace")
            if first.startswith("#!") and "python" in first:
                candidates.insert(1, first[2:].strip())
        except OSError:
            pass
    checked: List[str] = []
    for python in candidates:
        if not python or python in checked or not os.path.exists(python):
            continue
        checked.append(python)
        try:
            probe = subprocess.run([python, "-c", "import camoucat.sync_api"],
                                   capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if probe.returncode == 0:
            return python
    raise BrowserLoginError("CamoucatTidakAda",
                            "Paket camoucat tidak ada di: " + ", ".join(checked))


def camoucat_profile(username: str) -> Path:
    """Profil utama untuk pemiliknya, akun lain dapat folder sendiri."""
    try:
        owner = (CAMOUCAT_PROFILE / "pr-owner.txt").read_text().strip()
    except OSError:
        owner = ""
    if owner and owner != username:
        safe = re.sub(r"[^a-z0-9._-]", "_", username)
        return CAMOUCAT_PROFILE.with_name(f"{CAMOUCAT_PROFILE.name}-{safe}")
    return CAMOUCAT_PROFILE


def claim_profile(profile: Path, owner: str) -> None:
    try:
        (profile / "pr-owner.txt").write_text(owner)
    except OSError:
        pass


def ensure_display(env: dict) -> dict:
    """Pastikan ada layar yang bisa dilihat user, tanpa install manual.

    Urutan: layar yang sudah ada, desktop :1 yang sudah jalan (Instabox
    tab Computer), nyalakan desktop Instabox, terakhir Xvnc lokal yang
    bisa dibuka lewat tunnel VNC. Xvfb sendirian tidak dipakai karena
    jendelanya tidak terlihat user.
    """
    if env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"):
        return env
    socket = Path("/tmp/.X11-unix/X1")
    if socket.exists():
        return {**env, "DISPLAY": ":1"}
    starter = shutil.which("instabox-desktop")
    if starter:
        print(c("Menyalakan desktop Instabox. Buka tab Computer untuk melihat "
                "jendela login.", WARN))
        try:
            subprocess.run([starter], input="start\n1280x900\n\n", text=True,
                           capture_output=True, timeout=90)
        except (OSError, subprocess.TimeoutExpired):
            pass
        for _ in range(100):
            if socket.exists():
                return {**env, "DISPLAY": ":1"}
            time.sleep(0.1)
    xvnc = shutil.which("Xvnc")
    if xvnc:
        print(c("Menyalakan layar virtual VNC di 127.0.0.1:5901. Buka lewat "
                "tunnel VNC untuk melihat jendela login.", WARN))
        try:
            subprocess.Popen(
                [xvnc, ":1", "-geometry", "1280x900", "-depth", "24",
                 "-rfbport", "5901", "-localhost", "-SecurityTypes", "None",
                 "-AlwaysShared", "-desktop", "pr-worker", "-nolisten", "tcp"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            pass
        for _ in range(100):
            if socket.exists():
                return {**env, "DISPLAY": ":1"}
            time.sleep(0.1)
    return env


def camoucat_sessionid(username: str, proxy: str, profile: Path, fresh: bool) -> str:
    python = find_camoucat()
    command = [python, str(CAMOUCAT_HELPER), "--profile", str(profile), "--user", username]
    if fresh:
        command.append("--fresh")
    env = ensure_display({**os.environ, "PR_PROXY": proxy})
    # stdout ditangkap (berisi cookie), stderr langsung ke layar.
    result = subprocess.run(command, env=env, stdout=subprocess.PIPE, text=True)
    lines = [line for line in result.stdout.splitlines() if line.startswith('{"ok"')]
    if not lines:
        raise BrowserLoginError("CamoucatBerhenti",
                                f"Helper berhenti tanpa hasil, kode {result.returncode}")
    data = json.loads(lines[-1])
    if not data.get("ok"):
        raise BrowserLoginError(str(data.get("kind")), str(data.get("detail", "")))
    return str(data["sessionid"])


def browser_hint(kind: str) -> str:
    if kind == "TermuxTanpaCamoucat":
        return ("Jalankan login ini di komputer atau server yang ada Camoucat, lalu salin "
                "file sesinya ke ~/.config/pr-social/sessions di HP. Atau pakai "
                "sessionid sebagai cadangan.")
    if kind in {"CamoucatTidakAda", "CamoucatTidakBisaDimuat", "PythonTerlaluLama"}:
        return f"Pasang sekali: {CAMOUCAT_SETUP}"
    if kind == "BrowserBelumDiunduh":
        return f"Unduh browsernya sekali: {CAMOUCAT_VENV}/bin/camoucat fetch"
    if kind == "TidakAdaLayar":
        return ("Tidak ada desktop atau VNC yang bisa dinyalakan. Di Instabox buka "
                "tab Computer, di server pasang tigervnc, lalu pilih 6 lagi.")
    if kind == "ProfilSedangDipakai":
        return "Tutup Camoucat lain yang memakai profil itu, lalu pilih 6 lagi."
    if kind == "ProxyBermasalah":
        return "Proxy Webshare tidak tembus. Cek proxy; worker tidak akan pindah ke IP asli."
    if kind == "InstagramTidakTerbuka":
        return "Halaman Instagram tidak termuat. Cek internet, lalu pilih 6 lagi."
    if kind in {"JendelaDitutup", "WaktuHabis", "Dibatalkan"}:
        return "Belum ada yang berubah. Pilih 6 lagi bila sudah siap."
    return "Kirim sebab dan pesan ini tanpa password atau sessionid."


def login_hint(kind: str) -> str:
    """Terjemahkan nama exception instagrapi jadi langkah berikutnya."""
    sessionid = "sosial login NAMA --browser (Camoucat cadangan)"
    if kind == "ClientNeedsUpgradeError":
        return ("Instagram menolak login password terminal dengan needs_upgrade, "
                "walau profil aplikasi fork sudah paling baru. Jangan ulang "
                f"berturut-turut. Cadangan: {sessionid}")
    if kind in LOGIN_COOLDOWN:
        return ("Instagram membatasi percobaan. Jangan diulang dulu, tunggu jedanya. "
                f"Atau pakai: {sessionid}")
    if kind == "BadPassword":
        return ("Ditolak sebagai password salah. Cek password; bila yakin benar, "
                f"IP atau proxy bisa jadi sebabnya. Alternatif: {sessionid}")
    if kind == "TwoFactorRequired":
        return f"Akun memakai 2FA. Masukkan kodenya saat diminta, atau cadangan: {sessionid}"
    if "Challenge" in kind or "Checkpoint" in kind:
        return "Instagram minta verifikasi. Selesaikan di aplikasi Instagram dulu."
    if "Connection" in kind or "Proxy" in kind:
        return "Tidak bisa terhubung ke Instagram. Cek internet atau proxy."
    if kind == "AkunTidakCocok":
        return "Sessionid berasal dari akun lain. Ambil dari akun yang benar."
    if kind == "AssertionError":
        return "Format sessionid tidak valid. Salin nilai cookie sessionid utuh."
    return f"Jangan ulangi berturut-turut. Alternatif: {sessionid}"


def _login_panel(title: str, error: LoginError, proxy: str, extra: str = "") -> None:
    rows = [_field("Sebab:", error.kind, ERR)]
    if error.detail:
        rows.append(_field("Pesan:", error.detail))
    rows.append(_field("Proxy:", "ON" if proxy else "OFF"))
    if error.wait:
        rows.append(_field("Jeda:", f"sisa {int(error.wait // 60) + 1} menit", WARN))
    rows.append(c(extra or login_hint(error.kind), WARN))
    UI.panel(title, rows, accent=BORDER_NOTICE)


def _session_saved(name: str, result: str) -> int:
    note = ("masih valid, dipakai ulang tanpa login" if result == "reused"
            else "tersimpan rapi")
    print(c(f"Sesi @{name} {note}.", OK))
    return 0


def _ask_yes(question: str) -> bool:
    if not sys.stdin.isatty():
        return False
    return input(c(f"{question} [y/N]: ", PROMPT)).strip().lower() == "y"


def browser_login(executor: "InstagramExecutor", name: str, fresh: bool) -> Optional[int]:
    """Cadangan Camoucat. None berarti user memilih cadangan sessionid."""
    if not fresh and executor.reuse(name):
        return _session_saved(name, "reused")
    profile = camoucat_profile(name)
    try:
        sessionid = camoucat_sessionid(name, executor.proxy, profile, fresh)
    except BrowserLoginError as exc:
        log_event("browser_login_failed", account=name, error=exc.kind)
        _login_panel("CAMOUCAT BELUM BISA", exc, executor.proxy, browser_hint(exc.kind))
        if exc.kind in {"JendelaDitutup", "WaktuHabis", "Dibatalkan"}:
            return 1
        return None if _ask_yes("Pakai sessionid manual sebagai cadangan?") else 1
    try:
        result = executor.login(name, sessionid=sessionid)
    except LoginError as exc:
        log_event("browser_session_rejected", account=name, error=exc.kind)
        other = re.search(r"milik @([a-z0-9._]+)", exc.detail)
        if exc.kind == "AkunTidakCocok" and other:
            claim_profile(profile, other.group(1))
            hint = (f"Profil itu sedang login sebagai @{other.group(1)}. Pilih 6 lagi: "
                    f"@{name} akan dibukakan profil sendiri.")
        else:
            hint = ("Login di browser sudah berhasil dan cookie ada di profil Camoucat, "
                    "jadi jangan ketik password lagi. Instagram belum menerima sesi ini "
                    "untuk worker. Kirim sebab dan pesan ini.")
        _login_panel("SESI BROWSER DITOLAK WORKER", exc, executor.proxy, hint)
        return 1
    claim_profile(profile, name)
    return _session_saved(name, result)


def cmd_login(args: argparse.Namespace) -> int:
    executor = InstagramExecutor(proxy=args.proxy)
    identifier = str(args.username).strip()
    name = normalize_username(identifier)
    # Jalur utama: terminal, username/email lalu password tersembunyi.
    # Camoucat hanya bila --browser, atau ditawarkan sesudah terminal ditolak.
    if getattr(args, "browser", False):
        try:
            code = browser_login(executor, name, getattr(args, "fresh", False))
        except SessionCheckFailed as exc:
            _login_panel("SESI BELUM BISA DICEK", exc, executor.proxy,
                         "Sesi tetap tersimpan, tidak perlu login. Cek lagi nanti.")
            return 1
        if code is not None:
            return code
        args.sessionid = True
    ask_sessionid = bool(args.sessionid)
    force = bool(getattr(args, "force", False))
    while True:
        sessionid = ""
        if ask_sessionid:
            print(c("Cadangan: cookie sessionid dari browser yang sudah login Instagram.", HINT))
            sessionid = getpass.getpass(c("Sessionid Instagram, tidak dicetak: ", PROMPT)).strip()
            if not sessionid:
                print(c("Batal.", HINT))
                return 1
        try:
            result = executor.login(name, sessionid=sessionid, force=force,
                                    identifier=identifier)
            break
        except SessionCheckFailed as exc:
            _login_panel("SESI BELUM BISA DICEK", exc, executor.proxy,
                         "Sesi tetap tersimpan dan password tidak diminta. Cek lagi nanti.")
            return 1
        except LoginBlocked as exc:
            log_event("login_blocked", account=name, error=exc.kind)
            _login_panel("LOGIN DITAHAN", exc, executor.proxy)
            if ask_sessionid or force or not _ask_yes(
                    "Tetap coba login terminal sekali sekarang?"):
                return 1
            force = True
            continue
        except LoginError as exc:  # KeyboardInterrupt sengaja tidak ditangkap
            log_event("login_failed", account=name, error=exc.kind)
            _login_panel("LOGIN BELUM BERHASIL", exc, executor.proxy)
            if ask_sessionid:
                return 1
            if _ask_yes("Login pakai Camoucat sebagai cadangan?"):
                try:
                    code = browser_login(executor, name,
                                         getattr(args, "fresh", False))
                except SessionCheckFailed as sexc:
                    _login_panel("SESI BELUM BISA DICEK", sexc, executor.proxy,
                                 "Sesi tetap tersimpan, tidak perlu login. Cek lagi nanti.")
                    return 1
                if code is not None:
                    return code
                ask_sessionid = True
                continue
            return 1
    return _session_saved(executor.last_username or name, result)


def cmd_logout(args: argparse.Namespace) -> int:
    name = normalize_username(args.username)
    if not args.yes:
        if input(c(f"Hapus sesi @{name}? [y/N]: ", PROMPT)).strip().lower() != "y":
            print(c("Batal.", HINT))
            return 1
    if InstagramExecutor().logout(name):
        log_event("logout", account=name)
        print(c(f"Sesi @{name} dihapus dari perangkat ini.", OK))
        return 0
    print(c(f"Tidak ada sesi untuk @{name}.", WARN))
    return 1


def menu_logout() -> int:
    names = session_names()
    if not names:
        UI.panel("LOGOUT SESI", [c("Belum ada sesi tersimpan.", WARN)])
        return 0
    UI.panel("LOGOUT SESI", [f"{c(f'[{i}]', NUMBER)} @{n}" for i, n in enumerate(names, 1)])
    choice = _menu_ask("Nomor sesi yang dihapus, kosong untuk batal: ")
    if not (choice.isdigit() and 1 <= int(choice) <= len(names)):
        print(c("Batal.", HINT))
        return 0
    return cmd_logout(argparse.Namespace(username=names[int(choice) - 1], yes=False))


def cmd_run(args: argparse.Namespace) -> int:
    banner()
    client = PrClient(load_api_key())
    executor = InstagramExecutor(proxy=args.proxy)
    runner = Runner(
        client,
        executor,
        batch=args.batch,
        max_cycles=args.cycles,
        delay_min=args.delay_min,
        delay_max=args.delay_max,
        dry_run=args.dry_run,
    )
    stats = runner.run()
    UI.panel("RINGKASAN AKHIR", stats.panel_rows(), accent=BORDER_SUMMARY)
    return 0


def cmd_traffic(args: argparse.Namespace) -> int:
    client = PrClient(load_api_key())
    if args.what == "services":
        print_json(client.traffic_services())
    else:
        print_json(client.traffic_orders(args.service_ids, limit=args.limit))
    return 0


def cmd_selftest(args: argparse.Namespace) -> int:
    checks = []
    checks.append(parse_instagram_target("https://www.instagram.com/p/ABC123/") == ("shortcode", "ABC123"))
    checks.append(parse_instagram_target("https://www.instagram.com/reel/XYZ789/") == ("shortcode", "XYZ789"))
    checks.append(parse_instagram_target("https://www.instagram.com/Florezha77/") == ("username", "florezha77"))
    checks.append(normalize_username("@Florezha77") == "florezha77")
    checks.append(mask_key("prsa_abcdef1234") == "prsa_...1234")
    client = PrClient(load_api_key(required=False))
    health = client.health()
    checks.append(bool(health.get("ok")))
    checks.append(_vlen(c("abc", TITLE)) == 3)
    checks.append(_trunc("abcdef", 4) == "abc…")
    checks.append("█" in _ANSI_RE.sub("", UI.bar(1, 2)))
    for w in (40, 48, 60, 80, 120):
        probe = TermUI(width=w)
        rows = probe._expand([("basis", BASE_URL), ("fleet", "@akun_fleet cek passed sesi siap")])
        rows += probe._rows(probe.progress_line("Batch", 12, 20, time.time() - 60))
        checks.append(all(_vlen(r) <= w for r in rows))
    for w in (32, 40, 48, 60, 80, 120):
        menu_lines = render_menu(width=w, key_label="****1234")
        checks.append(all(_vlen(r) <= w for r in menu_lines) and len(menu_lines) <= 30)
    checks.append(sanitize_output("key prsa_abcdef1234 bocor") == "key ****1234 bocor")
    checks.append("****" in sanitize_output('{"api_token": "rahasia"}'))
    banner()
    ig = str(INSTAGRAPI_PATH) if INSTAGRAPI_PATH else "paket pip dari requirements.txt"
    UI.panel("SELFTEST", [
        ("cek lokal", c(f"{sum(checks)}/{len(checks)} lolos", OK if all(checks) else ERR)),
        ("API", f"ok {health.get('ok')}  versi {health.get('version')}  redis {health.get('redis')}"),
        ("instagrapi", ig),
        ("lebar", f"{UI.width} kolom"),
    ], accent=BORDER_SUMMARY if all(checks) else ERR)
    return 0 if all(checks) else 1



# ---------------------------------------------------------------------------
# Menu interaktif `sosial`, desain Claude web 24 Des 2026.
# Panel charcoal lime border membulat, responsive HP sampai desktop,
# menu memanggil fungsi cmd_* yang sudah ada, tanpa logika API baru.
# ---------------------------------------------------------------------------

MENU_OPTIONS = [
    "Jalankan worker",
    "Cek status API dan key",
    "Lihat service aktif",
    "Lihat akun fleet",
    "Tambah akun IG fleet",
    "Login IG fleet",
    "Lihat batas dan limit",
    "Keluar",
    "Logout sesi",
]
# Label pendek hanya dipakai bila kolom sempit, urutan dan fungsinya sama.
MENU_SHORT = [
    "Jalankan worker",
    "Status API/key",
    "Service aktif",
    "Akun fleet",
    "Tambah akun IG",
    "Login IG",
    "Batas & limit",
    "Keluar",
    "Logout sesi",
]
MENU_FOOTER = "Ketik nomor lalu Enter."
_SECRET_FIELD_RE = re.compile(
    r'("(?:api_token|api_key|password|sessionid|token|secret)"\s*:\s*")[^"]*(")',
    re.IGNORECASE,
)
_KEY_RE = re.compile(r"prsa_[A-Za-z0-9_\-]{4,}")


def sanitize_output(text: str) -> str:
    """Saring output aksi, key lengkap dan field rahasia tidak boleh bocor."""
    def _mask(match: "re.Match[str]") -> str:
        return "****" + match.group(0)[-4:]

    text = _KEY_RE.sub(_mask, text)
    text = _SECRET_FIELD_RE.sub(r"\1****\2", text)
    try:
        key = load_api_key(required=False)
    except SystemExit:
        key = ""
    if key and len(key) > 4:
        text = text.replace(key, "****" + key[-4:])
    return text


def _menu_key_label() -> str:
    try:
        key = load_api_key(required=False)
    except SystemExit:
        return "tidak valid"
    return "****" + key[-4:] if len(key) >= 4 else "belum ada"


def render_menu(width: Optional[int] = None, key_label: Optional[str] = None,
                force_color: bool = False) -> List[str]:
    """Dashboard menu: strip judul, info, kotak status, menu, strip versi.

    Semua bagian selebar terminal (maksimal MAX_WIDTH). Menu dua kolom mulai
    30 kolom. Hanya membaca data lokal, tidak memanggil API.
    """
    cols = width or shutil.get_terminal_size((80, 24)).columns
    box_w = max(20, min(cols, MAX_WIDTH))
    inner = box_w - 4
    ascii_mode = os.environ.get("SOSIAL_ASCII") == "1"
    use_color = force_color or (sys.stdout.isatty() and os.environ.get("NO_COLOR") is None)
    if ascii_mode:
        tl, tr, bl, br, hz, vt, ml, mr = "+", "+", "+", "+", "-", "|", "+", "+"
        heavy, mark = "=", "*"
    else:
        tl, tr, bl, br, hz, vt, ml, mr = "╭", "╮", "╰", "╯", "─", "│", "├", "┤"
        heavy, mark = "━", "◆"

    def paint(text: str, code: str) -> str:
        return f"{code}{text}{RESET}" if use_color and code else text

    def fit(text: str, size: int) -> str:
        text = _trunc(text, size)
        return text + " " * (size - _vlen(text))

    def row(text: str) -> str:
        edge = paint(vt, BORDER_MAIN)
        return f"{edge} {fit(text, inner)} {edge}"

    def top() -> str:
        return paint(tl + hz * (box_w - 2) + tr, BORDER_MAIN)

    def bottom() -> str:
        return paint(bl + hz * (box_w - 2) + br, BORDER_MAIN)

    def divider() -> str:
        return paint(ml, BORDER_MAIN) + paint(hz * (box_w - 2), DIVIDER) + paint(mr, BORDER_MAIN)

    def wrap(text: str, size: int) -> List[str]:
        lines_ = _wrap_ansi(text, size)
        return lines_ if use_color else [_ANSI_RE.sub("", line) for line in lines_]

    def info(label: str, value: str, color: str) -> Iterable[str]:
        for index, phys in enumerate(wrap(paint(value, color), inner - 12)):
            head = f"{paint(f'{label:<9}', LABEL)} {paint(':', DIVIDER)} " if not index else " " * 12
            yield row(head + phys)

    key = key_label or _menu_key_label()
    key_color = {"tidak valid": ERR, "belum ada": WARN}.get(key, SECRET)

    # strip judul dan panel info
    lines = [_strip(f"{mark} PR WORKER PREMIUM {mark}", box_w, PROMPT, TITLE + BOLD, heavy, paint)]
    lines.append(top())
    lines.extend(info("Project", "Pr.social Project Premium Script", VALUE))
    lines.extend(info("Developer", "Vector", CREDIT))
    lines.append(divider())
    api = BASE_URL.split("://", 1)[-1]
    if len(api) > inner - 12:
        api = api.split("/", 1)[0]  # layar sempit: host saja
    lines.extend(info("API", api, VALUE))
    lines.extend(info("Key", key, key_color))
    lines.append(bottom())

    # kotak status berjajar, dari file dan env lokal
    sessions = len(list(SESSION_DIR.glob("*.json")))
    key_state = {"tidak valid": ("SALAH", ERR), "belum ada": ("KOSONG", WARN)}.get(key, ("SIAP", OK))
    proxy = ("ON", OK) if (os.environ.get("IG_PROXY") or _saved_proxy()) else ("OFF", VALUE)
    boxes = [("KEY",) + key_state,
             ("SESI", f"{min(sessions, 99)} akun", OK if sessions else WARN),
             ("PROXY",) + proxy]
    if box_w >= 32:
        base, extra = divmod(box_w - 2, 3)
        parts: List[List[str]] = [[], [], []]
        for index, (title, value, color) in enumerate(boxes):
            size = base + (1 if index < extra else 0)
            text = _trunc(value, size - 4)
            left = (size - 4 - len(text)) // 2
            edge = paint(vt, BORDER_STATUS)
            parts[index] = [
                paint(f"{tl}{hz} ", BORDER_STATUS) + paint(title, LABEL)
                + paint(" " + hz * (size - 5 - len(title)) + tr, BORDER_STATUS),
                f"{edge} {fit(' ' * left + paint(text, color + BOLD), size - 4)} {edge}",
                paint(bl + hz * (size - 2) + br, BORDER_STATUS),
            ]
        lines.extend(" ".join(group) for group in zip(*parts))
    else:
        lines.append(top())
        for title, value, color in boxes:
            lines.extend(info(title, value, color))
        lines.append(bottom())

    # menu
    def cell(number: int, label: str, size: int) -> List[str]:
        tag = paint(f"[{number}]", NUMBER + BOLD)
        return [(f"{tag} " if not index else "    ") + phys
                for index, phys in enumerate(wrap(paint(label, MENU_TEXT), size - 4))]

    two = inner >= 26
    col_w = (inner - 2) // 2 if two else inner
    full = all(len(label) + 4 <= col_w for label in MENU_OPTIONS)
    labels = MENU_OPTIONS if full else MENU_SHORT
    cells = [cell(number, label, col_w) for number, label in enumerate(labels, 1)]
    lines.append(top())
    if two:
        half = (len(cells) + 1) // 2
        for left, right in itertools.zip_longest(cells[:half], cells[half:], fillvalue=[]):
            for index in range(max(len(left), len(right))):
                a = left[index] if index < len(left) else ""
                b = right[index] if index < len(right) else ""
                lines.append(row(fit(a, col_w) + "  " + b))
    else:
        lines.extend(row(line) for item in cells for line in item)

    lines.append(divider())
    footer = MENU_FOOTER
    if not sessions:
        footer = "Pertama kali? Pilih 5, lalu 6, lalu 1."
    lines.extend(row(line) for line in wrap(paint(footer, HINT), inner))
    lines.append(bottom())
    lines.append(_strip(f"Version {VERSION}", box_w, DIVIDER, CREDIT, heavy, paint))
    return lines


def _pretty(value: Any, depth: int = 0) -> Iterable[str]:
    """JSON API jadi daftar yang terbaca di layar sempit."""
    pad = "  " * depth
    if isinstance(value, dict):
        for key, item in value.items():
            label = str(key).replace("_", " ")
            if isinstance(item, (dict, list)) and item:
                yield f"{pad}{label}"
                yield from _pretty(item, depth + 1)
            else:
                yield f"{pad}{label}: {'-' if item in (None, '', [], {}) else item}"
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, (dict, list)):
                for index, line in enumerate(_pretty(item)):
                    yield pad + ("• " if index == 0 else "  ") + line
            else:
                yield f"{pad}• {item}"
    else:
        yield f"{pad}{value}"


def _paint_pair(line: str) -> str:
    """Warnai "label: nilai" hasil _pretty; status diwarnai menurut isinya."""
    match = re.match(r"^(\s*(?:• )?)([^:{}\[\]]{1,32}):(?: (.*))?$", line)
    if not match:
        return line
    lead, label, value = match.groups()
    head = f"{lead}{c(label + ':', LABEL)}"
    if value is None:
        return head
    stateful = any(word in label.lower() for word in ("status", "ok", "state", "error"))
    return f"{head} {_state(value) if stateful else c(value, VALUE)}"


def _menu_panel(title: str, text: str, accent: str = BORDER_STATUS,
                tone: str = "") -> None:
    text = sanitize_output(text).strip()
    try:
        rows = list(_pretty(json.loads(text)))
    except ValueError:
        rows = [line for line in text.splitlines() if line.strip()]
    if len(rows) > 60:
        rows = rows[:60] + [f"... {len(rows) - 60} baris lagi, pakai perintah CLI"]
    rows = rows or ["tidak ada data"]
    rows = [c(row, tone) if tone else _paint_pair(row) for row in rows]
    UI.panel(title, rows, accent=accent)


def _menu_run_action(title: str, func: Callable[[], int], capture: bool = False) -> None:
    """Jalankan satu aksi menu lalu Enter kembali. capture hanya untuk JSON."""
    try:
        if capture:
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                func()
            _menu_panel(title, buf.getvalue())
        else:
            func()
    except PrApiError as exc:
        safe = {k: v for k, v in exc.payload.items() if k != "api_token"}
        _menu_panel(title, "\n".join([f"Error API {exc.code}", *_pretty(safe)]), BORDER_NOTICE, ERR)
    except SystemExit as exc:
        _menu_panel(title, str(exc) or "Berhenti.", BORDER_NOTICE, WARN)
    except KeyboardInterrupt:
        _menu_panel(title, "Dihentikan.", BORDER_NOTICE, WARN)
    except Exception as exc:  # pesan rapi, menu tetap hidup
        _menu_panel(title, f"Gagal: {exc}", BORDER_NOTICE, ERR)
    try:
        input(c("Enter kembali ke menu...", PROMPT))
    except (EOFError, KeyboardInterrupt):
        raise EOFError


def _menu_ask(prompt: str) -> str:
    return input(c(prompt, PROMPT)).strip()


def cmd_menu(args: argparse.Namespace) -> int:
    global IN_MENU
    IN_MENU = True
    message = ""
    while True:
        for line in render_menu():
            print(line)
        if message:
            print(c(message, WARN))
            message = ""
        try:
            choice = input(c("› Options [1-9]: ", PROMPT)).strip().lower()
        except (EOFError, KeyboardInterrupt):
            print("\n" + c("Keluar.", HINT))
            return 0
        try:
            if choice in {"8", "q"}:
                print(c("Keluar.", HINT))
                return 0
            elif choice == "1":
                raw = _menu_ask("Batch order [20]: ")
                batch = int(raw) if raw else 20
                if batch < 1:
                    raise ValueError("batch minimal 1")
                _menu_run_action(
                    "WORKER",
                    lambda: cmd_run(argparse.Namespace(
                        batch=batch, cycles=0, delay_min=15.0, delay_max=35.0,
                        dry_run=False, proxy="")),
                )
            elif choice == "2":
                _menu_run_action("STATUS", lambda: cmd_health(argparse.Namespace()))
            elif choice == "3":
                _menu_run_action("SERVICE", lambda: cmd_services(argparse.Namespace(json=False)))
            elif choice == "4":
                _menu_run_action("AKUN FLEET", lambda: cmd_accounts(
                    argparse.Namespace(platform="", status="active")), capture=True)
            elif choice == "5":
                username = _menu_ask("Username IG fleet: ")
                if not username:
                    message = "Username kosong, dibatalkan."
                    continue
                _menu_run_action("TAMBAH AKUN", lambda: cmd_add(
                    argparse.Namespace(platform="instagram", usernames=username)), capture=True)
            elif choice == "6":
                username = _menu_ask("Username/email IG fleet: ")
                if not username:
                    message = "Username kosong, dibatalkan."
                    continue
                # Login terminal langsung: password diminta getpass di dalam
                # cmd_login, tidak ditampilkan, tidak disimpan, tidak dilog.
                # Aksi ini tidak dicapture supaya prompt tetap jalan di terminal.
                _menu_run_action("LOGIN IG", lambda: cmd_login(
                    argparse.Namespace(username=username, sessionid=False,
                                       browser=False, password=True,
                                       fresh=False, force=False, proxy="")))
            elif choice == "9":
                _menu_run_action("LOGOUT SESI", menu_logout)
            elif choice == "7":
                _menu_run_action("BATAS DAN LIMIT", lambda: cmd_limits(
                    argparse.Namespace(usernames="")), capture=True)
            else:
                message = "Pilihan tidak dikenal, ketik nomor 1 sampai 9."
        except EOFError:
            print("\n" + c("Keluar.", HINT))
            return 0
        except KeyboardInterrupt:
            print("\n" + c("Keluar.", HINT))
            return 0
        except ValueError:
            message = "Angka tidak valid, coba lagi."


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pr-worker",
        description="PR Worker Premium, script terminal murni PR.SOCIAL Worker API",
    )
    sub = parser.add_subparsers(dest="command")

    p = sub.add_parser("menu", help="Buka menu interaktif sosial")
    p.set_defaults(func=cmd_menu)

    p = sub.add_parser("health", help="Cek API, key lokal, dan service terbuka")
    p.set_defaults(func=cmd_health)

    p = sub.add_parser("services", help="Daftar service dan bayaran")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=cmd_services)

    p = sub.add_parser("accounts", help="Daftar akun kekait ke key")
    p.add_argument("--platform", default="")
    p.add_argument("--status", default="active", choices=["active", "unlinked", "banned"])
    p.set_defaults(func=cmd_accounts)

    p = sub.add_parser("add", help="Kaitkan akun ke key")
    p.add_argument("platform")
    p.add_argument("usernames", help="Pisah koma, contoh florezha77,akun_lain")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("unlink", help="Lepas akun dari key")
    p.add_argument("platform")
    p.add_argument("usernames", help="Pisah koma")
    p.set_defaults(func=cmd_unlink)

    p = sub.add_parser("confirm", help="Cek konfirmasi akun Instagram")
    p.add_argument("--usernames", default="")
    p.add_argument("--post", action="store_true", help="Minta postingan ujian bila belum terkonfirmasi")
    p.set_defaults(func=cmd_confirm)

    p = sub.add_parser("limits", help="Cek pace dan batas akun Instagram")
    p.add_argument("--usernames", default="")
    p.set_defaults(func=cmd_limits)

    p = sub.add_parser("login", help="Login Instagram sekali, sesi disimpan lokal")
    p.add_argument("username")
    p.add_argument("--sessionid", action="store_true", help="Login pakai sessionid yang ditempel di terminal")
    p.add_argument("--proxy", default="")
    p.add_argument("--force", action="store_true",
                   help="Coba password walau masih dalam jeda sesudah gagal")
    p.add_argument("--password", action="store_true",
                   help="Login terminal username/email dan password (bawaan)")
    p.add_argument("--browser", action="store_true",
                   help="Cadangan: login lewat jendela Camoucat")
    p.add_argument("--fresh", action="store_true",
                   help="Hapus cookie Instagram di profil Camoucat lalu login ulang")
    p.set_defaults(func=cmd_login)

    p = sub.add_parser("logout", help="Hapus sesi satu akun dari perangkat ini")
    p.add_argument("username")
    p.add_argument("--yes", action="store_true", help="Tanpa konfirmasi")
    p.set_defaults(func=cmd_logout)

    p = sub.add_parser("run", help="Jalankan worker nonstop")
    p.add_argument("--batch", type=int, default=20)
    p.add_argument("--cycles", type=int, default=0, help="0 berarti nonstop")
    p.add_argument("--delay-min", type=float, default=15.0)
    p.add_argument("--delay-max", type=float, default=35.0)
    p.add_argument("--dry-run", action="store_true", help="Ambil order lalu lepas, tanpa aksi Instagram")
    p.add_argument("--proxy", default="")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("traffic", help="Lihat service atau order traffic website")
    p.add_argument("what", choices=["services", "orders"])
    p.add_argument("--service-ids", default="")
    p.add_argument("--limit", type=int, default=100)
    p.set_defaults(func=cmd_traffic)

    p = sub.add_parser("selftest", help="Tes lokal dan health API")
    p.set_defaults(func=cmd_selftest)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv == ["--self-check"]:
        print("sosial-ok")
        return 0
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        args.func = cmd_menu
    migrate_sessions()
    try:
        return int(args.func(args))
    except PrApiError as exc:
        print(c(f"Error API {exc.code}", ERR), file=sys.stderr)
        safe = {k: v for k, v in exc.payload.items() if k != "api_token"}
        print_json(safe)
        return 2
    except KeyboardInterrupt:
        print("\n" + c("Berhenti.", WARN))
        return 130
    except EOFError:
        print("\n" + c("Batal.", HINT))
        return 1
    except (RuntimeError, ValueError, OSError) as exc:
        print(c(f"Gagal: {exc}", ERR), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
