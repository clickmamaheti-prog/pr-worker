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
import getpass
import json
import os
import random
import re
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

VERSION = "1.0.0"
BASE_URL = os.environ.get("PR_API_BASE", "https://api.pr.social/api/v1").rstrip("/")
HOME = Path.home()
ROOT = Path(__file__).resolve().parent
KEY_FILE = Path(os.environ.get("PR_API_KEY_FILE", HOME / ".config" / "pr-social" / "api_key"))
SESSION_DIR = Path(os.environ.get("PR_SESSION_DIR", ROOT / "sessions"))
LOG_FILE = Path(os.environ.get("PR_LOG_FILE", ROOT / "logs" / "pr-worker.jsonl"))
INSTAGRAPI_PATH = Path(os.environ.get("INSTAGRAPI_PATH", HOME / "workspace" / "instagrapi-study"))

GREEN = "\033[92m"
LIME = "\033[38;5;154m"
YELLOW = "\033[93m"
RED = "\033[91m"
CYAN = "\033[96m"
DIM = "\033[2m"
BOLD = "\033[1m"
RESET = "\033[0m"
USE_COLOR = sys.stdout.isatty() and os.environ.get("NO_COLOR") is None


def c(text: str, color: str) -> str:
    return f"{color}{text}{RESET}" if USE_COLOR else text


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def banner() -> None:
    print(c("╔══════════════════════════════════════════════════════════╗", LIME))
    print(c("║  PR WORKER PREMIUM                                       ║", LIME))
    print(c("║  Script terminal murni PR.SOCIAL Worker API              ║", LIME))
    print(c("║  Tanpa browser. Ambil order. Eksekusi. Report. Dibayar.  ║", LIME))
    print(c("╚══════════════════════════════════════════════════════════╝", LIME))
    print(f"{DIM}Versi {VERSION}  Basis {BASE_URL}{RESET}")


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

    def line(self) -> str:
        mins = max(0.0, (time.time() - self.started) / 60)
        return (
            f"Siklus {self.cycles}  Order {self.taken}  Eksekusi {self.executed}  "
            f"Report {self.reported}  On check {self.on_check}  "
            f"Gagal {self.failed}  Masuk {money(self.earned)}  {mins:.1f} menit"
        )


