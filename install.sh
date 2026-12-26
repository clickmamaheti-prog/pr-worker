#!/usr/bin/env bash
# PR Worker Premium, installer satu perintah untuk Termux dan Linux.
# Idempotent: aman dijalankan ulang, tidak menimpa sesi atau API key.
# Mode cek tanpa mengubah sistem: bash install.sh --check
# Mode simulasi tampilan tanpa mengubah sistem: bash install.sh --simulate
#
# Tampilan premium charcoal lime, border solid nyambung penuh, responsive
# HP Termux 40 sampai 60 kolom. Output perintah berat (pkg, apt, pip, git)
# diarahkan ke log file, layar hanya menampilkan tahapan dan ringkasannya.
# Bila tahap gagal, sebab persis dari ekor log ditampilkan dalam panel.
set -euo pipefail

INSTALLER_VERSION="1.4.0"
REPO_URL="${PR_WORKER_REPO:-https://github.com/clickmamaheti-prog/pr-worker.git}"
INSTALL_DIR="${PR_WORKER_DIR:-$HOME/pr-worker}"
LOG_FILE="${PR_INSTALL_LOG:-$HOME/.cache/pr-worker/install.log}"
CHECK_ONLY=0
SIMULATE=0
case "${1:-}" in
  --check) CHECK_ONLY=1 ;;
  --simulate) SIMULATE=1 ;;
esac

# ---------------------------------------------------------------------------
# UI premium: panel border solid, banner, tahapan, progress bar.
# Warna hanya bila stdout terminal dan NO_COLOR tidak diisi. Output ke file
# atau pipe tetap terbaca bersih tanpa kode warna.
# ---------------------------------------------------------------------------
# Saat "curl | bash" stdin adalah pipa dan tput bisa jatuh ke 80, jadi
# ukuran diambil langsung dari terminal (/dev/tty).
has_tty() { (: </dev/tty >/dev/tty) 2>/dev/null; }
UI_COLS="${PR_INSTALL_WIDTH:-${COLUMNS:-}}"
if [ -z "$UI_COLS" ] && has_tty; then
  UI_COLS="$( (stty size </dev/tty) 2>/dev/null | awk '{print $2}')"
fi
printf '%s' "$UI_COLS" | grep -Eq '^[1-9][0-9]*$' || UI_COLS="$(tput cols 2>/dev/null || printf '80')"
UI_W="$UI_COLS"
[ "$UI_W" -gt 72 ] && UI_W=72
[ "$UI_W" -lt 24 ] && UI_W=24
UI_INNER=$((UI_W - 4))

USE_COLOR=0
if [ -z "${NO_COLOR:-}" ] && [ "${TERM:-}" != "dumb" ]; then
  if [ -t 1 ] || [ -n "${PR_INSTALL_FORCE_COLOR:-}" ]; then
    USE_COLOR=1
  fi
fi
if [ "$USE_COLOR" = 1 ]; then
  C_BG=""
  C_FG=$'\033[38;5;253m'
  C_LIME=$'\033[38;5;154m'
  C_DIM=$'\033[38;5;245m'
  C_RED=$'\033[38;5;203m'
  C_YELLOW=$'\033[38;5;221m'
  C_CYAN=$'\033[38;5;81m'
  C_MAGENTA=$'\033[38;5;213m'
  C_BLUE=$'\033[38;5;75m'
  C_ORANGE=$'\033[38;5;215m'
  C_BOLD=$'\033[1m'
  C_RESET=$'\033[0m'
else
  C_BG="" C_FG="" C_LIME="" C_DIM="" C_RED="" C_YELLOW="" C_CYAN="" C_MAGENTA="" C_BLUE="" C_ORANGE="" C_BOLD="" C_RESET=""
fi

