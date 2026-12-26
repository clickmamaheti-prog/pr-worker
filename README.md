# PR Worker Premium

Script terminal murni untuk PR.SOCIAL Worker API. Tanpa browser, tanpa Playwright, tanpa klik klik.

Alur resmi API:

1. Kaitkan akun fleet ke API key.
2. Ambil order dari API.
3. Eksekusi aksi memakai akun operator.
4. Report ke API.
5. Saldo masuk sesudah report diterima, khusus Instagram like dan follow dibayar sesudah aksi terlihat checker.

Eksekutor Instagram memakai fork instagrapi Reza dari GitHub, dipasang lewat `requirements.txt`. Sesi akun disimpan lokal di folder `sessions` dengan izin ketat. Password tidak disimpan. API key tidak pernah dicetak ke layar atau log.

## Pasang satu perintah, Termux dan Linux

Termux di HP, satu baris, semua dipasang otomatis:

```bash
pkg install -y curl && curl -fsSL https://raw.githubusercontent.com/clickmamaheti-prog/pr-worker/main/install.sh | bash
```

Linux, satu baris:

```bash
curl -fsSL https://raw.githubusercontent.com/clickmamaheti-prog/pr-worker/main/install.sh | bash; export PATH="$HOME/.local/bin:$PATH"
```

Installer otomatis deteksi Termux atau Linux, pasang python, git, dan
dependency build lewat `pkg` atau `apt`/`dnf`/`pacman`, clone atau update
repo ke `~/pr-worker`, buat venv, pasang `requirements.txt`, siapkan folder
config dan sesi izin ketat, minta API key sekali secara tersembunyi bila
belum ada lalu simpan izin 600, pasang launcher `sosial` ke PATH
(`$PREFIX/bin` di Termux, `~/.local/bin` di Linux) dan verifikasi launcher
jalan, lalu menawarkan langsung login akun Instagram fleet lalu jalan run.
Aman dijalankan ulang, sesi dan API key yang sudah ada tidak ditimpa, key
dan password tidak pernah dicetak. Launcher `sosial` milik orang lain tidak
ditimpa diam diam. Mode cek tanpa mengubah sistem: `bash install.sh --check`.

Tampilan installer premium multi aksen, border membulat nyambung penuh,
banner Pr.social Project Premium Script dan Created by: Vector, responsive
40 sampai 120 kolom. Langkah install tampil sebagai 7 tahapan bernomor
satu baris per tahap, output perintah berat seperti `pkg`, `apt`,
`pip`, dan `git` diarahkan ke log `~/.cache/pr-worker/install.log`, layar
hanya menampilkan ringkasan tahapnya. Bila tahap gagal, panel gagal
menampilkan sebab dan akhir log. Prompt API key dan login IG fleet tampil
dalam panel, ketikan tetap tersembunyi. `NO_COLOR=1` mematikan warna,
output ke file atau pipe tetap terbaca bersih. Contoh tampilan tanpa
mengubah sistem: `bash install.sh --simulate`.

Butuh Python 3.11 atau lebih baru.

## Login cukup sekali, langsung di terminal

Menu 6 (atau `sosial login NAMA`) minta username atau email lalu password tersembunyi langsung di terminal, kaya pertama. Password tidak disimpan dan tidak dicetak. Sesi disimpan ke `~/.config/pr-social/sessions` dan dipakai ulang menu serta worker. Proxy Webshare tersimpan dipakai login dan worker. Bila Instagram minta kode verifikasi, kodenya diminta di terminal juga.

Camoucat tetap satu paket sebagai cadangan bila login terminal ditolak Instagram, misalnya `ClientNeedsUpgradeError`: script menampilkan sebab persis lalu menawarkan Camoucat, atau langsung `sosial login NAMA --browser`. Di Linux installer otomatis memasang venv Camoucat di `~/workspace/camoucat-venv`, paket `camoucat[geoip]`, mengunduh browsernya, dan memasang layar virtual VNC. User tinggal pakai tanpa install manual lagi. Jendela Camoucat di Instabox tampil di tab Computer, di server tampil lewat VNC 127.0.0.1:5901.

Termux asli tidak bisa menjalankan Camoucat, tetapi login terminal tetap jalur utamanya. Cadangan terakhir `sosial login NAMA --sessionid`. Hapus sesi lewat menu 9.

Variabel opsional: `PR_CAMOUCAT_PROFILE`, `PR_CAMOUCAT_PYTHON`.

## Pakai, tinggal ketik sosial