class InstagramExecutor:
    """
    Eksekutor aksi Instagram lewat fork instagrapi Reza.
    Sesi disimpan per akun di folder sessions dengan izin ketat.
    Password tidak disimpan. Login hanya lewat perintah login interaktif
    atau sessionid yang Reza tempel sendiri di terminal.
    """

    def __init__(self, proxy: str = ""):
        self.proxy = proxy or os.environ.get("IG_PROXY", "")
        self.clients: Dict[str, Any] = {}
        self._client_cls = None

    def _load_library(self):
        if self._client_cls is not None:
            return self._client_cls
        if INSTAGRAPI_PATH.exists() and str(INSTAGRAPI_PATH) not in sys.path:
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

    def session_path(self, username: str) -> Path:
        safe = re.sub(r"[^a-z0-9._-]", "_", normalize_username(username))
        return SESSION_DIR / f"{safe}.json"

    def has_session(self, username: str) -> bool:
        return self.session_path(username).exists()

    def client(self, username: str):
        username = normalize_username(username)
        if username in self.clients:
            return self.clients[username]
        path = self.session_path(username)
        if not path.exists():
            raise RuntimeError(f"Sesi Instagram @{username} belum ada, jalankan perintah login dulu")
        Client = self._load_library()
        cl = Client()
        if self.proxy:
            cl.set_proxy(self.proxy)
        cl.load_settings(path)
        # Sentuh endpoint ringan supaya sesi basi ketahuan sebelum ambil order.
        cl.account_info()
        self.clients[username] = cl
        return cl

    def login(self, username: str, sessionid: str = "") -> None:
        username = normalize_username(username)
        SESSION_DIR.mkdir(parents=True, exist_ok=True)
        os.chmod(SESSION_DIR, 0o700)
        Client = self._load_library()
        cl = Client()
        if self.proxy:
            cl.set_proxy(self.proxy)
        if sessionid:
            ok = cl.login_by_sessionid(sessionid.strip())
            if not ok:
                raise RuntimeError("Login sessionid ditolak Instagram")
        else:
            password = getpass.getpass(f"Password Instagram @{username}, tidak disimpan: ")
            cl.login(username, password)
        path = self.session_path(username)
        cl.dump_settings(path)
        os.chmod(path, 0o600)
        self.clients[username] = cl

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
        print(c("\nBerhenti rapi sesudah batch ini selesai.", YELLOW))

    def sleep(self, seconds: float, label: str = "") -> None:
        seconds = max(0.0, float(seconds))
        if seconds <= 0 or self.stop:
            return
        if label:
            print(f"{DIM}{label} {seconds:.0f} detik{RESET}")
        end = time.time() + seconds
        while time.time() < end and not self.stop:
            time.sleep(min(1.0, end - time.time()))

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
        signal.signal(signal.SIGINT, self.request_stop)
        signal.signal(signal.SIGTERM, self.request_stop)
        health = self.client.health()
        print(f"API {c('hidup', GREEN)} versi {health.get('version')} redis {health.get('redis')}")
        print(f"Key {mask_key(self.client.api_key)}  Batch {self.batch}  Dry run {self.dry_run}")
        accounts = self.client.accounts(platform="instagram").get("accounts") or []
        ready = []
        for acc in accounts:
            username = str(acc.get("username", ""))
            state = "sesi siap" if self.executor.has_session(username) else "sesi belum ada"
            print(f"Akun @{username}  cek {acc.get('check_status')}  {state}")
            if self.executor.has_session(username):
                ready.append(username)
        if not accounts:
            print(c("Belum ada akun Instagram kekait ke key. Pakai perintah add dulu.", YELLOW))
            return self.stats
        if not ready and not self.dry_run:
            print(c("Akun kekait ada, tapi sesi instagrapi belum ada. Jalankan login dulu.", YELLOW))
            return self.stats

        while not self.stop:
            self.stats.cycles += 1
            services = self.pick_services()
            if not services:
                print("Tidak ada service Instagram like atau follow yang terbuka.")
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
            print(c(self.stats.line(), CYAN))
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
        print(f"\n{BOLD}{name}{RESET}  bayaran acuan {reward}  terbuka {svc.get('available')}")
        try:
            payload = self.client.get_orders(service_id, self.batch)
        except PrApiError as exc:
            wait = exc.retry_after or (60 if exc.code in {"empty", "flood"} else 30)
            print(c(f"API {exc.code}, jeda {wait} detik", YELLOW))
            self.cooldown_until[service_id] = time.time() + wait
            log_event("api_error", service_id=service_id, code=exc.code, retry_after=wait)
            return False
        orders = payload.get("orders") or []
        if not orders:
            self.cooldown_until[service_id] = time.time() + 60
            print("Order kosong dari API.")
            return False
        self.stats.taken += len(orders)
        reports: List[Dict[str, Any]] = []
        for order in orders:
            if self.stop:
                break
            order_id = int(order["order_id"])
            account = str(order["account"])
            url = str(order["url"])
            order_reward = money(order.get("reward"))
            print(f"Order {order_id}  @{account}  {action}  {order_reward}  {url}")
            if self.dry_run:
                print(c("  dry run, aksi tidak dijalankan dan order dilepas", DIM))
                self.safe_ignore(order_id, account)
                continue
            try:
                done = self.executor.execute(account, action, url)
                self.stats.executed += 1
                reports.append({"order_id": order_id, "account": account})
                print(c(f"  beres {done}", GREEN))
                log_event("executed", order_id=order_id, account=account, action=action, url=url)
            except Exception as exc:
                self.stats.failed += 1
                print(c(f"  gagal {exc}", RED))
                log_event("execute_failed", order_id=order_id, account=account, error=str(exc))
                self.safe_ignore(order_id, account)
            self.sleep(random.uniform(self.delay_min, self.delay_max), "Jeda manusia")
        if reports:
            self.send_reports(reports)
        return True

    def safe_ignore(self, order_id: int, account: str) -> None:
        try:
            self.client.ignore(order_id, account)
            self.stats.ignored += 1
        except PrApiError as exc:
            print(c(f"  lepas order gagal {exc.code}", YELLOW))

    def send_reports(self, reports: List[Dict[str, Any]]) -> None:
        try:
            payload = self.client.report(reports)
        except PrApiError as exc:
            print(c(f"Report gagal {exc.code}", RED))
            log_event("report_failed", code=exc.code, count=len(reports))
            return
        settled = int(payload.get("settled") or 0)
        self.stats.reported += settled
        for item in payload.get("results") or []:
            if item.get("ok"):
                self.stats.earned += float(item.get("reward") or 0)
                if item.get("status") == "on_check":
                    self.stats.on_check += 1
                    print(f"Report order {item.get('order_id')} on check, dibayar sesudah aksi terlihat")
                else:
                    print(c(f"Report order {item.get('order_id')} dibayar {money(item.get('reward'))}", GREEN))
            else:
                print(c(f"Report order {item.get('order_id')} error {item.get('error')}", YELLOW))
        log_event("reported", settled=settled, count=len(reports))