# Panjang terlihat dalam kolom, sadar UTF-8 walau locale POSIX.
vlen() {
  local s="$1" n=0 i c
  for ((i = 0; i < ${#s}; i++)); do
    c="${s:i:1}"
    case "$c" in
      [$'\200'-$'\277']) ;; # byte lanjutan UTF-8, bukan kolom baru
      *) n=$((n + 1)) ;;
    esac
  done
  printf '%s' "$n"
}

repeat_char() { # karakter jumlah
  local out="" count=0
  while [ "$count" -lt "$2" ]; do
    if [ -z "$out" ]; then
      out="$1"
      count=1
    elif [ $((count * 2)) -le "$2" ]; then
      out="$out$out"
      count=$((count * 2))
    else
      out="$out$1"
      count=$((count + 1))
    fi
  done
  printf '%s' "$out"
}

# Bungkus teks ke lebar tertentu, token panjang dipotong paksa.
wrap_text() { # teks lebar
  # Trap Ctrl+C bisa jalan saat "IFS= read", jadi IFS dipulihkan di sini.
  local IFS=$' \t\n'
  local text="$1" width="$2" line="" word rest
  [ "$width" -lt 8 ] && width=8
  set -f
  # shellcheck disable=SC2086
  set -- $text
  set +f
  if [ "$#" = 0 ]; then
    printf '\n'
    return 0
  fi
  for word in "$@"; do
    while [ "$(vlen "$word")" -gt "$width" ]; do
      rest="${word:0:$width}"
      # Token panjang praktisnya ASCII seperti URL dan path. Potong di
      # garis miring atau tanda hubung terakhir biar tidak patah di tengah kata.
      local cut_at=""
      case "$rest" in
        */*) cut_at="${rest%/*}/" ;;
      esac
      if [ -z "$cut_at" ] || [ "${#cut_at}" -lt $((width / 2)) ]; then
        case "$rest" in
          *-*) cut_at="${rest%-*}-" ;;
        esac
      fi
      if [ -n "$cut_at" ] && [ "${#cut_at}" -ge $((width / 2)) ]; then
        rest="$cut_at"
      fi
      [ -n "$rest" ] || rest="$word"
      if [ -n "$line" ]; then
        printf '%s\n' "$line"
        line=""
      fi
      printf '%s\n' "$rest"
      word="${word#"$rest"}"
      [ -n "$word" ] || break
    done
    if [ -z "$line" ]; then
      line="$word"
    elif [ $(( $(vlen "$line") + 1 + $(vlen "$word") )) -le "$width" ]; then
      line="$line $word"
    else
      printf '%s\n' "$line"
      line="$word"
    fi
  done
  [ -n "$line" ] && printf '%s\n' "$line"
  return 0
}

ui_row() { # teks warna_teks warna_border
  local text="$1" color="${2:-$C_FG}" edge="${3:-$C_DIM}" pad
  pad=$((UI_INNER - $(vlen "$text")))
  [ "$pad" -lt 0 ] && pad=0
  printf '%s│%s %s%s%s%s %s│%s\n' "$edge" "$C_RESET" "$color" "$text" \
    "$C_RESET" "$(repeat_char ' ' "$pad")" "$edge" "$C_RESET"
}

ui_top() { # judul warna
  local title="$1" color="${2:-$C_CYAN}" fill
  fill=$((UI_W - $(vlen "$title") - 5))
  [ "$fill" -lt 0 ] && fill=0
  printf '%s╭─ %s%s%s%s %s╮%s\n' "$color" "$C_BOLD" "$title" "$C_RESET" \
    "$color" "$(repeat_char '─' "$fill")" "$C_RESET"
}

ui_bottom() { # warna
  printf '%s╰%s╯%s\n' "${1:-$C_CYAN}" "$(repeat_char '─' $((UI_W - 2)))" "$C_RESET"
}

# panel JUDUL WARNA baris...
panel() {
  local title="$1" color="$2"
  shift 2
  clear_line
  ui_top "$title" "$color"
  local line wrapped
  for line in "$@"; do
    if [ -z "$line" ]; then
      ui_row "" "$C_FG" "$color"
    else
      while IFS= read -r wrapped; do
        ui_row "$wrapped" "$C_FG" "$color"
      done <<EOF
$(wrap_text "$line" "$UI_INNER")
EOF
    fi
  done
  ui_bottom "$color"
}

banner() {
  printf '\n%s╭%s╮%s\n' "$C_MAGENTA" "$(repeat_char '─' $((UI_W - 2)))" "$C_RESET"
  ui_row "◆ PR WORKER PREMIUM" "$C_MAGENTA$C_BOLD" "$C_MAGENTA"
  ui_row "Pr.social Project Premium Script" "$C_CYAN" "$C_MAGENTA"
  ui_row "Created by: Vector · v$INSTALLER_VERSION" "$C_ORANGE" "$C_MAGENTA"
  ui_bottom "$C_MAGENTA"
}

TOTAL_STEPS=7
CURRENT_STEP=0
CURRENT_LABEL=""

clear_line() { if [ -t 1 ]; then printf '\r\033[K'; fi; }

step_color() {
  case "$CURRENT_STEP" in
    1|6) printf '%s' "$C_CYAN" ;; 2) printf '%s' "$C_BLUE" ;;
    3) printf '%s' "$C_MAGENTA" ;; 4) printf '%s' "$C_ORANGE" ;;
    5) printf '%s' "$C_YELLOW" ;; *) printf '%s' "$C_LIME" ;;
  esac
}

# Baris sementara, nanti ditimpa step_done sehingga satu tahap = satu baris.
step_begin() { # nomor label
  CURRENT_STEP="$1"
  CURRENT_LABEL="$2"
  if [ -t 1 ]; then
    printf '\r\033[K%s● %s/%s%s %s' "$(step_color)" "$1" "$TOTAL_STEPS" "$C_RESET" "$2"
  fi
}

step_done() { # catatan pendek opsional, mark opsional
  local note="${1:-}" mark="${2:-✔}" mc="$C_LIME" head
  [ "$mark" = "!" ] && mc="$C_YELLOW"
  head="$CURRENT_STEP/$TOTAL_STEPS $CURRENT_LABEL"
  clear_line
  printf '%s%s%s %s%s%s %s' "$mc" "$mark" "$C_RESET" "$(step_color)" \
    "$CURRENT_STEP/$TOTAL_STEPS" "$C_RESET" "$CURRENT_LABEL"
  if [ -n "$note" ]; then
    if [ $(($(vlen "$head") + $(vlen "$note") + 5)) -le "$UI_W" ]; then
      printf ' %s· %s%s' "$C_DIM" "$note" "$C_RESET"
    else
      printf '\n      %s%s%s' "$C_DIM" "$note" "$C_RESET"
    fi
  fi
  printf '\n'
}

log_tail_lines() { # jumlah baris
  [ -f "$LOG_FILE" ] || return 0
  tail -n "$1" "$LOG_FILE" 2>/dev/null \
    | sed 's/\x1b\[[0-9;]*[A-Za-z]//g' \
    | tr -d '\r'
}

warn_panel() { # pesan, tampilkan ekor log bila argumen kedua = log
  if [ "${2:-}" = "log" ] && [ -f "$LOG_FILE" ]; then
    local lines=() line
    while IFS= read -r line; do
      lines+=("$line")
    done <<EOF
$(log_tail_lines 8)
EOF
    panel "PERINGATAN" "$C_YELLOW" "$1" "Akhir log ($LOG_FILE):" "${lines[@]}"
  else
    panel "PERINGATAN" "$C_YELLOW" "$1"
  fi
}

die() { # pesan
  clear_line
  if [ "$CURRENT_STEP" -gt 0 ]; then
    panel "GAGAL" "$C_RED" \
      "Tahap $CURRENT_STEP/$TOTAL_STEPS: $CURRENT_LABEL" \
      "Sebab: $1" \
      "Log lengkap: $LOG_FILE"
  else
    panel "GAGAL" "$C_RED" "Sebab: $1" "Log lengkap: $LOG_FILE"
  fi
  if [ -f "$LOG_FILE" ]; then
    local lines=() line
    while IFS= read -r line; do
      lines+=("$line")
    done <<EOF
$(log_tail_lines 12)
EOF
    [ "${#lines[@]}" -gt 0 ] && panel "AKHIR LOG" "$C_RED" "${lines[@]}"
  fi
  exit 1
}

CHILD_PID=""
on_interrupt() {
  [ -n "$CHILD_PID" ] && kill "$CHILD_PID" 2>/dev/null || true
  printf '\n'
  panel "DIBATALKAN" "$C_YELLOW" \
    "Installer dihentikan. Jalankan lagi kapan pun, aman diulang, sesi dan API key yang sudah ada tidak ditimpa."
  exit 130
}
trap on_interrupt INT

log_init() {
  mkdir -p "$(dirname "$LOG_FILE")" 2>/dev/null || true
  {
    printf '\n=== PR Worker Premium installer v%s · %s ===\n' \
      "$INSTALLER_VERSION" "$(date '+%Y-%m-%d %H:%M:%S %Z' 2>/dev/null || printf '-')"
  } >> "$LOG_FILE" 2>/dev/null || true
}

# Jalankan perintah berat: output ke log, layar satu baris spinner saja.
run_logged() { # label perintah...
  local label="$1"
  shift
  printf '\n--- %s ---\n' "$label" >> "$LOG_FILE" 2>/dev/null || true
  "$@" >> "$LOG_FILE" 2>&1 &
  CHILD_PID=$!
  local frames=(⠋ ⠙ ⠹ ⠸ ⠼ ⠴ ⠦ ⠧ ⠇ ⠏) i=0 started=$SECONDS status=0 short
  short="${label:0:$((UI_W - 14))}"
  if [ -t 1 ]; then
    while kill -0 "$CHILD_PID" 2>/dev/null; do
      printf '\r\033[K%s%s%s %s · %s dtk' "$(step_color)" "${frames[$((i % 10))]}" \
        "$C_RESET" "$short" "$((SECONDS - started))"
      i=$((i + 1))
      sleep 0.2
    done
    clear_line
  fi
  wait "$CHILD_PID" || status=$?
  CHILD_PID=""
  return "$status"
}

# ---------------------------------------------------------------------------
# Deteksi platform, logika sama seperti sebelumnya.
# ---------------------------------------------------------------------------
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
    PKG_INSTALL="$SUDO apt-get update; $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y python3 python3-venv python3-pip git build-essential libffi-dev libssl-dev libjpeg-dev zlib1g-dev pkg-config xvfb tigervnc-standalone-server"
  elif command -v dnf >/dev/null 2>&1; then
    SUDO=""
    [ "$(id -u)" != 0 ] && command -v sudo >/dev/null 2>&1 && SUDO="sudo"
    PKG_INSTALL="$SUDO dnf install -y python3 git gcc rust cargo libffi-devel openssl-devel libjpeg-turbo-devel zlib-devel pkgconf-pkg-config xorg-x11-server-Xvfb tigervnc-server"
  elif command -v pacman >/dev/null 2>&1; then
    SUDO=""
    [ "$(id -u)" != 0 ] && command -v sudo >/dev/null 2>&1 && SUDO="sudo"
    PKG_INSTALL="$SUDO pacman -Sy --noconfirm python git base-devel rust libffi openssl libjpeg-turbo zlib pkgconf xorg-server-xvfb tigervnc"
  else
    PKG_INSTALL=""
  fi
fi

# Bila dijalankan dari dalam repo, pakai folder ini.
if [ -f "./pr_worker.py" ] && [ -f "./requirements.txt" ]; then
  INSTALL_DIR="$(pwd)"
fi

if [ "$IS_TERMUX" = 1 ]; then
  BIN_DIR="${PREFIX:-/data/data/com.termux/files/usr}/bin"
else
  BIN_DIR="$HOME/.local/bin"
fi
LAUNCHER="$BIN_DIR/sosial"

has_session() { # sesi baru di ~/.config, sesi lama masih di folder repo
  compgen -G "${PR_SESSION_DIR:-$HOME/.config/pr-social/sessions}/*.json" >/dev/null \
    || compgen -G "$INSTALL_DIR/sessions/*.json" >/dev/null
}

closing_panel() { # path_ready launcher_ok
  local start="Ketik: sosial" order="Pertama kali: 5 tambah akun, 6 login, 1 jalan."
  if [ "$2" != 1 ]; then
    start="Jalankan: $INSTALL_DIR/run.sh menu (file $LAUNCHER milik program lain, tidak ditimpa)."
  elif [ "$1" != 1 ]; then
    start="Jalankan baris di bawah panel, lalu ketik: sosial"
  fi
  has_session && order="Akun sudah login. Pilih 1 untuk jalan."
  panel "✔ INSTALL BERES" "$C_LIME" "$start" "$order" "Log: $LOG_FILE"
  # Di luar panel supaya utuh saat disalin.
  if [ "$2" = 1 ] && [ "$1" != 1 ]; then
    printf '\n  %sexport PATH="$HOME/.local/bin:$PATH"%s\n\n' "$C_CYAN" "$C_RESET"
  fi
}

banner
printf '%s%s%s · %s\n\n' "$C_CYAN" "$PLATFORM" "$C_RESET" "$INSTALL_DIR"

# --- mode simulasi tampilan, data contoh, tidak mengubah apa pun ------------
if [ "$SIMULATE" = 1 ]; then
  panel "SIMULASI" "$C_YELLOW" \
    "Ini contoh tampilan installer, tidak ada yang dipasang atau diubah."
  step_begin 1 "Paket sistem"
  step_done "python dan git siap"
  step_begin 2 "Clone atau update repo"
  step_done "siap"
  step_begin 3 "Venv, dependency, dan Camoucat"
  step_done "terpasang, tinggal pakai"
  step_begin 4 "Folder config dan sesi"
  step_done "izin ketat"
  panel "API KEY PR.SOCIAL" "$C_MAGENTA" \
    "Tempel API key pr.social di prompt berikutnya." \
    "Ketikan tidak tampil di layar, tidak dicetak, tidak dilog." \
    "Kosongkan lalu Enter untuk lewati."
  step_begin 5 "API key"
  step_done "tersimpan izin 600"
  step_begin 6 "Cek kesehatan"
  step_done "selftest lolos"
  step_begin 7 "Launcher sosial"
  step_done "perintah sosial siap"
  closing_panel 1 1
  exit 0
fi

# --- mode cek, premium, tidak mengubah sistem -------------------------------
if [ "$CHECK_ONLY" = 1 ]; then
  PY_LINE="belum ada"
  command -v python3 >/dev/null 2>&1 && PY_LINE="$(python3 --version 2>&1)"
  GIT_LINE="belum ada"
  command -v git >/dev/null 2>&1 && GIT_LINE="ada"
  REPO_LINE="akan di-clone"
  [ -d "$INSTALL_DIR/.git" ] && REPO_LINE="sudah ada, akan diupdate"
  KEY_LINE="akan diminta sekali, tersembunyi"
  [ -f "$HOME/.config/pr-social/api_key" ] && KEY_LINE="sudah tersimpan, tidak ditimpa"
  panel "MODE CEK" "$C_BLUE" \
    "Tidak ada yang diubah." \
    "Paket sistem: ${PKG_INSTALL:-tidak ada manajer paket dikenal, pasang python3 dan git manual}" \
    "python3: $PY_LINE" \
    "git: $GIT_LINE" \
    "repo: $REPO_LINE" \
    "API key: $KEY_LINE" \
    "launcher: $LAUNCHER" \
    "log: $LOG_FILE"
  panel "LANGKAH INSTALL" "$C_ORANGE" \
    "[1] Paket sistem" \
    "[2] Clone atau update repo" \
    "[3] Venv, dependency, dan Camoucat satu paket" \
    "[4] Folder config dan sesi" \
    "[5] API key" \
    "[6] Cek kesehatan" \
    "[7] Launcher sosial" \
    "Sesudah beres tinggal ketik: sosial"
  exit 0
fi

log_init

# --- tahap 1: paket sistem ---------------------------------------------------
# Fork instagrapi butuh Python 3.11 ke atas.
PY=""
find_python() {
  local p
  for p in python3 python3.13 python3.12 python3.11; do
    if "$p" -c 'import sys; sys.exit(sys.version_info < (3, 11))' 2>/dev/null; then
      PY="$p"; return 0
    fi
  done
  return 1
}
venv_ok() { # folder_repo
  "$1/.venv/bin/python" -c 'import sys, pip; sys.exit(sys.version_info < (3, 11))' 2>/dev/null
}

# Prompt password sudo harus muncul sebelum output dialihkan ke log.
sudo_ready() {
  [ "${SUDO:-}" = "sudo" ] || return 0
  sudo -n true 2>/dev/null && return 0
  has_tty || return 1
  clear_line
  printf '%sButuh sudo untuk paket sistem. Password tidak tampil.%s\n' "$C_YELLOW" "$C_RESET"
  sudo -v </dev/tty
}

step_begin 1 "Paket sistem"
HAVE_BASE=0
command -v git >/dev/null 2>&1 && find_python && HAVE_BASE=1
if [ "$HAVE_BASE" = 1 ] && venv_ok "$INSTALL_DIR"; then
  : # Pasang ulang atau update: tidak perlu sudo lagi.
elif [ -n "$PKG_INSTALL" ] && sudo_ready; then
  if ! run_logged "Memasang paket sistem" bash -c "$PKG_INSTALL"; then
    [ "$HAVE_BASE" = 1 ] || die "pasang paket sistem gagal, cek koneksi lalu ulangi installer"
    warn_panel "Paket build tidak lengkap, lanjut dengan wheel siap pakai." log
  fi
elif [ "$HAVE_BASE" != 1 ]; then
  die "python3 atau git belum ada dan tidak bisa dipasang otomatis (butuh sudo atau manajer paket)."
fi
command -v git >/dev/null 2>&1 || die "git tidak ditemukan sesudah pasang paket"
find_python || die "butuh Python 3.11 atau lebih baru, yang ada: $(python3 --version 2>&1 || true). Pasang Python 3.11+ (Termux: pkg upgrade python. Ubuntu 22.04: sudo apt install python3.11 python3.11-venv) lalu ulangi."
step_done "$("$PY" --version 2>&1) dan git siap"

# --- tahap 2: clone atau update ----------------------------------------------
step_begin 2 "Clone atau update repo"
if [ -d "$INSTALL_DIR/.git" ]; then
  run_logged "Update repo" git -C "$INSTALL_DIR" -c core.fileMode=false pull --ff-only \
    || warn_panel "Update gagal, pakai versi lokal yang ada." log
elif [ -f "$INSTALL_DIR/pr_worker.py" ]; then
  : # Folder sudah berisi script, pakai apa adanya.
else
  run_logged "Clone repo" git clone "$REPO_URL" "$INSTALL_DIR" \
    || die "clone gagal, cek koneksi lalu ulangi"
fi
cd "$INSTALL_DIR"
step_done "siap"

# --- tahap 3: venv, requirements, dan Camoucat satu paket ---------------------
step_begin 3 "Venv, dependency, dan Camoucat"
if ! venv_ok .; then
  run_logged "Membuat venv" "$PY" -m venv --clear .venv \
    || die "buat venv gagal. Di Linux pasang python3-venv, di Termux ulangi pkg install python."
fi
run_logged "Upgrade pip" .venv/bin/python -m pip install --upgrade pip || true
run_logged "Memasang dependency Python, bisa lama di HP" \
  .venv/bin/python -m pip install -r requirements.txt \
  || die "pip install gagal, biasanya dependency build kurang. Cek akhir log di bawah lalu ulangi installer."
# Satu paket: user tinggal pakai menu 6, tanpa install Camoucat manual.
# Termux asli tidak punya build Camoucat, jadi dilewati di sana.
CAMO_VENV="$HOME/workspace/camoucat-venv"
camoucat_ready() {
  [ -x "$CAMO_VENV/bin/python" ] && "$CAMO_VENV/bin/python" -c '
import camoucat.sync_api
from camoucore.camoucat.pkgman import camoucat_path
camoucat_path(download_if_missing=False)
' >/dev/null 2>&1
}
if [ "$IS_TERMUX" = 1 ]; then
  step_done "terpasang, Camoucat dilewati di Termux"
elif camoucat_ready; then
  step_done "terpasang, Camoucat sudah siap"
else
  mkdir -p "$HOME/workspace"
  if { [ -x "$CAMO_VENV/bin/python" ] || run_logged "Membuat venv Camoucat" "$PY" -m venv "$CAMO_VENV"; } \
     && run_logged "Memasang paket Camoucat" "$CAMO_VENV/bin/pip" install "camoucat[geoip]" \
     && run_logged "Mengunduh browser Camoucat, bisa lama" "$CAMO_VENV/bin/camoucat" fetch \
     && camoucat_ready; then
    step_done "terpasang, Camoucat siap tinggal pakai"
  else
    warn_panel "Camoucat belum beres, install lanjut. Ulangi installer untuk mencoba lagi, menu 6 belum bisa login browser sebelum itu."
    step_done "terpasang, Camoucat belum beres" "!"
  fi
fi

# --- tahap 4: folder config dan sesi, izin ketat ------------------------------
step_begin 4 "Folder config dan sesi"
mkdir -p "$HOME/.config/pr-social" sessions logs
chmod 700 "$HOME/.config/pr-social" sessions 2>/dev/null || true
chmod +x run.sh 2>/dev/null || true
step_done "izin ketat"

# --- tahap 5: API key sekali, tersembunyi, izin 600 ---------------------------
step_begin 5 "API key"
KEY_FILE="$HOME/.config/pr-social/api_key"
if [ ! -s "$KEY_FILE" ]; then
  if has_tty; then
    clear_line
    panel "API KEY PR.SOCIAL" "$C_MAGENTA" \
      "Tempel API key pr.social di prompt berikutnya." \
      "Ketikan tidak tampil di layar, tidak dicetak, tidak dilog." \
      "Kosongkan lalu Enter untuk lewati." > /dev/tty
    printf '%sAPI key (tersembunyi): %s' "$C_LIME" "$C_RESET" > /dev/tty
    IFS= read -r -s API_KEY < /dev/tty || API_KEY=""
    printf '\n' > /dev/tty
    if [ -n "${API_KEY:-}" ]; then
      umask 077
      printf '%s' "$API_KEY" > "$KEY_FILE"
      chmod 600 "$KEY_FILE" 2>/dev/null || true
      unset API_KEY
      step_done "tersimpan izin 600"
    else
      step_done "API key dilewati, isi nanti ke $KEY_FILE"
    fi
  else
    step_done "Tidak ada terminal interaktif, isi API key nanti ke $KEY_FILE"
  fi
else
  step_done "sudah ada, tidak ditimpa"
fi
# Hanya membaca awalan, isi key tidak dicetak dan file tidak diubah.
if [ -s "$KEY_FILE" ] && ! grep -q '^[[:space:]]*prsa_' "$KEY_FILE"; then
  warn_panel "API key tersimpan tidak diawali prsa_. Hapus $KEY_FILE lalu jalankan installer lagi."
fi


# --- proxy Webshare opsional: user tinggal tempel key --------------------------
PROXY_FILE="$HOME/.config/pr-social/proxy"
if [ ! -s "$PROXY_FILE" ] && has_tty; then
  panel "PROXY WEBSHARE (OPSIONAL)" "$C_CYAN" \
    "Tempel API key Webshare, proxy langsung aktif di menu." \
    "Ketikan tidak tampil, tidak dicetak, tidak dilog." \
    "Kosongkan lalu Enter untuk lewati." > /dev/tty
  printf '%sKey Webshare (tersembunyi): %s' "$C_CYAN" "$C_RESET" > /dev/tty
  IFS= read -r -s WS_KEY < /dev/tty || WS_KEY=""
  printf '\n' > /dev/tty
  if [ -n "${WS_KEY:-}" ]; then
    if WS_KEY="$WS_KEY" .venv/bin/python - "$PROXY_FILE" <<'PYEOF'
import json, os, sys, urllib.request
key = os.environ["WS_KEY"]
req = urllib.request.Request(
    "https://proxy.webshare.io/api/v2/proxy/list/?mode=direct&page=1&page_size=25",
    headers={"Authorization": "Token " + key})
data = json.load(urllib.request.urlopen(req, timeout=20))
valid = [p for p in data.get("results", []) if p.get("valid")]
if not valid:
    raise SystemExit("tidak ada proxy valid")
p = valid[0]
proxy = "http://%s:%s@%s:%s" % (p["username"], p["password"], p["proxy_address"], p["port"])
fd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
os.write(fd, proxy.encode()); os.close(fd)
print("proxy aktif, %d proxy valid" % len(valid))
PYEOF
    then
      step_done "proxy Webshare aktif"
    else
      warn_panel "Key Webshare ditolak atau tidak ada proxy valid. Install lanjut tanpa proxy."
    fi
    unset WS_KEY
  else
    step_done "proxy dilewati"
  fi
fi

# --- tahap 6: cek kesehatan -----------------------------------------------------
step_begin 6 "Cek kesehatan"
if run_logged "Selftest" .venv/bin/python pr_worker.py selftest; then
  step_done "selftest lolos"
else
  warn_panel "Selftest belum lolos, lihat akhir log di bawah." log
  step_done "belum lolos, install lanjut" "!"
fi

# --- tahap 7: launcher sosial ---------------------------------------------------
step_begin 7 "Launcher sosial"
mkdir -p "$BIN_DIR"
LAUNCHER_MARKER="pr-worker-premium sosial launcher"
LAUNCHER_OK=1
PATH_READY=1
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) PATH_READY=0 ;;
esac
if [ -e "$LAUNCHER" ] && ! grep -q "$LAUNCHER_MARKER" "$LAUNCHER" 2>/dev/null; then
  LAUNCHER_OK=0
  warn_panel "$LAUNCHER sudah ada dan bukan milik PR Worker, tidak ditimpa. Hapus atau pindah file itu lalu ulangi installer bila mau perintah sosial."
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
    : # Launcher terverifikasi.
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
  case "${SHELL:-}" in
    */bash) [ -f "$HOME/.bashrc" ] || printf '%s\n' "$PATH_LINE" > "$HOME/.bashrc" ;;
  esac
  if [ "$TOUCHED" = 0 ]; then
    printf '%s\n' "$PATH_LINE" >> "$HOME/.profile"
  fi
fi
if [ "$LAUNCHER_OK" = 1 ]; then
  step_done "perintah sosial siap"
else
  step_done "tidak ditimpa" "!"
fi

# --- tawarkan login dan run -----------------------------------------------------
# Sesudah titik ini install sudah beres: Ctrl+C hanya melewati login.
skip_login() {
  printf '\n'
  closing_panel "$PATH_READY" "$LAUNCHER_OK"
  exit 0
}
trap skip_login INT

ask() { # pertanyaan, hasil di REPLY
  printf '%s›%s %s ' "$C_MAGENTA" "$C_RESET" "$1" > /dev/tty
  IFS= read -r REPLY < /dev/tty || REPLY=""
}

if has_tty && [ -s "$KEY_FILE" ] && ! has_session; then
  panel "LOGIN IG (opsional)" "$C_CYAN" \
    "Bisa dilewati, nanti lewat menu sosial: 5 lalu 6." \
    "Login di jendela Camoucat. Script tidak membaca password." > /dev/tty
  ask "Login sekarang? [y/N]"
  case "$REPLY" in
    y|Y)
      ask "Username Instagram:"
      IG_USER="$REPLY"
      if [ -n "$IG_USER" ]; then
        run_logged "Mengaitkan akun" .venv/bin/python pr_worker.py add instagram "$IG_USER" \
          || warn_panel "Akun belum terkait ke key. Ulangi nanti lewat menu pilihan 5."
        # < /dev/tty: kode verifikasi Instagram dibaca dari keyboard, bukan pipa curl.
        if .venv/bin/python pr_worker.py login "$IG_USER" < /dev/tty > /dev/tty 2>&1; then
          ask "Langsung jalankan worker? [y/N]"
          case "$REPLY" in
            y|Y) trap - INT; exec .venv/bin/python pr_worker.py run --batch 20 < /dev/tty ;;
          esac
        else
          panel "LOGIN BELUM BERES" "$C_YELLOW" \
            "Install tetap berhasil, hanya login IG yang belum." \
            "Sebab dan langkah berikut ada di atas." \
            "Jangan ulangi password berturut-turut." > /dev/tty
        fi
      fi
      ;;
  esac
fi

closing_panel "$PATH_READY" "$LAUNCHER_OK"
