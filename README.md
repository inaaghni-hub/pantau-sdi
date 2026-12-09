# Pantau Artikel SDI

Aplikasi web untuk tim layanan SDI (*Selective Dissemination of Information*)
di perpustakaan: memantau artikel dan buku baru dari sumber terbuka, meninjau
hasilnya, lalu menyusun paket email untuk pemustaka.

## Cara kerja

1. **Sapuan** mencari artikel dan buku baru sesuai topik tiap pemustaka.
2. Hasilnya masuk **antrean tinjau** di aplikasi. Tidak ada yang terkirim
   otomatis — setiap item menunggu keputusan tim.
3. Tim meninjau (Setujui / Tolak), lalu menyusun **Paket Email** dari item
   yang disetujui.
4. Pengiriman manual (salin ke Gmail) atau langsung dari aplikasi lewat
   SMTP Gmail — selalu dipicu klik manusia dari halaman paket.

## Fitur

- Antrean tinjau per pemustaka (Setujui / Tolak / kembalikan)
- Daftar Siap Kirim dan penyusun Paket Email (format "Diseminasi Paket
  Informasi Terseleksi")
- Entri manual: tempel atau seret tautan/DOI, metadata terisi otomatis
  (Crossref; meta `citation_`/`DC`/`OG`/JSON-LD halaman; PDF dikenali),
  semua bisa diedit, anti-ganda judul/DOI
- Penyekstrak metadata OPAC untuk tautan katalog perpustakaan
  (halaman OPAC dijaga Cloudflare; bila ditolak, tim melengkapi manual)
- Metadata iPusnas otomatis lewat API backend (GET publik, tanpa perlu
  masuk akun — cukup tempel tautan bukunya)
- Filter kata kunci di profil pemustaka (klik kata kunci = saring antrean)
- Seret berkas PDF: metadata diekstrak, berkas tersimpan lokal di folder
  `berkas/`, tautan lokal tidak ikut paket email
- Impor `.ris` (Zotero/EndNote/Mendeley): satu catatan mengisi formulir,
  banyak catatan langsung masuk antrean tinjau
- Dasbor (`/klik`): email terkirim, pemustaka aktif dipantau, artikel diklik
- Pelacakan klik per artikel (opsional, via Cloudflare Worker + D1)
- Penilaian AI (opsional, DeepSeek): menilai relevansi tiap artikel di
  antrean (skor 0–100 + alasan satu kalimat); keputusan kirim tetap di
  tangan tim
- Kelola pemustaka dan akun tim (admin)

## Syarat

- Python 3.12+ saja — **tanpa pustaka tambahan** (stdlib + SQLite bawaan
  Python).

## Mulai cepat

```sh
./start.sh            # Linux/macOS — dengarkan port 8791
# Windows: klik dua kali start.bat
# Port lain: PANTAU_PORT=8899 ./start.sh
```

- Kunjungan pertama membuka halaman pembuatan akun admin. Setelah itu
  halaman penyiapan tertutup sendiri; akun tim lain ditambah admin dari
  menu **Akun Tim**.
- Isi data contoh (2 pemustaka fiktif):

```sh
python3 seed.py .     # memuat contoh-profil.json di folder ini
```

- Tambah pemustaka dari UI (menu Pemustaka) atau lewat berkas profil
  (lihat "Sapuan" di bawah).

## Sapuan

- `scripts/pantau_asli.py` membaca berkas profil (`data/profil-asli.json`,
  atau `contoh-profil.json` bila belum ada), menanyakan 8 sumber terbuka —
  OpenAlex, Crossref, Semantic Scholar, DOAJ, PubMed (artikel); OAPEN,
  Open Textbook Library, Open Library (buku) — dan menulis hasilnya ke
  `data/hasil-asli-<id>-<tanggal>.json`. Artikel dibatasi 8 dan buku 5
  per pemustaka; PDF hanya diunduh untuk artikel yang lolos (maks 2 per
  pemustaka), buku tidak pernah diunduh otomatis.
- `python3 seed.py data` memuat hasil sapuan itu ke aplikasi. Aman diulang:
  status tinjauan yang sudah diputuskan tidak ditimpa.
- Penjadwalan: cron (Linux/macOS), Task Scheduler (Windows), atau systemd
  timer — cukup jalankan sapuan lalu `seed.py` setiap pagi hari kerja.
- `scripts/jalankan-harian.py` adalah pelari harian versi pilot (tiga profil
  contoh bawaan di `scripts/pantau.py`) yang menulis digest Markdown ke
  `laporan/`; bukan jalur utama.
- `scripts/sinkron_profil.py --lokal dump.json` menyelaraskan profil sapuan
  dengan data pemustaka di aplikasi. Mode SSH tersedia bila aplikasi
  berjalan di mesin lain — isi konstanta `SSH_HOST`, `SSH_USER`, dan `PY_PC`
  di bagian atas berkas itu.

## Konfigurasi

- **Port:** variabel lingkungan `PANTAU_PORT` (bawaan 8791).
- **Identitas layanan:** ubah konstanta di bagian atas `app.py`
  (`NAMA_LAYANAN`, `NAMA_INSTANSI`, `PENANDATANGAN_NAMA`,
  `PENANDATANGAN_JABATAN`, `EMAIL_LAYANAN`, `TAUTAN_TANGGAPAN`,
  `TAUTAN_BERHENTI`, `TAUTAN_TANYA`). Nilai bawaannya netral — isi dengan
  data layanan Anda sendiri.
- **Pengaturan Email** (menu admin): alamat Gmail pengirim + App Password
  untuk pengiriman langsung dari aplikasi. Tanpa ini, paket disalin manual
  ke Gmail.
- **Pelacakan klik** (opsional): isi `tracking.json` di folder aplikasi
  dengan `{"aktif": true, "base": "https://<worker-anda>.workers.dev",
  "secret": "..."}`. Tanpa berkas ini, paket disusun seperti biasa tanpa
  pelacakan.

## Penilaian AI (DeepSeek, opsional)

AI membantu mengurutkan antrean: di profil pemustaka, tombol **Nilai Semua
yang Menunggu dengan AI** menilai relevansi tiap artikel yang masih menunggu
terhadap topik pemustaka itu, lalu menyimpan skor 0–100 dan alasan satu
kalimat di kartu artikel. Ada juga tombol **Nilai AI** per artikel. AI
hanya menilai — Setujui/Tolak dan pengiriman tetap diputuskan tim.

- **Pengaturan** (menu admin, halaman yang sama dengan Pengaturan Email):
  alamat API, model, dan kunci API. Nilai bawaan: alamat
  `https://api.deepinfra.com/v1/openai`, model
  `deepseek-ai/DeepSeek-V4.1-Flash-1017`. Tombol **Tes Koneksi AI**
  memeriksa kunci dan model dengan satu panggilan pendek.
- **Penyedia lain:** SandBase (gratis) — alamat `https://api.sandbase.ai/v1`,
  model `deepseek/deepseek-v4.1-flash:free`. Isi kedua kolom itu dan kunci
  SandBase Anda; alamat dan model lain yang kompatibel dengan API OpenAI
  juga bisa dipakai.
- **Biaya (DeepInfra):** sekitar Rp200 per seratus penilaian; SandBase
  gratis. Tanpa kunci, tombol AI menampilkan pesan dan tidak memanggil
  apa pun; bila API gagal (jaringan, kunci salah, batas laju), aplikasi
  tetap berjalan dan skor kata kunci lama tetap tampil.
- **Privasi:** kunci API tersimpan di `pengaturan.json` di folder aplikasi
  (sudah masuk `.gitignore`, tidak ikut ke repositori). Yang dikirim ke
  penyedia API hanya topik pemustaka, judul, dan abstrak artikel — data
  publik hasil sapuan, bukan data pribadi pemustaka.

## Metadata iPusnas (API backend)

Halaman depan iPusnas dijaga Cloudflare sehingga tidak bisa diambil
otomatis. Sebagai gantinya aplikasi memanggil API backend iPusnas
(`backend-ipusnas.perpusnas.go.id/api/webhook/public-book-detail`)
dengan GET biasa:

- **Tanpa masuk akun.** Cukup kirim `Origin` dan `Referer`
  `https://ipusnas.perpusnas.go.id` (seperti yang dikirim aplikasi web
  iPusnas sendiri) — endpoint ini melayani GET publik tanpa token.
  Tanpa kedua header itu, jawaban bisa 403.
- Tautan buku `ipusnas.perpusnas.go.id/book/<uuid>` yang ditempel di
  Tambah Hasil Manual terisi otomatis (judul, pengarang, penerbit,
  tahun terbit, deskripsi, ISBN).
- **OPAC** belum bisa lewat jalur ini: katalog OPAC (`opac.perpusnas.go.id`)
  dijaga Cloudflare dan ekspor MARC-nya (`KatalogExport.aspx`) pun
  demikian, sehingga tautan OPAC masih dilengkapi manual — atau lewat
  peramban persisten dengan `cf_clearance` (di luar aplikasi ini).

## Layanan otomatis (systemd user, Linux)

```sh
mkdir -p ~/.config/systemd/user
cp pantau-sdi.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now pantau-sdi
```

Sesuaikan `WorkingDirectory` di berkas unit dengan lokasi folder ini
(`%h` = folder home pengguna).

## Data dan privasi

- Semua data hanya tersimpan di `data.db` di folder aplikasi (akun,
  pemustaka, artikel, status tinjauan). Tidak ada yang diunggah ke mana pun.
- `pengaturan.json` (App Password Gmail, kunci API AI) dan `tracking.json`
  (secret pelacakan) juga hanya di folder ini — jangan bagikan folder
  aplikasi kepada siapa pun; keduanya sudah ada di `.gitignore`.
- PDF yang diseret tersimpan di folder `berkas/` dan hanya bisa dibuka
  setelah masuk.
- Pindah mesin: hentikan aplikasi, salin seluruh folder ini (termasuk
  `data.db`), jalankan lagi di mesin baru. Selesai — tidak ada data lain
  di luar folder ini.

## Lisensi

MIT — lihat berkas `LICENSE`.
