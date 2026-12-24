#!/usr/bin/env bash
# PR Worker Premium, installer satu perintah untuk Termux dan Linux.
# Idempotent: aman dijalankan ulang, tidak menimpa sesi atau API key.
# Mode cek tanpa mengubah sistem: bash install.sh --check
set -euo pipefail

REPO_URL="${PR_WORKER_REPO:-https://github.com/clickmamaheti-prog/pr-worker.git}"
INSTALL_DIR="${PR_WORKER_DIR:-$HOME/pr-worker}"
CHECK_ONLY=0
[ "${1:-}" = "--check" ] && CHECK_ONLY=1

say() { printf '%s\n' "$*"; }
die() { printf 'Gagal: %s\n' "$*" >&2; exit 1; }

# --- deteksi platform -------------------------------------------------------
IS_TERMUX=0
if [ -n "${TERMUX_VERSION:-}" ] || [ -d /data/data/com.termux/files/usr ]; then
  IS_TERMUX=1
fi

if [ "$IS_TERMUX" = 1 ]; then
  PLATFORM="Termux"
  PKG_INSTALL="pkg install -y python git clang rust libffi openssl libjpeg-turbo zlib pkg-config"
else
  PLATFORM="Linux"
  if command -v apt-get >/dev/null 2>&1; then
    SUDO=""
    [ "$(id -u)" != 0 ] && command -v sudo >/dev/null 2>&1 && SUDO="sudo"
    PKG_INSTALL="$SUDO apt-get update && $SUDO apt-get install -y python3 python3-venv python3-pip git build-essential libffi-dev libssl-dev libjpeg-dev zlib1g-dev pkg-config"
  elif command -v dnf >/dev/null 2>&1; then
    SUDO=""
    [ "$(id -u)" != 0 ] && command -v sudo >/dev/null 2>&1 && SUDO="sudo"
    PKG_INSTALL="$SUDO dnf install -y python3 git gcc rust cargo libffi-devel openssl-devel libjpeg-turbo-devel zlib-devel pkgconf-pkg-config"
  elif command -v pacman >/dev/null 2>&1; then
    SUDO=""
    [ "$(id -u)" != 0 ] && command -v sudo >/dev/null 2>&1 && SUDO="sudo"
    PKG_INSTALL="$SUDO pacman -Sy --noconfirm python git base-devel rust libffi openssl libjpeg-turbo zlib pkgconf"
  else
    PKG_INSTALL=""
  fi
fi

# Bila dijalankan dari dalam repo, pakai folder ini.
if [ -f "./pr_worker.py" ] && [ -f "./requirements.txt" ]; then
  INSTALL_DIR="$(pwd)"
fi

say "PR Worker Premium installer"
say "Platform : $PLATFORM"
say "Folder   : $INSTALL_DIR"
say "Repo     : $REPO_URL"

if [ "$CHECK_ONLY" = 1 ]; then
  say "Mode cek, tidak ada yang diubah."
  say "Paket sistem: ${PKG_INSTALL:-tidak ada manajer paket dikenal, pasang python3 dan git manual}"
  command -v python3 >/dev/null 2>&1 && say "python3  : $(python3 --version 2>&1)" || say "python3  : belum ada"
  command -v git >/dev/null 2>&1 && say "git      : ada" || say "git      : belum ada"
  [ -d "$INSTALL_DIR/.git" ] && say "repo     : sudah ada, akan diupdate" || say "repo     : akan di-clone"
  [ -f "$HOME/.config/pr-social/api_key" ] && say "API key  : sudah tersimpan" || say "API key  : akan diminta sekali"
  if [ "$IS_TERMUX" = 1 ]; then
    say "Launcher : ${PREFIX:-/data/data/com.termux/files/usr}/bin/sosial"
  else
    say "Launcher : $HOME/.local/bin/sosial"
  fi
  exit 0
fi