def cmd_health(args: argparse.Namespace) -> int:
    banner()
    client = PrClient(load_api_key(required=False))
    print_json(client.health())
    key = load_api_key(required=False)
    print(f"Key lokal {mask_key(key)}")
    if key:
        services = client.services()
        print(f"Service aktif {len(services)}")
        for svc in sorted(services, key=lambda s: float(s.get("reward") or 0), reverse=True):
            print(
                f"  {svc.get('service_id')}  {svc.get('platform')}  {svc.get('action')}  "
                f"{money(svc.get('reward'))}  terbuka {svc.get('available')}  {svc.get('name')}"
            )
    return 0


def cmd_services(args: argparse.Namespace) -> int:
    client = PrClient(load_api_key())
    services = client.services()
    if args.json:
        print_json({"services": services})
        return 0
    for svc in sorted(services, key=lambda s: float(s.get("reward") or 0), reverse=True):
        print(
            f"{svc.get('service_id')}\t{svc.get('platform')}\t{svc.get('action')}\t"
            f"{money(svc.get('reward'))}\tterbuka {svc.get('available')}\t{svc.get('name')}"
        )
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


def cmd_login(args: argparse.Namespace) -> int:
    executor = InstagramExecutor(proxy=args.proxy)
    sessionid = ""
    if args.sessionid:
        sessionid = getpass.getpass("Sessionid Instagram, tidak dicetak: ")
    executor.login(args.username, sessionid=sessionid)
    print(c(f"Sesi @{normalize_username(args.username)} tersimpan rapi.", GREEN))
    return 0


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
    print(c("\nRingkasan akhir", BOLD))
    print(stats.line())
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
    print(f"Selftest lokal {sum(checks)}/{len(checks)} lolos")
    print(f"Health API ok {health.get('ok')} versi {health.get('version')} redis {health.get('redis')}")
    print(f"Instagrapi path {INSTAGRAPI_PATH} ada {INSTAGRAPI_PATH.exists()}")
    return 0 if all(checks) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pr-worker",
        description="PR Worker Premium, script terminal murni PR.SOCIAL Worker API",
    )
    sub = parser.add_subparsers(dest="command", required=True)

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
    p.set_defaults(func=cmd_login)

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
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except PrApiError as exc:
        print(c(f"Error API {exc.code}", RED), file=sys.stderr)
        safe = {k: v for k, v in exc.payload.items() if k != "api_token"}
        print_json(safe)
        return 2
    except KeyboardInterrupt:
        print("\nBerhenti.")
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
