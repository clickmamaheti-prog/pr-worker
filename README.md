# PR Worker Premium

Script terminal murni untuk PR.SOCIAL Worker API. Tanpa browser, tanpa Playwright, tanpa klik klik.

Alur resmi API:

1. Kaitkan akun fleet ke API key.
2. Ambil order dari API.
3. Eksekusi aksi memakai akun operator.
4. Report ke API.
5. Saldo masuk sesudah report diterima, khusus Instagram like dan follow dibayar sesudah aksi terlihat checker.

Eksekutor Instagram memakai fork instagrapi Reza dari GitHub, dipasang lewat `requirements.txt`. Sesi akun disimpan lokal di folder `sessions` dengan izin ketat. Password tidak disimpan. API key tidak pernah dicetak ke layar atau log.

## Pasang dari luar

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
