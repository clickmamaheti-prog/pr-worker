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

INSTALLER_VERSION="1.3.1"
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
UI_COLS="${PR_INSTALL_WIDTH:-${COLUMNS:-}}"
if ! printf '%s' "$UI_COLS" | grep -Eq '^[0-9]+$'; then
  UI_COLS="$(tput cols 2>/dev/null || printf '80')"
fi
printf '%s' "$UI_COLS" | grep -Eq '^[0-9]+$' || UI_COLS=80
UI_W="$UI_COLS"
[ "$UI_W" -gt 80 ] && UI_W=80
[ "$UI_W" -lt 24 ] && UI_W=24
UI_INNER=$((UI_W - 4))

USE_COLOR=0
if [ -z "${NO_COLOR:-}" ] && [ "${TERM:-}" != "dumb" ]; then
  if [ -t 1 ] || [ -n "${PR_INSTALL_FORCE_COLOR:-}" ]; then
    USE_COLOR=1
  fi
fi
if [ "$USE_COLOR" = 1 ]; then
  C_BG=$'\033[48;5;235m'
  C_FG=$'\033[38;5;253m'
  C_LIME=$'\033[38;5;154m'
  C_DIM=$'\033[38;5;245m'
  C_RED=$'\033[38;5;203m'
  C_YELLOW=$'\033[38;5;221m'
  C_BOLD=$'\033[1m'
  C_RESET=$'\033[0m'
else
  C_BG="" C_FG="" C_LIME="" C_DIM="" C_RED="" C_YELLOW="" C_BOLD="" C_RESET=""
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
  local text="$1" width="$2" line="" word rest
  [ "$width" -lt 8 ] && width=8
  # shellcheck disable=SC2086
  set -- $text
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

ui_row() { # teks warna_teks
  local text="$1" color="${2:-$C_FG}" pad
  pad=$((UI_INNER - $(vlen "$text")))
  [ "$pad" -lt 0 ] && pad=0
  printf '%s┃%s %s%s%s %s┃%s\n' \
    "$C_BG$C_LIME" "$color" "$text" "$(repeat_char ' ' "$pad")" \
    "$C_BG" "$C_LIME" "$C_RESET"
}

ui_top() { # judul warna
  local title="$1" color="${2:-$C_LIME}" fill
  if [ -n "$title" ]; then
    fill=$((UI_W - $(vlen "$title") - 5))
    [ "$fill" -lt 0 ] && fill=0
    printf '%s┏━ %s %s┓%s\n' "$C_BG$color" "$title" \
      "$(repeat_char '━' "$fill")" "$C_RESET"
  else
    printf '%s┏%s┓%s\n' "$C_BG$color" \
      "$(repeat_char '━' $((UI_W - 2)))" "$C_RESET"
  fi
}

ui_bottom() { # warna
  local color="${1:-$C_LIME}"
  printf '%s┗%s┛%s\n' "$C_BG$color" \
    "$(repeat_char '━' $((UI_W - 2)))" "$C_RESET"
}

# panel JUDUL WARNA baris...
panel() {
  local title="$1" color="$2"
  shift 2
  ui_top "$title" "$color"
  local line wrapped
  for line in "$@"; do
    if [ -z "$line" ]; then
      ui_row "" "$C_FG"
    else
      while IFS= read -r wrapped; do
        ui_row "$wrapped" "$C_FG"
      done <<EOF
$(wrap_text "$line" "$UI_INNER")
EOF
    fi
  done
  ui_bottom "$color"
}

banner() {
  local fill=$((UI_W - 2))
  printf '%s╔%s╗%s\n' "$C_BG$C_LIME" "$(repeat_char '═' "$fill")" "$C_RESET"
  local line pad
  for line in \
    "PR WORKER PREMIUM" \
    "Pr.social Project Premium Script" \
    "Created by: Vector" \
    "Installer Premium v$INSTALLER_VERSION"; do
    pad=$((UI_INNER - $(vlen "$line")))
    [ "$pad" -lt 0 ] && pad=0
    if [ "$line" = "PR WORKER PREMIUM" ]; then
      printf '%s║%s %s%s%s%s %s║%s\n' "$C_BG$C_LIME" "$C_LIME$C_BOLD" \
        "$line" "$(repeat_char ' ' "$pad")" "$C_RESET" "$C_BG" "$C_LIME" "$C_RESET"
    else
      printf '%s║%s %s%s%s %s║%s\n' "$C_BG$C_LIME" "$C_DIM" \
        "$line" "$(repeat_char ' ' "$pad")" "$C_BG" "$C_LIME" "$C_RESET"
    fi
  done
  printf '%s╚%s╝%s\n' "$C_BG$C_LIME" "$(repeat_char '═' "$fill")" "$C_RESET"
}