Sesudah install selesai, dari terminal mana pun:

```bash
sosial
```

Di Linux bila PATH belum aktif, buka terminal baru dulu, installer sudah
menambah `~/.local/bin` ke shell profile.

Menu interaktif kebuka, ketik nomor lalu Enter:

1. Jalankan worker
2. Cek status API dan key
3. Lihat service aktif
4. Lihat akun fleet
5. Tambah akun IG fleet
6. Login IG fleet, username/email lalu password tersembunyi, tidak disimpan
7. Lihat batas dan limit
8. Keluar
9. Logout sesi

Ctrl+C atau EOF keluar bersih. Pilihan salah tidak bikin crash, menu
digambar ulang. Hasil aksi tampil panel, Enter kembali ke menu. Key hanya
tampil tersamar `****` plus 4 karakter terakhir. `NO_COLOR=1` mematikan
warna, `SOSIAL_ASCII=1` memakai border ASCII. Perintah tanpa argumen dan
perintah `menu` juga membuka menu yang sama, perintah CLI lama tetap jalan.

Catatan Termux: dependency native instagrapi seperti `curl_cffi`,
`pydantic`, `Pillow`, dan `pycryptodomex` bisa lama dibangun di HP dan
tergantung arsitektur serta versi Python Termux. Installer memasang
`clang`, `rust`, `libffi`, `openssl`, `libjpeg-turbo`, dan `zlib` untuk itu.
Jalur Termux belum dites di HP asli, laporkan pesan error persis bila
`pip install` berhenti.

Pasang manual bila mau:

```bash
git clone https://github.com/clickmamaheti-prog/pr-worker.git
cd pr-worker
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
chmod +x run.sh
./run.sh selftest
```

Di Windows PowerShell, aktifkan venv dengan `.venv\Scripts\Activate.ps1`, perintah lain sama.

Tampilan responsive: menu di bawah 36 kolom satu kolom label dibungkus,
36 sampai 71 satu kolom box selebar terminal, 72 ke atas dua kolom box
maksimal 80. Panel run di bawah 64 kolom seperti Termux HP 40 sampai
60 kolom memakai panel bertumpuk, progress bar menyesuaikan sisa lebar,
teks panjang dibungkus di dalam border. Border solid nyambung penuh,
tidak patah patah, dan tidak pernah melebihi lebar terminal. Banner
menampilkan Pr.social Project Premium Script dan Created by: Vector.

## Siapkan API key

Buat key di halaman Developer pr.social, lalu simpan salah satu cara:

```bash
mkdir -p ~/.config/pr-social
printf '%s' 'prsa_xxx' > ~/.config/pr-social/api_key
chmod 600 ~/.config/pr-social/api_key
```

Atau pakai env:

```bash
export PR_API_KEY='prsa_xxx'
```

## UI terminal premium

Tampilan run memakai panel border charcoal lime, panel status API dan fleet,
panel service aktif, progress bar batch nyata dengan persen elapsed dan ETA,
baris aktivitas order berikon di dalam panel batch, countdown jeda manusia,
dan panel statistik siklus. Progress update di tempat bila terminal mendukung,
fallback rapi tanpa warna bila output diarahkan ke file. Python stdlib saja,
tanpa dependency UI tambahan. Desain dirakit bersama Claude lewat Puter.

## Perintah

```bash
./run.sh health
./run.sh services
./run.sh accounts --platform instagram
./run.sh add instagram username_akun
./run.sh confirm
./run.sh limits
./run.sh login username_akun
./run.sh run --batch 20
./run.sh run --batch 5 --cycles 1 --dry-run
./run.sh traffic services
./run.sh traffic orders --limit 20
./run.sh selftest
```

Catatan penting:

- Akun Instagram yang masih kekait profil situs pr.social tidak bisa sekalian kekait API key. Situs membalas akun itu masuk daftar `on_site`.
- Akun Instagram baru wajib lolos ujian like pertama sebelum dapat follow dan like berikutnya.
- Worker menghormati `retry_after`, cooldown order kosong, dan jeda manusia antar aksi.
- Order yang gagal dieksekusi langsung dilepas lewat `/ignore`, tidak dibiarkan menggantung.
- Log kerja ada di `logs/pr-worker.jsonl`, tanpa API key dan tanpa password.

## Proxy Instagram

Bila sesi Instagram butuh proxy, isi env `IG_PROXY` atau flag `--proxy` saat login dan run. Jangan pakai proxy yang sama untuk banyak akun bila akunnya penting.