# --- paket sistem -----------------------------------------------------------
if ! command -v python3 >/dev/null 2>&1 || ! command -v git >/dev/null 2>&1; then
  [ -n "$PKG_INSTALL" ] || die "python3 atau git belum ada dan manajer paket tidak dikenal. Pasang manual lalu ulangi."
  say "Memasang paket sistem, ini bisa lama di HP..."
  eval "$PKG_INSTALL" || die "pasang paket sistem gagal, cek koneksi lalu ulangi installer"
else
  # Dependency build native instagrapi, best effort, tidak fatal bila gagal
  # karena wheel siap pakai mungkin tersedia untuk platform ini.
  if [ -n "$PKG_INSTALL" ]; then
    say "Memastikan dependency build tersedia..."
    eval "$PKG_INSTALL" >/dev/null 2>&1 || say "Peringatan: paket build tidak lengkap, lanjut, pip akan mencoba wheel siap pakai."
  fi
fi
command -v python3 >/dev/null 2>&1 || die "python3 tidak ditemukan sesudah pasang paket"
command -v git >/dev/null 2>&1 || die "git tidak ditemukan sesudah pasang paket"

# --- clone atau update ------------------------------------------------------
if [ -d "$INSTALL_DIR/.git" ]; then
  say "Repo sudah ada, update..."
  git -C "$INSTALL_DIR" pull --ff-only || say "Peringatan: update gagal, pakai versi lokal yang ada."
elif [ -f "$INSTALL_DIR/pr_worker.py" ]; then
  say "Folder sudah berisi script, pakai apa adanya."
else
  say "Clone repo..."
  git clone "$REPO_URL" "$INSTALL_DIR" || die "clone gagal, cek koneksi lalu ulangi"
fi
cd "$INSTALL_DIR"

# --- venv dan requirements --------------------------------------------------
if [ ! -x ".venv/bin/python" ]; then
  say "Membuat venv..."
  python3 -m venv .venv || die "buat venv gagal. Di Linux pasang python3-venv, di Termux ulangi pkg install python."
fi
say "Memasang dependency Python, ini bisa lama di HP..."
.venv/bin/python -m pip install --upgrade pip >/dev/null 2>&1 || true
.venv/bin/python -m pip install -r requirements.txt || die "pip install gagal. Cek pesan di atas, biasanya dependency build kurang, lalu ulangi installer."

# --- folder config dan sesi, izin ketat, sesi tidak ditimpa -----------------
mkdir -p "$HOME/.config/pr-social" sessions logs
chmod 700 "$HOME/.config/pr-social" sessions 2>/dev/null || true
chmod +x run.sh install.sh 2>/dev/null || true

# --- API key sekali, tersembunyi, izin 600 ----------------------------------
KEY_FILE="$HOME/.config/pr-social/api_key"
if [ ! -s "$KEY_FILE" ]; then
  if [ -r /dev/tty ]; then
    printf 'Tempel API key pr.social (tidak tampil di layar), kosongkan untuk lewati: ' > /dev/tty
    IFS= read -r -s API_KEY < /dev/tty || API_KEY=""
    printf '\n' > /dev/tty
    if [ -n "${API_KEY:-}" ]; then
      umask 077
      printf '%s' "$API_KEY" > "$KEY_FILE"
      chmod 600 "$KEY_FILE" 2>/dev/null || true
      unset API_KEY
      say "API key tersimpan izin 600."
    else
      say "API key dilewati, isi nanti ke $KEY_FILE"
    fi
  else
    say "Tidak ada terminal interaktif, isi API key nanti ke $KEY_FILE"
  fi
else
  say "API key sudah ada, tidak ditimpa."
fi

say ""
say "Beres. Cek kesehatan:"
.venv/bin/python pr_worker.py selftest || say "Selftest belum lolos, lihat pesan di atas."