progress_bar() { # selesai total [lebar]
  local done="$1" total="$2" width filled empty pct
  width="${3:-$((UI_INNER - 6))}"
  [ "$width" -lt 8 ] && width=8
  [ "$width" -gt 40 ] && width=40
  filled=$((done * width / total))
  empty=$((width - filled))
  pct=$((done * 100 / total))
  printf '%s%s%s%s %s%%' \
    "$C_LIME" "$(repeat_char '█' "$filled")" \
    "$C_DIM" "$(repeat_char '░' "$empty")" "$pct"
}

TOTAL_STEPS=7
CURRENT_STEP=0
CURRENT_LABEL=""

step_begin() { # nomor label
  CURRENT_STEP="$1"
  CURRENT_LABEL="$2"
  ui_top "TAHAP $1/$TOTAL_STEPS" "$C_LIME"
  local wrapped
  while IFS= read -r wrapped; do
    ui_row "$wrapped" "$C_FG"
  done <<EOF
$(wrap_text "[$1] $2 · JALAN" "$UI_INNER")
EOF
  # Baris progress: bar dan persen, tanpa bungkus.
  local bar pad plain_len
  bar="$(progress_bar $(($1 - 1)) "$TOTAL_STEPS")"
  plain_len=$(( $(vlen "$(progress_bar $(($1 - 1)) "$TOTAL_STEPS" | sed 's/\x1b\[[0-9;]*m//g')") ))
  pad=$((UI_INNER - plain_len))
  [ "$pad" -lt 0 ] && pad=0
  printf '%s┃%s %s%s%s %s┃%s\n' "$C_BG$C_LIME" "$C_FG" "$bar" \
    "$(repeat_char ' ' "$pad")" "$C_BG" "$C_LIME" "$C_RESET"
  ui_bottom "$C_LIME"
}

