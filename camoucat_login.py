#!/usr/bin/env python3
"""
Login Instagram manual di Camoucat, lalu serahkan cookie sessionid ke PR Worker.

Dijalankan oleh pr_worker.py dengan Python yang punya paket camoucat.
stderr = pesan untuk orang. stdout = satu baris JSON untuk pr_worker.py.
Script ini tidak membaca isian form, jadi password tidak pernah lewat di sini.
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

HOME_URL = "https://www.instagram.com/"
HELD = []  # kunci profil dipegang sampai proses selesai
SETTLE = 5.0  # cookie harus bertahan, supaya sisa sesi mati sempat dihapus IG


def say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def finish(ok: bool, **data) -> None:
    print(json.dumps({"ok": ok, **data}), flush=True)
    raise SystemExit(0 if ok else 1)


def clean(exc: BaseException) -> str:
    text = " ".join(str(exc).split())
    return re.sub(r"://[^/@\s]+@", "://***@", text)[:300]


def preflight():
    if sys.version_info < (3, 11):
        finish(False, kind="PythonTerlaluLama", detail="Camoucat butuh Python 3.11+")
    try:
        from camoucat.sync_api import Camoucat
        from camoucore.camoucat.fingerprints import generate_fingerprint
        from camoucore.camoucat.pkgman import camoucat_path
    except Exception as exc:
        finish(False, kind="CamoucatTidakBisaDimuat", detail=clean(exc))
    try:
        camoucat_path(download_if_missing=False)
    except Exception as exc:
        finish(False, kind="BrowserBelumDiunduh", detail=clean(exc))
    if sys.platform.startswith("linux") and not (
            os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        finish(False, kind="TidakAdaLayar",
               detail="DISPLAY dan WAYLAND_DISPLAY kosong, jendela browser tidak bisa tampil")
    return Camoucat, generate_fingerprint


def fingerprint_for(profile: Path, host_os: str, generate) -> dict:
    """Satu profil, satu identitas perangkat, di setiap peluncuran."""
    path = profile / "pr-fingerprint.json"
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        data = generate(os=host_os)
        path.write_text(json.dumps(data))
        os.chmod(path, 0o600)
        return data


def claim(profile: Path):
    """Profil yang sedang dipakai membuat Firefox menggantung, jadi cek dulu."""
    try:  # kunci milik Firefox (Linux/macOS): "alamat:+pid"
        pid = int(os.readlink(profile / "lock").rsplit("+", 1)[1])
        os.kill(pid, 0)
        finish(False, kind="ProfilSedangDipakai", detail=f"Dipakai browser dengan PID {pid}")
    except (OSError, ValueError, IndexError):
        pass  # tidak ada kunci, atau pemiliknya sudah mati
    try:
        import fcntl
    except ImportError:
        return None
    handle = open(profile / "pr-login.lock", "w")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        finish(False, kind="ProfilSedangDipakai", detail="Login lain masih berjalan")
    return handle


def proxy_config(url: str) -> dict:
    part = urlsplit(url if "://" in url else "http://" + url)
    config = {"server": f"{part.scheme}://{part.hostname}:{part.port}"}
    if part.username:
        config["username"] = unquote(part.username)
        config["password"] = unquote(part.password or "")
    return config


def wait_for_session(context, timeout: int) -> str:
    deadline = time.monotonic() + timeout
    seen, since = "", 0.0
    while time.monotonic() < deadline:
        if not context.pages:
            finish(False, kind="JendelaDitutup", detail="Browser ditutup sebelum login selesai")
        jar = {item["name"]: item["value"] for item in context.cookies(HOME_URL)}
        value = jar.get("sessionid", "")
        if value != seen:
            seen, since = value, time.monotonic()
        elif value and time.monotonic() - since >= SETTLE:
            return value
        context.pages[-1].wait_for_timeout(1000)
    finish(False, kind="WaktuHabis", detail=f"Belum login sesudah {timeout // 60} menit")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", required=True)
    parser.add_argument("--user", required=True)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--fresh", action="store_true")
    args = parser.parse_args()

    Camoucat, generate = preflight()
    profile = Path(args.profile)
    profile.mkdir(parents=True, exist_ok=True)
    os.chmod(profile, 0o700)
    HELD.append(claim(profile))
    host_os = {"darwin": "macos", "win32": "windows"}.get(sys.platform, "linux")
    options = dict(
        headless=False, persistent_context=True, user_data_dir=str(profile),
        os=host_os, fingerprint=fingerprint_for(profile, host_os, generate),
        i_know_what_im_doing=True,
        firefox_user_prefs={"signon.rememberSignons": False, "signon.autofillForms": False},
    )
    proxy = os.environ.get("PR_PROXY", "")  # lewat env supaya tidak terlihat di ps
    if proxy:
        options.update(proxy=proxy_config(proxy), geoip=True)

    try:
        with Camoucat(**options) as context:
            if args.fresh:
                context.clear_cookies(domain=re.compile(r"instagram\.com$"))
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(HOME_URL, wait_until="domcontentloaded", timeout=60000)
            say(f"Camoucat terbuka. Login sebagai @{args.user} di jendela itu, cukup sekali.")
            say("Selesaikan 2FA atau verifikasi di sana. Jendela tertutup sendiri.")
            finish(True, sessionid=wait_for_session(context, args.timeout))
    except SystemExit:
        raise
    except KeyboardInterrupt:
        finish(False, kind="Dibatalkan", detail="Ctrl+C")
    except Exception as exc:
        text = clean(exc)
        low = text.lower()
        if "closed" in low and "target" in low:
            kind = "JendelaDitutup"
        elif "already running" in low or "in use" in low or "profile" in low and "lock" in low:
            kind = "ProfilSedangDipakai"
        elif proxy and ("proxy" in low or "ns_error" in low or "ip address" in low):
            kind = "ProxyBermasalah"
        elif "ns_error" in low or "timeout" in low:
            kind = "InstagramTidakTerbuka"
        else:
            kind = type(exc).__name__
        finish(False, kind=kind, detail=text)


if __name__ == "__main__":
    main()