# --- launcher sosial, ketik sosial dari terminal mana pun -------------------
if [ "$IS_TERMUX" = 1 ]; then
  BIN_DIR="${PREFIX:-/data/data/com.termux/files/usr}/bin"
else
  BIN_DIR="$HOME/.local/bin"
fi
mkdir -p "$BIN_DIR"
LAUNCHER="$BIN_DIR/sosial"
LAUNCHER_MARKER="pr-worker-premium sosial launcher"
PATH_READY=1
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) PATH_READY=0 ;;
esac
if [ -e "$LAUNCHER" ] && ! grep -q "$LAUNCHER_MARKER" "$LAUNCHER" 2>/dev/null; then
  say "Peringatan: $LAUNCHER sudah ada dan bukan milik PR Worker, tidak ditimpa."
  say "Hapus atau pindah file itu lalu ulangi installer bila mau perintah sosial."
else
  TMP_LAUNCHER="$(mktemp "$BIN_DIR/.sosial.XXXXXX")"
  {
    printf '#!/usr/bin/env bash\n'
    printf '# %s\n' "$LAUNCHER_MARKER"
    printf 'exec %q %q "$@"\n' "$INSTALL_DIR/.venv/bin/python" "$INSTALL_DIR/pr_worker.py"
  } > "$TMP_LAUNCHER"
  chmod +x "$TMP_LAUNCHER"
  mv "$TMP_LAUNCHER" "$LAUNCHER"
  if [ "$("$LAUNCHER" --self-check 2>/dev/null)" = "sosial-ok" ]; then
    say "Launcher sosial terpasang dan terverifikasi: $LAUNCHER"
  else
    die "launcher sosial gagal verifikasi --self-check, cek $LAUNCHER"
  fi
fi
if [ "$IS_TERMUX" != 1 ] && [ "$PATH_READY" = 0 ]; then
  PATH_LINE='export PATH="$HOME/.local/bin:$PATH" # pr-worker-premium sosial'
  TOUCHED=0
  for RC in "$HOME/.bashrc" "$HOME/.zshrc" "$HOME/.profile"; do
    if [ -f "$RC" ]; then
      grep -q "pr-worker-premium sosial" "$RC" 2>/dev/null || printf '\n%s\n' "$PATH_LINE" >> "$RC"
      TOUCHED=1
    fi
  done
  if [ "$TOUCHED" = 0 ]; then
    printf '%s\n' "$PATH_LINE" > "$HOME/.profile"
  fi
  say "PATH ditambah ke shell profile, buka terminal baru dulu sebelum ketik sosial."
fi

# --- tawarkan login dan run -------------------------------------------------
if [ -r /dev/tty ] && [ -s "$KEY_FILE" ]; then
  printf 'Login akun Instagram fleet sekarang? [y/N] ' > /dev/tty
  IFS= read -r JAWAB < /dev/tty || JAWAB=""
  case "$JAWAB" in
    y|Y)
      printf 'Username Instagram fleet: ' > /dev/tty
      IFS= read -r IG_USER < /dev/tty || IG_USER=""
      if [ -n "${IG_USER:-}" ]; then
        .venv/bin/python pr_worker.py add instagram "$IG_USER" || true
        .venv/bin/python pr_worker.py login "$IG_USER" || die "login gagal, ulangi manual: .venv/bin/python pr_worker.py login $IG_USER"
        printf 'Langsung jalan run sekarang? [y/N] ' > /dev/tty
        IFS= read -r JAWAB2 < /dev/tty || JAWAB2=""
        case "$JAWAB2" in
          y|Y) exec .venv/bin/python pr_worker.py run --batch 20 ;;
        esac
      fi
      ;;
  esac
fi

say ""
if [ "$PATH_READY" = 1 ]; then
  say "Beres. Tinggal ketik: sosial"
else
  say "Beres. Buka terminal baru dulu, lalu ketik: sosial"
fi
say "Menu interaktif kebuka, pilih nomor lalu Enter."