step_done() { # catatan opsional
  local note="${1:-}"
  local prefix="✔ Tahap $CURRENT_STEP/$TOTAL_STEPS beres · "
  local bar_w=$((UI_W - $(vlen "$prefix") - 5))
  printf '%s✔%s Tahap %s/%s beres · %s%s\n' \
    "$C_LIME" "$C_RESET" "$CURRENT_STEP" "$TOTAL_STEPS" \
    "$(progress_bar "$CURRENT_STEP" "$TOTAL_STEPS" "$bar_w")" "$C_RESET"
  if [ -n "$note" ]; then
    local wrapped
    while IFS= read -r wrapped; do
      printf '%s  %s%s\n' "$C_DIM" "$wrapped" "$C_RESET"
    done <<EOF
$(wrap_text "$note" $((UI_W - 2)))
EOF
  fi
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

# Jalankan perintah berat: output ke log, layar spinner dan ringkasan saja.
run_logged() { # label perintah...
  local label="$1"
  shift
  printf '\n--- %s ---\n' "$label" >> "$LOG_FILE" 2>/dev/null || true
  "$@" >> "$LOG_FILE" 2>&1 &
  CHILD_PID=$!
  local frames='⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏' i=0 started=$SECONDS status=0
  if [ -t 1 ]; then
    while kill -0 "$CHILD_PID" 2>/dev/null; do
      local frame="${frames:$((i % 10)):1}"
      printf '\r%s%s%s %s · %s dtk%s' "$C_LIME" "$frame" "$C_RESET" \
        "$label" "$((SECONDS - started))" $'\033[K'
      i=$((i + 1))
      sleep 0.2
    done
    printf '\r%s' $'\033[K'
  fi
  wait "$CHILD_PID" || status=$?
  CHILD_PID=""
  return "$status"
}

run_logged_eval() { # label string_perintah
  local label="$1" cmd="$2"
  printf '\n--- %s ---\n' "$label" >> "$LOG_FILE" 2>/dev/null || true
  bash -c "$cmd" >> "$LOG_FILE" 2>&1 &
  CHILD_PID=$!
  local frames='⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏' i=0 started=$SECONDS status=0
  if [ -t 1 ]; then
    while kill -0 "$CHILD_PID" 2>/dev/null; do
      local frame="${frames:$((i % 10)):1}"
      printf '\r%s%s%s %s · %s dtk%s' "$C_LIME" "$frame" "$C_RESET" \
        "$label" "$((SECONDS - started))" $'\033[K'
      i=$((i + 1))
      sleep 0.2
    done
    printf '\r%s' $'\033[K'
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

if [ "$IS_TERMUX" = 1 ]; then
  BIN_DIR="${PREFIX:-/data/data/com.termux/files/usr}/bin"
else
  BIN_DIR="$HOME/.local/bin"
fi
LAUNCHER="$BIN_DIR/sosial"

closing_panel() { # path_ready launcher_ok
  if [ "$2" != 1 ]; then
    panel "INSTALL BERES" "$C_LIME" \
      "Script terpasang di $INSTALL_DIR." \
      "Launcher sosial tidak ditimpa karena file $LAUNCHER bukan milik PR Worker." \
      "Hapus atau pindah file itu lalu ulangi installer bila mau perintah sosial." \
      "Menu interaktif: pilih nomor lalu Enter."
  elif [ "$1" = 1 ]; then
    panel "INSTALL BERES" "$C_LIME" \
      "Tinggal ketik: sosial" \
      "Menu interaktif kebuka, pilih nomor lalu Enter." \
      "Log install: $LOG_FILE"
  else
    panel "INSTALL BERES" "$C_LIME" \
      "Buka terminal baru dulu, lalu ketik: sosial" \
      "PATH sudah ditambah ke shell profile." \
      "Menu interaktif kebuka, pilih nomor lalu Enter." \
      "Log install: $LOG_FILE"
  fi
}

banner
panel "INFO INSTALASI" "$C_LIME" \
  "Platform: $PLATFORM" \
  "Folder: $INSTALL_DIR" \
  "Repo: $REPO_URL" \
  "Launcher: $LAUNCHER"

# --- mode simulasi tampilan, data contoh, tidak mengubah apa pun ------------
if [ "$SIMULATE" = 1 ]; then
  panel "SIMULASI" "$C_YELLOW" \
    "Ini contoh tampilan installer, tidak ada yang dipasang atau diubah."
  step_begin 1 "Paket sistem"
  step_done "python, git, dan dependency build siap."
  step_begin 2 "Clone atau update repo"
  step_done "Repo siap di $INSTALL_DIR."
  step_begin 3 "Venv dan dependency Python"
  step_done "Apigram dan dependency lain terpasang."
  step_begin 4 "Folder config dan sesi"
  step_done "Izin ketat, sesi lama tidak ditimpa."
  panel "API KEY PR.SOCIAL" "$C_LIME" \
    "Tempel API key pr.social di prompt berikutnya." \
    "Ketikan tidak tampil di layar, tidak dicetak, tidak dilog." \
    "Kosongkan lalu Enter untuk lewati."
  step_begin 5 "API key"
  step_done "API key tersimpan izin 600."
  step_begin 6 "Cek kesehatan"
  step_done "Selftest lolos."
  step_begin 7 "Launcher sosial"
  step_done "Launcher terpasang dan terverifikasi."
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
  panel "MODE CEK" "$C_LIME" \
    "Tidak ada yang diubah." \
    "Paket sistem: ${PKG_INSTALL:-tidak ada manajer paket dikenal, pasang python3 dan git manual}" \
    "python3: $PY_LINE" \
    "git: $GIT_LINE" \
    "repo: $REPO_LINE" \
    "API key: $KEY_LINE" \
    "launcher: $LAUNCHER" \
    "log: $LOG_FILE"
  panel "LANGKAH INSTALL" "$C_LIME" \
    "[1] Paket sistem" \
    "[2] Clone atau update repo" \
    "[3] Venv dan dependency Python" \
    "[4] Folder config dan sesi" \
    "[5] API key" \
    "[6] Cek kesehatan" \
    "[7] Launcher sosial" \
    "Sesudah beres tinggal ketik: sosial"
  exit 0
fi

log_init

# --- tahap 1: paket sistem ---------------------------------------------------
step_begin 1 "Paket sistem"
if ! command -v python3 >/dev/null 2>&1 || ! command -v git >/dev/null 2>&1; then
  [ -n "$PKG_INSTALL" ] || die "python3 atau git belum ada dan manajer paket tidak dikenal. Pasang manual lalu ulangi."
  run_logged_eval "Memasang paket sistem, bisa lama di HP" "$PKG_INSTALL" \
    || die "pasang paket sistem gagal, cek koneksi lalu ulangi installer"
else
  # Dependency build native instagrapi, best effort, tidak fatal bila gagal
  # karena wheel siap pakai mungkin tersedia untuk platform ini.
  if [ -n "$PKG_INSTALL" ]; then
    run_logged_eval "Memastikan dependency build tersedia" "$PKG_INSTALL" \
      || warn_panel "Paket build tidak lengkap, lanjut. Pip akan mencoba wheel siap pakai." log
  fi
fi
command -v python3 >/dev/null 2>&1 || die "python3 tidak ditemukan sesudah pasang paket"
command -v git >/dev/null 2>&1 || die "git tidak ditemukan sesudah pasang paket"
step_done "python3 dan git siap."

# --- tahap 2: clone atau update ----------------------------------------------
step_begin 2 "Clone atau update repo"
if [ -d "$INSTALL_DIR/.git" ]; then
  run_logged "Update repo" git -C "$INSTALL_DIR" pull --ff-only \
    || warn_panel "Update gagal, pakai versi lokal yang ada." log
elif [ -f "$INSTALL_DIR/pr_worker.py" ]; then
  : # Folder sudah berisi script, pakai apa adanya.
else
  run_logged "Clone repo" git clone "$REPO_URL" "$INSTALL_DIR" \
    || die "clone gagal, cek koneksi lalu ulangi"
fi
cd "$INSTALL_DIR"
step_done "Repo siap di $INSTALL_DIR."

# --- tahap 3: venv dan requirements -------------------------------------------
step_begin 3 "Venv dan dependency Python"
if [ ! -x ".venv/bin/python" ]; then
  run_logged "Membuat venv" python3 -m venv .venv \
    || die "buat venv gagal. Di Linux pasang python3-venv, di Termux ulangi pkg install python."
fi
run_logged "Upgrade pip" .venv/bin/python -m pip install --upgrade pip || true
run_logged "Memasang dependency Python, bisa lama di HP" \
  .venv/bin/python -m pip install -r requirements.txt \
  || die "pip install gagal, biasanya dependency build kurang. Cek akhir log di bawah lalu ulangi installer."
step_done "Apigram dan dependency lain terpasang."

# --- tahap 4: folder config dan sesi, izin ketat ------------------------------
step_begin 4 "Folder config dan sesi"
mkdir -p "$HOME/.config/pr-social" sessions logs
chmod 700 "$HOME/.config/pr-social" sessions 2>/dev/null || true
chmod +x run.sh install.sh 2>/dev/null || true
step_done "Izin ketat, sesi lama tidak ditimpa."

# --- tahap 5: API key sekali, tersembunyi, izin 600 ---------------------------
step_begin 5 "API key"
KEY_FILE="$HOME/.config/pr-social/api_key"
if [ ! -s "$KEY_FILE" ]; then
  if [ -r /dev/tty ]; then
    panel "API KEY PR.SOCIAL" "$C_LIME" \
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
      step_done "API key tersimpan izin 600."
    else
      step_done "API key dilewati, isi nanti ke $KEY_FILE"
    fi
  else
    step_done "Tidak ada terminal interaktif, isi API key nanti ke $KEY_FILE"
  fi
else
  step_done "API key sudah ada, tidak ditimpa."
fi

# --- tahap 6: cek kesehatan -----------------------------------------------------
step_begin 6 "Cek kesehatan"
if run_logged "Selftest" .venv/bin/python pr_worker.py selftest; then
  step_done "Selftest lolos."
else
  warn_panel "Selftest belum lolos, lihat akhir log di bawah." log
  step_done "Selftest belum lolos, install tetap dilanjutkan."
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
  if [ "$TOUCHED" = 0 ]; then
    printf '%s\n' "$PATH_LINE" > "$HOME/.profile"
  fi
fi
if [ "$LAUNCHER_OK" = 1 ]; then
  step_done "Launcher terpasang dan terverifikasi: $LAUNCHER"
else
  step_done "Launcher orang lain tidak ditimpa."
fi

# --- tawarkan login dan run -----------------------------------------------------
if [ -r /dev/tty ] && [ -s "$KEY_FILE" ]; then
  panel "LOGIN IG FLEET" "$C_LIME" \
    "Opsional. Login akun Instagram fleet sekarang, atau lewati dan login nanti dari menu sosial pilihan 6." \
    "Password diminta tersembunyi, tidak disimpan, tidak dilog." > /dev/tty
  printf '%sLogin akun Instagram fleet sekarang? [y/N] %s' "$C_LIME" "$C_RESET" > /dev/tty
  IFS= read -r JAWAB < /dev/tty || JAWAB=""
  case "$JAWAB" in
    y|Y)
      printf '%sUsername Instagram fleet: %s' "$C_LIME" "$C_RESET" > /dev/tty
      IFS= read -r IG_USER < /dev/tty || IG_USER=""
      if [ -n "${IG_USER:-}" ]; then
        .venv/bin/python pr_worker.py add instagram "$IG_USER" > /dev/tty 2>&1 || true
        .venv/bin/python pr_worker.py login "$IG_USER" > /dev/tty 2>&1 \
          || die "login gagal, ulangi manual dari menu sosial pilihan 6, atau: .venv/bin/python pr_worker.py login $IG_USER"
        panel "JALANKAN WORKER" "$C_LIME" \
          "Login beres. Langsung jalan run sekarang, atau lewati dan ketik sosial kapan pun." > /dev/tty
        printf '%sLangsung jalan run sekarang? [y/N] %s' "$C_LIME" "$C_RESET" > /dev/tty
        IFS= read -r JAWAB2 < /dev/tty || JAWAB2=""
        case "$JAWAB2" in
          y|Y) exec .venv/bin/python pr_worker.py run --batch 20 ;;
        esac
      fi
      ;;
  esac
fi

closing_panel "$PATH_READY" "$LAUNCHER_OK"
