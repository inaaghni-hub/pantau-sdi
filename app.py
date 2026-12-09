#!/usr/bin/env python3
"""Pantau Artikel SDI — aplikasi web mandiri (Python murni, tanpa dependensi).

Satu folder berisi: app.py, seed.py, data.db (dibuat otomatis), start.sh.
Pindah mesin = salin folder ini, jalankan start.sh. Data ikut di data.db.

Fitur: login tim (kata sandi ter-hash), antrean tinjau per pemustaka
(Setujui / Tolak / kembalikan), daftar Siap Kirim, kelola akun (admin),
dan penyusun Paket Email dari template resmi layanan (menu Siap Kirim ->
Buat Paket Email): menghasilkan email siap salin per pemustaka mengikuti
format "Diseminasi Paket Informasi Terseleksi". Pengiriman bisa manual
(salin ke Gmail) atau langsung dari aplikasi lewat SMTP Gmail bila admin
mengisi Pengaturan Email (App Password) — selalu dipicu klik manusia dari
halaman paket, tidak pernah otomatis. Penilaian AI (opsional, DeepSeek
lewat API OpenAI-compatible): menilai relevansi tiap artikel di antrean
dan menyimpan skor + alasan; keputusan kirim tetap di tangan tim.
Metadata iPusnas diambil lewat API backend-nya (GET publik, tanpa perlu
masuk); OPAC masih lewat halaman katalog.
"""
import gzip
import base64
import codecs
import hashlib, hmac, html, json, os, re, secrets, smtplib, sqlite3, time
import urllib.error, urllib.request, zlib
from email.message import EmailMessage
from email.utils import formataddr
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, quote, unquote
from datetime import datetime, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "data.db")
PORT = int(os.environ.get("PANTAU_PORT", "8791"))
SESSION_DAYS = 7

# ---------- basis data ----------
def db():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    return c

def init_db():
    c = db()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS users(
      id INTEGER PRIMARY KEY, username TEXT UNIQUE, nama TEXT,
      pass TEXT, role TEXT DEFAULT 'tim', dibuat REAL);
    CREATE TABLE IF NOT EXISTS sessions(
      token TEXT PRIMARY KEY, user_id INTEGER, csrf TEXT, kedaluwarsa REAL);
    CREATE TABLE IF NOT EXISTS patrons(
      id TEXT PRIMARY KEY, nama TEXT, email TEXT, subjek TEXT, topik TEXT,
      bentuk TEXT, catatan TEXT);
    CREATE TABLE IF NOT EXISTS articles(
      id INTEGER PRIMARY KEY, patron_id TEXT, title TEXT, authors TEXT,
      venue TEXT, tanggal TEXT, doi TEXT, abstract TEXT, pdf_url TEXT,
      sumber TEXT, skor INTEGER, status TEXT DEFAULT 'menunggu',
      diubah_oleh TEXT, diubah_pada REAL);
    """)
    # Migrasi kolom kelola pemustaka (aman diulang): pantau = saklar pantauan
    # harian; queries/sejak dipakai jembatan sinkron ke profil sapuan.
    kolom = [r[1] for r in c.execute("PRAGMA table_info(patrons)")]
    for nama_kolom, ddl in (("pantau", "INTEGER DEFAULT 1"),
                            ("queries", "TEXT DEFAULT ''"),
                            ("sejak", "TEXT DEFAULT '2025-01-01'")):
        if nama_kolom not in kolom:
            c.execute(f"ALTER TABLE patrons ADD COLUMN {nama_kolom} {ddl}")
    kolom_a = [r[1] for r in c.execute("PRAGMA table_info(articles)")]
    if "kunci" not in kolom_a:
        c.execute("ALTER TABLE articles ADD COLUMN kunci TEXT DEFAULT ''")
    if "url" not in kolom_a:
        c.execute("ALTER TABLE articles ADD COLUMN url TEXT DEFAULT ''")
    if "ai_skor" not in kolom_a:
        c.execute("ALTER TABLE articles ADD COLUMN ai_skor INTEGER")
    if "ai_alasan" not in kolom_a:
        c.execute("ALTER TABLE articles ADD COLUMN ai_alasan TEXT DEFAULT ''")
    c.commit(); c.close()

# ---------- kata sandi & sesi ----------
def hash_pass(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 200_000)
    return salt + "$" + h.hex()

def cek_pass(pw, stored):
    try:
        salt, _ = stored.split("$", 1)
        return hmac.compare_digest(hash_pass(pw, salt), stored)
    except Exception:
        return False

def buat_sesi(uid):
    tok = secrets.token_urlsafe(32)
    c = db()
    c.execute("INSERT INTO sessions VALUES(?,?,?,?)",
              (tok, uid, secrets.token_urlsafe(16), time.time() + SESSION_DAYS * 86400))
    c.commit(); c.close()
    return tok

def sesi_user(handler):
    cookie = handler.headers.get("Cookie") or ""
    m = re.search(r"sdi_sesi=([A-Za-z0-9_\-]+)", cookie)
    if not m:
        return None, None
    c = db()
    row = c.execute("SELECT s.*, u.username, u.nama, u.role FROM sessions s "
                    "JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.kedaluwarsa>?",
                    (m.group(1), time.time())).fetchone()
    c.close()
    return (row, m.group(1)) if row else (None, None)

# ---------- tampilan ----------
CSS = """
:root{color-scheme:light}
*{box-sizing:border-box}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;
 background:#FFF8EC;color:#22312B;margin:0;font-size:16px;line-height:1.55;
 -webkit-font-smoothing:antialiased;text-rendering:optimizeLegibility}
header{position:sticky;top:0;z-index:10;background:rgba(255,248,236,.88);
 -webkit-backdrop-filter:blur(14px) saturate(160%);backdrop-filter:blur(14px) saturate(160%);
 color:#22312B;padding:11px 18px;display:flex;gap:10px 18px;align-items:center;flex-wrap:wrap;
 box-shadow:0 1px 0 rgba(199,178,120,.55),0 10px 28px rgba(34,49,43,.07)}
header .brand{font-size:16.5px;font-weight:700;letter-spacing:-.01em;margin-right:4px;color:#1F5C4D}
header nav{display:flex;gap:4px 16px;align-items:center;flex-wrap:wrap}
header span{color:#55645B;font-size:14px}
header a{color:#1F5C4D;text-decoration:none;font-weight:600;font-size:14.5px;padding:5px 2px;
 border-bottom:2px solid transparent;transition:border-color 150ms ease-out}
header a:hover{border-bottom-color:#FFD34D}
header a:active{opacity:.75}
main{max-width:960px;margin:0 auto;padding:24px 18px 48px}
h2{font-size:22px;line-height:1.25;letter-spacing:-.015em;font-weight:700;margin:6px 0 10px}
h3{font-size:16.5px;line-height:1.35;letter-spacing:-.01em;font-weight:650;margin:16px 0 6px}
h4{font-size:14.5px;font-weight:650;margin:12px 0 4px}
p{margin:6px 0}
.card{background:#fff;border:1px solid #E7DFCB;border-radius:14px;padding:18px 20px;margin:12px 0;
 content-visibility:auto;contain-intrinsic-size:auto 170px;
 box-shadow:0 1px 2px rgba(34,49,43,.05),0 10px 26px rgba(34,49,43,.05)}
.card a strong{font-size:17px;letter-spacing:-.01em}
button,.btn{display:inline-block;background:#1F5C4D;color:#fff;border:0;border-radius:9px;
 padding:8px 16px;min-height:37px;cursor:pointer;font-size:14.5px;font-weight:600;font-family:inherit;
 transition:transform 100ms ease-out,background 150ms ease-out}
button:hover,.btn:hover{background:#27755F}
button:active,.btn:active{transform:scale(.97)}
.btn.tolak{background:#B3261E}.btn.tolak:hover{background:#9C1F19}
.btn.netral{background:#6E7A72}.btn.netral:hover{background:#5D6961}
a{color:#1F5C4D;text-underline-offset:2px}
a:hover{text-decoration-thickness:2px}
:focus-visible{outline:2px solid #C79A12;outline-offset:2px;border-radius:4px}
input,select,textarea{padding:9px 11px;border:1px solid #B9C4BB;border-radius:9px;font-size:15px;
 font-family:inherit;width:100%;margin:4px 0 10px;background:#fff;color:#22312B;
 transition:border-color 150ms ease-out,box-shadow 150ms ease-out}
input:focus,select:focus,textarea:focus{outline:none;border-color:#1F5C4D;
 box-shadow:0 0 0 3px rgba(31,92,77,.18)}
label{font-size:13.5px;font-weight:600}
.kecil{font-size:12.5px;color:#55645B}
.zona-seret{border:2px dashed #B9C4BB;border-radius:12px;padding:12px 14px;transition:border-color 150ms ease-out,background 150ms ease-out}
.zona-seret.seret{border-color:#1F5C4D;background:#EFF6EC}
.badge{display:inline-block;background:#FFE9A8;color:#4A3A05;border-radius:999px;
 padding:2px 10px;font-size:12px;font-weight:600;margin-right:5px;white-space:nowrap}
table{width:100%;border-collapse:collapse;font-size:14.5px}
th{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:#55645B;font-weight:700}
td,th{padding:9px 8px;border-bottom:1px solid #EFE9D6;text-align:left;vertical-align:top}
tr:last-child td{border-bottom:0}
small{color:#55645B}
hr{border:0;border-top:1px solid #E7DFCB;margin:14px 0}
@media (max-width:640px){
 main{padding:16px 12px 40px}
 .card{padding:15px 16px;border-radius:12px}
 header{padding:10px 14px}
 table{display:block;overflow-x:auto}
}
@media (prefers-reduced-motion:reduce){
 *,*::before,*::after{transition:none!important;animation:none!important}
}
@media (prefers-reduced-transparency:reduce){
 header{background:#FFF8EC;-webkit-backdrop-filter:none;backdrop-filter:none}
}
@media (prefers-contrast:more){
 .card{border-color:#8B968C}
 .kecil,small,th{color:#33413A}
 input,select,textarea{border-color:#5D6961}
}
"""

def page(title, body, user=None):
    nav = ""
    if user:
        nav = (f"<nav><span>Halo, {html.escape(user['nama'])}</span>"
               f"<a href='/'>Pemustaka</a><a href='/siap-kirim'>Siap Kirim</a>"
               f"<a href='/klik'>Dasbor</a>"
               + ("<a href='/akun'>Akun Tim</a><a href='/pengaturan-email'>Pengaturan Email</a>" if user["role"] == "admin" else "")
               + "<a href='/ganti-sandi'>Ganti Sandi</a><a href='/keluar'>Keluar</a></nav>")
    return (f"<!doctype html><html lang='id'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{html.escape(title)} — Pantau SDI</title><style>{CSS}</style></head>"
            f"<body><header><strong class='brand'>Pantau Artikel SDI</strong>{nav}</header>"
            f"<main>{body}</main></body></html>")

def form_login(msg=""):
    return page("Masuk", f"""<div class='card' style='max-width:420px;margin:30px auto'>
    <h2>Masuk — Tim SDI</h2><p class='kecil'>{html.escape(msg)}</p>
    <form method='post' action='/masuk'><label>Nama pengguna</label>
    <input name='username' required autofocus><label>Kata sandi</label>
    <input name='password' type='password' required>
    <button style='width:100%'>Masuk</button></form></div>""")

def form_setup():
    return page("Penyiapan", """<div class='card' style='max-width:420px;margin:30px auto'>
    <h2>Buat Akun Admin Pertama</h2>
    <p class='kecil'>Belum ada akun di aplikasi ini. Buat akun admin; akun tim lain
    ditambahkan dari menu Akun Tim setelah masuk.</p>
    <form method='post' action='/setup'><label>Nama lengkap</label>
    <input name='nama' required><label>Nama pengguna</label>
    <input name='username' required><label>Kata sandi (min. 8 karakter)</label>
    <input name='password' type='password' minlength='8' required>
    <button style='width:100%'>Buat Akun Admin</button></form></div>""")

# ---------- konfigurasi layanan (sesuaikan dengan perpustakaan Anda) ----------
# Semua nilai di blok ini adalah nilai bawaan yang netral. Isi dengan data
# layanan Anda sendiri; tautan dan alamat email yang masih kosong tampil
# sebagai teks biasa (tanpa tautan) sampai diisi.
NAMA_LAYANAN = "Layanan SDI Perpustakaan"   # nama layanan; dipakai juga sebagai nama pengirim bawaan
NAMA_INSTANSI = "Perpustakaan"              # nama instansi; dipakai di badan dan kaki paket email
PENANDATANGAN_NAMA = "Nama Penandatangan"
PENANDATANGAN_JABATAN = "Pustakawan Ahli Pertama"
EMAIL_LAYANAN = ""                          # alamat email layanan; kosong bila belum diisi
TAUTAN_TANGGAPAN = ""                       # tautan formulir tanggapan pemustaka
TAUTAN_BERHENTI = ""                        # tautan berhenti langganan
TAUTAN_TANYA = ""                           # tautan layanan Tanya Pustakawan

# ---------- penilaian AI (DeepSeek, API OpenAI-compatible) ----------
# Kunci API TIDAK ditulis di sini — isi lewat halaman Pengaturan (admin),
# tersimpan di pengaturan.json (sudah masuk .gitignore). Nilai bawaan di
# bawah ini hanya alamat + model. Alternatif gratis: SandBase
# (alamat https://api.sandbase.ai/v1, model
# deepseek/deepseek-v4.1-flash:free); alternatif berbayar murah: DeepInfra
# (alamat + model bawaan di bawah ini).
AI_BASE_URL_BAWAAN = "https://api.deepinfra.com/v1/openai"
AI_MODEL_BAWAAN = "deepseek-ai/DeepSeek-V4.1-Flash-1017"

# ---------- metadata iPusnas (API backend, bukan halaman depan) ----------
# Halaman depan iPusnas dijaga Cloudflare sehingga tidak bisa diambil
# otomatis; API backend-nya melayani GET publik bila dikirimi Origin +
# Referer (tanpa perlu masuk/token). Balikan 403 bila header kurang.
IPUSNAS_API = ("https://backend-ipusnas.perpusnas.go.id/api/webhook/"
               "public-book-detail")

BULAN = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli",
         "Agustus", "September", "Oktober", "November", "Desember"]
SUMBER_BUKU = ("OAPEN", "OpenTextbookLibrary", "OpenLibrary")
SUMBER_LABEL = {"OpenAlex": "OpenAlex", "Crossref": "Crossref",
                "SemanticScholar": "Semantic Scholar", "DOAJ": "DOAJ",
                "PubMed": "PubMed", "OAPEN": "OAPEN",
                "OpenTextbookLibrary": "Open Textbook Library",
                "OpenLibrary": "Open Library"}


def tahun_dari(tgl):
    m = re.search(r"(19|20)\d{2}", tgl or "")
    return m.group(0) if m else ""


def penulis_bersih(s):
    return (s or "").strip("[]'").replace("', '", ", ")


def tautan_item(a):
    if a["pdf_url"] and not a["pdf_url"].startswith("/berkas/"):
        return a["pdf_url"]
    if a["doi"]:
        return "https://doi.org/" + a["doi"]
    if "url" in a.keys():
        return a["url"] or ""
    return ""


# ---------- pengiriman langsung lewat Gmail (SMTP) ----------
# Pengaturan pengirim disimpan di pengaturan.json di folder aplikasi.
# Berkas itu berisi App Password Gmail dalam teks biasa: JANGAN membagikan
# folder aplikasi kepada siapa pun. Pengiriman selalu dipicu klik manusia
# dari halaman paket; tidak ada pengiriman otomatis.
BERKAS_PENGATURAN = os.path.join(BASE, "pengaturan.json")


def muat_pengaturan():
    try:
        with open(BERKAS_PENGATURAN, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def simpan_pengaturan(d):
    with open(BERKAS_PENGATURAN, "w", encoding="utf-8") as f:
        json.dump(d, f)


def kirim_email(cfg, kepada, subjek, teks, isi_html):
    """Kirim satu email lewat SMTP Gmail. Kembalikan (ok, pesan)."""
    msg = EmailMessage()
    msg["From"] = formataddr((cfg.get("nama_pengirim") or "", cfg["email_pengirim"]))
    msg["To"] = kepada
    msg["Subject"] = subjek
    msg.set_content(teks)
    msg.add_alternative(isi_html, subtype="html")
    try:
        s = smtplib.SMTP("smtp.gmail.com", 587, timeout=30)
        s.starttls()
        s.login(cfg["email_pengirim"], cfg["smtp_pass"])
        s.send_message(msg)
        s.quit()
        return True, "Terkirim."
    except smtplib.SMTPAuthenticationError:
        return False, ("Gmail menolak nama pengguna / App Password (kode 535). "
                       "Periksa kembali App Password-nya; pastikan dibuat dari "
                       "akun pengirim dan Verifikasi 2 Langkah akun itu aktif.")
    except Exception as e:
        return False, f"Gagal mengirim: {type(e).__name__}: {e}"


def format_kunci(kunci_json):
    """Ubah JSON kata kunci yang cocok menjadi kalimat ringkas untuk kartu."""
    try:
        kc = json.loads(kunci_json or "{}")
    except Exception:
        return ""
    bagian = []
    for grup, label in (("kuat", "kuat"), ("umum", "umum"),
                        ("konteks", "konteks")):
        if kc.get(grup):
            bagian.append(f"{label}: " + ", ".join(kc[grup]))
    return " · ".join(bagian)


def istilah_dasar(entri):
    """'bibliometri (di judul)' -> 'bibliometri'."""
    return entri.replace(" (di judul)", "").replace(" (di abstrak)", "").strip()


def kunci_mengandung(kunci_json, istilah):
    """True bila istilah (tanpa keterangan letak) ada di salah satu grup."""
    try:
        kc = json.loads(kunci_json or "{}")
    except Exception:
        return False
    for grup in ("kuat", "umum", "konteks"):
        for entri in kc.get(grup) or []:
            if istilah_dasar(entri) == istilah:
                return True
    return False


def format_kunci_html(kunci_json, pid):
    """Seperti format_kunci, tapi tiap kata kunci adalah tautan filter."""
    try:
        kc = json.loads(kunci_json or "{}")
    except Exception:
        return ""
    bagian = []
    for grup in ("kuat", "umum", "konteks"):
        entri_list = kc.get(grup) or []
        if not entri_list:
            continue
        taut = []
        for entri in entri_list:
            istilah = istilah_dasar(entri)
            akhir = entri[len(istilah):]
            taut.append(f"<a href='/pemustaka/{pid}?kunci={quote(istilah)}'>"
                        f"{html.escape(istilah)}</a>{html.escape(akhir)}")
        bagian.append(f"{grup}: " + ", ".join(taut))
    return " · ".join(bagian)



def kumpulkan_kunci(arts):
    """Agregasi kata kunci dari kunci JSON banyak artikel.

    Kembalikan [(grup, istilah, jumlah_artikel)] terurut: grup
    kuat->umum->konteks, lalu jumlah menurun, lalu abjad. Sebuah istilah
    masuk ke grup terkuat tempat ia pernah muncul.
    """
    urutan = {"kuat": 0, "umum": 1, "konteks": 2}
    hitung = {}
    for a in arts:
        try:
            kc = json.loads(a["kunci"] or "{}")
        except Exception:
            continue
        terlihat = {}
        for grup in ("kuat", "umum", "konteks"):
            for entri in kc.get(grup) or []:
                ist = istilah_dasar(entri)
                if ist and (ist not in terlihat
                            or urutan[grup] < urutan[terlihat[ist]]):
                    terlihat[ist] = grup
        for ist, grup in terlihat.items():
            if ist in hitung:
                g0, n = hitung[ist]
                hitung[ist] = (g0 if urutan[g0] <= urutan[grup] else grup,
                               n + 1)
            else:
                hitung[ist] = (grup, 1)
    hasil = [(g, i, n) for i, (g, n) in hitung.items()]
    hasil.sort(key=lambda x: (urutan[x[0]], -x[2], x[1].lower()))
    return hasil


def kumpulan_kunci_html(pid, kump, dengan_jumlah=True):
    """Render kumpulan kata kunci sebagai tautan filter per grup."""
    bagian = []
    for grup in ("kuat", "umum", "konteks"):
        items = [(i, n) for g, i, n in kump if g == grup]
        if not items:
            continue
        taut = ", ".join(
            f"<a href='/pemustaka/{pid}?kunci={quote(i)}'>"
            f"{html.escape(i)}</a>" + (f" ({n})" if dengan_jumlah else "")
            for i, n in items)
        bagian.append(f"{grup}: {taut}")
    return " · ".join(bagian)


# ---------- entri manual: ambil metadata dari tautan ----------
_UA_SDI = {"User-Agent": "PantauSDI/1.1",
           "Accept": "text/html,application/json,*/*"}


_UA_BROWSER = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; "
                             "x64) AppleWebKit/537.36 (KHTML, like "
                             "Gecko) Chrome/126.0.0.0 Safari/537.36",
               "Accept": "text/html,application/xhtml+xml,*/*",
               "Accept-Language": "id-ID,id;q=0.9,en;q=0.8"}


def _ambil_url(url, batas=2_000_000, timeout=12, headers=None):
    req = urllib.request.Request(url, headers=headers or _UA_SDI)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return (r.headers.get_content_type(),
                r.read(batas).decode("utf-8", "replace"))


# ---------- penilaian AI (DeepSeek, API OpenAI-compatible) ----------
def _pos_json(url, payload, kunci, timeout=45):
    """POST JSON ke API OpenAI-compatible; kembalikan dict hasil."""
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={
        "Content-Type": "application/json",
        "Authorization": "Bearer " + kunci,
    }, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read(2_000_000).decode("utf-8", "replace"))


def nilai_relevansi_ai(cfg, topik, judul, abstrak, sumber=""):
    """Nilai relevansi satu artikel dengan model AI (DeepSeek).

    Kembalikan (skor 0-100, alasan) atau (None, pesan_galat).
    Tidak pernah raise: kegagalan jaringan/API selalu jadi (None, pesan).
    AI hanya menilai; keputusan kirim tetap di tangan tim.
    """
    kunci = (cfg.get("ai_kunci") or "").strip()
    if not kunci:
        return None, "Kunci API AI belum diisi di Pengaturan."
    base = (cfg.get("ai_base_url") or AI_BASE_URL_BAWAAN).strip().rstrip("/")
    model = (cfg.get("ai_model") or AI_MODEL_BAWAAN).strip()
    if not model:
        return None, "Model AI belum diisi di Pengaturan."
    pesan = [
        {"role": "system", "content": (
            "Kamu penilai relevansi artikel untuk layanan SDI perpustakaan. "
            "Jawab HANYA dengan JSON seperti ini: "
            '{"relevan": true, "skor": 87, "alasan": "..."}. '
            "skor 0 = tidak relevan sama sekali, 100 = sangat relevan. "
            "alasan satu kalimat Bahasa Indonesia.")},
        {"role": "user", "content": (
            f"Topik pemustaka: {topik}\n"
            f"Judul: {judul}\n"
            f"Abstrak: {(abstrak or '')[:1200]}\n"
            f"Sumber: {sumber}")},
    ]
    try:
        hasil = _pos_json(base + "/chat/completions",
                          {"model": model, "messages": pesan,
                           "temperature": 0, "max_tokens": 250},
                          kunci, timeout=45)
        isi = hasil["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as e:
        try:
            detail = e.read(2000).decode("utf-8", "replace")
        except Exception:
            detail = ""
        return None, f"API AI menolak ({e.code}): {detail[:200]}".strip()
    except Exception as e:
        return None, f"AI gagal: {type(e).__name__}: {e}"
    try:
        teks = isi.strip()
        if teks.startswith("```"):
            teks = re.sub(r"^```(?:json)?\s*", "", teks)
            teks = re.sub(r"\s*```$", "", teks)
        mulai, akhir = teks.find("{"), teks.rfind("}")
        d = json.loads(teks[mulai:akhir + 1])
        skor = max(0, min(100, int(d["skor"])))
        return skor, str(d.get("alasan") or "").strip()
    except Exception:
        return None, "AI menjawab di luar format JSON yang diharapkan."


def tes_koneksi_ai(cfg):
    """Tes koneksi ke API AI dengan satu panggilan pendek.
    Kembalikan (True, pesan_ok) atau (False, pesan_galat)."""
    kunci = (cfg.get("ai_kunci") or "").strip()
    if not kunci:
        return False, "Kunci API AI belum diisi."
    base = (cfg.get("ai_base_url") or AI_BASE_URL_BAWAAN).strip().rstrip("/")
    model = (cfg.get("ai_model") or AI_MODEL_BAWAAN).strip()
    try:
        hasil = _pos_json(base + "/chat/completions",
                          {"model": model,
                           "messages": [{"role": "user",
                                         "content": "Jawab hanya: OK"}],
                           "temperature": 0, "max_tokens": 10},
                          kunci, timeout=30)
        isi = hasil["choices"][0]["message"]["content"].strip()
        return True, f"Koneksi AI berhasil (model {model}). Jawaban: {isi[:60]}"
    except urllib.error.HTTPError as e:
        try:
            detail = e.read(2000).decode("utf-8", "replace")
        except Exception:
            detail = ""
        return False, f"API AI menolak ({e.code}): {detail[:200]}".strip()
    except Exception as e:
        return False, f"AI gagal: {type(e).__name__}: {e}"


# ---------- metadata iPusnas (API backend) ----------
def _ipusnas_ekstrak(hasil, url):
    """iPusnas (SPA React): data buku dari API JSON publik.

    Endpoint backend melayani GET bila dikirimi Origin + Referer,
    jadi cukup urllib — tanpa perlu masuk/token. Balikan 403 bila
    header kurang.
    """
    m = re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-"
                  r"[0-9a-f]{12}", url, re.I)
    if not m:
        return hasil, ("Tautan iPusnas tidak memuat ID buku. Tempel tautan "
                       "halaman buku, mis. .../book/<id>. Lengkapi manual "
                       "di Langkah 2.")
    bid = m.group(0)
    api = IPUSNAS_API + "?book_id=" + bid
    hdr = {"User-Agent": _UA_BROWSER["User-Agent"],
           "Accept": "application/json",
           "Origin": "https://ipusnas.perpusnas.go.id",
           "Referer": "https://ipusnas.perpusnas.go.id/"}
    try:
        req = urllib.request.Request(api, headers=hdr)
        with urllib.request.urlopen(req, timeout=15) as r:
            d = json.loads(r.read(1_000_000).decode("utf-8", "replace"))
    except Exception as e:
        return hasil, ("iPusnas tidak bisa diambil otomatis "
                       f"({type(e).__name__}). Lengkapi manual di Langkah 2.")
    d = (d or {}).get("data") or {}
    if not d:
        return hasil, ("Buku iPusnas tidak ditemukan untuk ID itu. "
                       "Lengkapi manual di Langkah 2.")
    info = d.get("catalog_info") or {}
    hasil["title"] = d.get("book_title") or hasil["title"]
    hasil["authors"] = d.get("book_author") or hasil["authors"]
    hasil["venue"] = (info.get("organization_name") or "") \
        or (info.get("organization_group_name") or "")
    hasil["tanggal"] = str(d.get("publish_date") or "").strip()
    abstrak = _bersih_html(d.get("book_description") or "")
    hasil["abstract"] = abstrak
    isbn = d.get("book_isbn") or d.get("book_eisbn") or ""
    if isbn and not hasil["doi"] and not re.search(
            r"isbn", (hasil["url"] or "").lower()):
        hasil["abstract"] = (hasil["abstract"] + f" ISBN: {isbn}").strip()
    catatan = ("Metadata diambil dari iPusnas (API katalog). Periksa dan "
               "lengkapi bila perlu, lalu simpan.")
    if isbn:
        catatan += f" ISBN: {isbn}."
    if d.get("file_size_info"):
        catatan += f" Berkas {d['file_size_info']}."
    return hasil, catatan


def _semua_meta(teks):
    """Petakan semua tag <meta>: {nama: nilai} + daftar (nama, nilai)."""
    metas, daftar = {}, []
    for tag in re.findall(r"<meta[^>]*>", teks, re.I):
        nm = re.search(r"(?:name|property)\s*=\s*[\"']([^\"']+)[\"']",
                       tag, re.I)
        ct = re.search(r"content\s*=\s*[\"']([^\"']*)[\"']", tag, re.I)
        if nm and ct:
            kunci = nm.group(1).lower()
            nilai = html.unescape(ct.group(1)).strip()
            daftar.append((kunci, nilai))
            metas.setdefault(kunci, nilai)
    return metas, daftar


def _jsonld(teks):
    out = []
    for blok in re.findall(
            r"<script[^>]*application/ld\+json[^>]*>(.*?)</script>",
            teks, re.S | re.I):
        try:
            d = json.loads(blok)
        except Exception:
            continue
        if isinstance(d, dict) and "@graph" in d:
            out += d["@graph"]
        elif isinstance(d, list):
            out += d
        elif isinstance(d, dict):
            out.append(d)
    return [d for d in out if isinstance(d, dict)]


def _dari_crossref(doi):
    ct, teks = _ambil_url("https://api.crossref.org/works/"
                          + quote(doi, safe=""))
    d = json.loads(teks)["message"]
    dp = ((d.get("published") or d.get("issued") or {})
          .get("date-parts") or [[None]])[0]
    tanggal = ""
    if dp and dp[0]:
        tanggal = str(dp[0])
        if len(dp) > 1 and dp[1]:
            tanggal += f"-{int(dp[1]):02d}"
        if len(dp) > 2 and dp[2]:
            tanggal += f"-{int(dp[2]):02d}"
    pdf = ""
    for lk in d.get("link", []):
        if lk.get("content-type") == "application/pdf":
            pdf = lk.get("URL", "")
            break
    return {
        "title": (d.get("title") or [""])[0],
        "authors": "; ".join(
            (a.get("family", "") + ", " + a.get("given", "")).strip(", ")
            for a in d.get("author", [])),
        "venue": (d.get("container-title") or [""])[0],
        "tanggal": tanggal,
        "doi": d.get("DOI", doi),
        "abstract": re.sub(r"\s+", " ",
                           re.sub(r"<[^>]+>", " ",
                                  d.get("abstract") or "")).strip(),
        "pdf_url": pdf,
    }



def _bersih_html(frag):
    """Buang tag + rapikan spasi dari sepotong HTML."""
    t = re.sub(r"<[^>]+>", " ", frag or "")
    return re.sub(r"\s+", " ", html.unescape(t)).strip()


def _parse_label(teks):
    """Petakan label katalog -> nilai dari HTML server-render.

    Mendukung baris tabel (<tr><td>Label</td><td>nilai</td></tr>),
    pasangan <dt>/<dd>, dan item daftar "Label : nilai".
    """
    label = {}
    for baris in re.findall(r"<tr[^>]*>(.*?)</tr>", teks, re.S | re.I):
        sel = re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", baris, re.S | re.I)
        if len(sel) >= 2:
            k = _bersih_html(sel[0]).rstrip(":").strip().lower()
            v = _bersih_html(sel[1]).lstrip(":").strip()
            if k and v and len(k) <= 40:
                label.setdefault(k, v)
    for dt, dd in re.findall(r"<dt[^>]*>(.*?)</dt>\s*<dd[^>]*>(.*?)</dd>",
                             teks, re.S | re.I):
        k = _bersih_html(dt).rstrip(":").strip().lower()
        v = _bersih_html(dd).lstrip(":").strip()
        if k and v and len(k) <= 40:
            label.setdefault(k, v)
    for item in re.findall(r"<li[^>]*>(.*?)</li>", teks, re.S | re.I):
        t = _bersih_html(item)
        m = re.match(r"^([A-Za-z/ ]{3,40})\s*:\s*(.+)$", t)
        if m:
            label.setdefault(m.group(1).strip().lower(), m.group(2).strip())
    return label


def _ekstrak_perpusnas(hasil, url, host):
    """Cabang OPAC Perpusnas / iPusnas untuk ekstrak_metadata().

    iPusnas -> API JSON publik (urllib, tanpa masuk/token).
    OPAC    -> halaman katalog (masih dijaga Cloudflare — bila ditolak,
    tim melengkapi manual di Langkah 2).
    """
    if "ipusnas" in host:
        hasil["sumber"] = "iPusnas"
        return _ipusnas_ekstrak(hasil, url)
    hasil["sumber"] = "OPAC Perpusnas"
    nama = "OPAC Perpusnas"
    try:
        _ct, teks = _ambil_url(url, headers=_UA_BROWSER)
    except urllib.error.HTTPError as e:
        try:
            teks = e.read(2_000_000).decode("utf-8", "replace")
        except Exception:
            teks = ""
        if not teks:
            return hasil, (f"Halaman {nama} tidak bisa diambil dari "
                           "komputer ini (situs menjawab galat). "
                           "Silakan lengkapi metadata secara manual "
                           "di Langkah 2.")
    except Exception:
        return hasil, (f"Halaman {nama} tidak bisa diambil dari "
                       "komputer ini (jaringan/situs tidak menjawab). "
                       "Silakan lengkapi metadata secara manual di "
                       "Langkah 2.")
    if ("Attention Required" in teks or "Just a moment" in teks
            or "have been blocked" in teks):
        return hasil, (f"{nama} menolak pengambilan otomatis dari "
                       "komputer ini (perlindungan Cloudflare). Bila "
                       "aplikasi ini dibuka dari jaringan kantor, "
                       "biasanya tautan bisa diambil; untuk sekarang "
                       "silakan lengkapi manual di Langkah 2.")
    lab = _parse_label(teks)

    def ambil_label(*nama_label):
        for n in nama_label:
            if lab.get(n):
                return lab[n]
        return ""

    judul = ambil_label("judul", "judul katalog", "title")
    if judul:
        judul = judul.split(" / ")[0].strip()
    pengarang = ambil_label("pengarang", "penulis", "pengarang utama",
                            "author")
    penerbitan = ambil_label("penerbitan", "imprint", "penerbit")
    tahun = ambil_label("tahun terbit", "tahun", "terbit")
    if penerbitan:
        mt = re.search(r":\s*([^,;]+),?\s*((?:19|20)\d{2})", penerbitan)
        if mt:
            hasil["venue"] = mt.group(1).strip()
            tahun = tahun or mt.group(2)
        else:
            hasil["venue"] = penerbitan
            my = re.search(r"(19|20)\d{2}", penerbitan)
            if my:
                tahun = tahun or my.group(0)
    if ambil_label("penerbit") and not hasil["venue"]:
        hasil["venue"] = ambil_label("penerbit")
    hasil["title"] = judul
    hasil["authors"] = pengarang
    hasil["tanggal"] = tahun
    hasil["abstract"] = ambil_label("abstraksi", "abstrak", "uraian",
                                    "deskripsi", "catatan")
    if hasil["title"]:
        return hasil, (f"Metadata diambil dari {nama}. Periksa dan "
                       "lengkapi bila perlu, lalu simpan.")
    metas, _daftar = _semua_meta(teks)
    if metas.get("og:title"):
        hasil["title"] = metas["og:title"]
        return hasil, (f"Judul diambil dari halaman {nama}; data "
                       "lengkapnya tidak ikut terbaca (halaman berbasis "
                       "aplikasi). Lengkapi penulis/penerbit/tahun di "
                       "Langkah 2.")
    return hasil, (f"Halaman {nama} terbaca tetapi datanya tidak "
                   "ditemukan — halaman ini berbasis aplikasi sehingga "
                   "isi katalognya tidak terbaca dari luar. Silakan "
                   "lengkapi metadata secara manual di Langkah 2.")


def ekstrak_metadata(masukan):
    """Ambil metadata dari tautan/DOI. Kembalikan (dict, catatan).

    Tidak pernah melempar pengecualian: kegagalan apa pun menghasilkan
    dict kosong + catatan agar tim melengkapi secara manual.
    """
    hasil = {"title": "", "authors": "", "venue": "", "tanggal": "",
             "doi": "", "abstract": "", "pdf_url": "",
             "sumber": "Manual", "url": ""}
    mentah = (masukan or "").strip()
    if not mentah:
        return hasil, "Tempel dulu tautannya, lalu klik Ambil Metadata."
    mdoi = re.search(r"10\.\d{4,9}/[^\s\"\'<>]+", mentah)
    doi = mdoi.group(0).rstrip(").,;]") if mdoi else ""
    url = mentah if mentah.startswith("http") else ""
    if doi and not url:
        url = "https://doi.org/" + doi
    hasil["url"] = url or mentah
    if doi:
        try:
            hasil.update(_dari_crossref(doi))
            hasil["url"] = url
            hasil["sumber"] = "Manual"
            return hasil, "Metadata diambil dari Crossref. Periksa dan " \
                          "lengkapi bila perlu, lalu simpan."
        except Exception:
            hasil["doi"] = doi
    if not url:
        return hasil, "Masukan tidak terbaca sebagai tautan atau DOI."
    host_awal = urlparse(url).netloc.lower()
    if "perpusnas.go.id" in host_awal or "ipusnas.id" in host_awal:
        return _ekstrak_perpusnas(hasil, url, host_awal)
    try:
        ct, teks = _ambil_url(url)
    except Exception:
        return hasil, ("Halaman tidak bisa diambil otomatis (situs "
                       "menolak bot, lambat, atau tidak menjawab). "
                       "Silakan lengkapi metadata secara manual di "
                       "Langkah 2.")
    if ct == "application/pdf" or url.lower().split("?")[0].endswith(".pdf"):
        hasil["pdf_url"] = url
        hasil["title"] = unquote(
            url.rstrip("/").split("/")[-1]
            .replace(".pdf", "").replace("-", " ").replace("_", " ")).strip()
        return hasil, ("Tautan PDF terdeteksi: judul diusulkan dari "
                       "nama berkas. Lengkapi sisanya di Langkah 2.")
    metas, daftar = _semua_meta(teks)
    ld = _jsonld(teks)
    artikel_ld = {}
    for d in ld:
        if d.get("headline") or d.get("name"):
            artikel_ld = d
            break

    def ambil(*nama):
        for n in nama:
            if metas.get(n):
                return metas[n]
        return ""

    penulis = [v for k, v in daftar
               if k in ("citation_author", "dc.creator")]
    if not penulis and artikel_ld.get("author"):
        au = artikel_ld["author"]
        if isinstance(au, dict):
            au = [au]
        for a in au:
            if isinstance(a, dict) and a.get("name"):
                penulis.append(a["name"])
            elif isinstance(a, str):
                penulis.append(a)
    judul_ld = artikel_ld.get("headline") or artikel_ld.get("name") or ""
    mt = re.search(r"<title[^>]*>(.*?)</title>", teks, re.S | re.I)
    venue_ld = ""
    for kunci_ld in ("isPartOf", "publisher"):
        v = artikel_ld.get(kunci_ld)
        if isinstance(v, dict) and v.get("name"):
            venue_ld = v["name"]
            break
    hasil["title"] = (ambil("citation_title", "dc.title") or judul_ld
                      or ambil("og:title")
                      or (html.unescape(mt.group(1)).strip() if mt else ""))
    hasil["authors"] = "; ".join(dict.fromkeys(penulis))
    hasil["venue"] = (ambil("citation_journal_title",
                            "citation_conference_title", "dc.publisher")
                      or venue_ld or ambil("og:site_name"))
    hasil["tanggal"] = (ambil("citation_date",
                              "citation_publication_date", "dc.date")
                        or artikel_ld.get("datePublished", "")).replace("/", "-")
    hasil["doi"] = doi or ambil("citation_doi", "dc.identifier")
    hasil["abstract"] = (ambil("citation_abstract", "dc.description")
                         or artikel_ld.get("description", "")
                         or ambil("og:description"))
    hasil["pdf_url"] = ambil("citation_pdf_url")
    host = urlparse(url).netloc.replace("www.", "")
    hasil["sumber"] = "Manual"
    if hasil["title"]:
        return hasil, (f"Metadata diambil dari halaman {host}. Periksa "
                       "dan lengkapi bila perlu, lalu simpan.")
    return hasil, ("Halaman terbaca tetapi metadatanya tidak ditemukan. "
                   "Silakan lengkapi secara manual di Langkah 2.")



def parse_multipart(ct, body):
    """Pengurai multipart/form-data sederhana (stdlib saja).

    Kembalikan (fields, files) dengan files: nama -> (nama berkas,
    tipe konten, bytes).
    """
    m = re.search(r"boundary=([^;]+)", ct or "")
    if not m:
        return {}, {}
    batas = ("--" + m.group(1).strip().strip('"')).encode()
    fields, files = {}, {}
    for bagian in body.split(batas):
        if bagian.startswith(b"\r\n"):
            bagian = bagian[2:]
        if bagian.endswith(b"\r\n"):
            bagian = bagian[:-2]
        if not bagian or bagian == b"--":
            continue
        kepala, sep, isi = bagian.partition(b"\r\n\r\n")
        if not sep:
            continue
        disp = re.search(rb"Content-Disposition:[^\r\n]*", kepala, re.I)
        if not disp:
            continue
        nm = re.search(rb'name="([^"]+)"', disp.group(0))
        if not nm:
            continue
        nama = nm.group(1).decode("utf-8", "replace")
        fm = re.search(rb'filename="([^"]*)"', disp.group(0))
        if fm:
            cm = re.search(rb"Content-Type:\s*([^\r\n]+)", kepala, re.I)
            files[nama] = (fm.group(1).decode("utf-8", "replace"),
                           cm.group(1).decode().strip() if cm else "",
                           isi)
        else:
            fields[nama] = isi.decode("utf-8", "replace")
    return fields, files


def _pdf_unescape(b):
    """Uraikan isi string literal PDF (yang diapit kurung) menjadi teks."""
    out = bytearray()
    i = 0
    while i < len(b):
        c = b[i]
        if c == 0x5C and i + 1 < len(b):
            n = b[i + 1]
            if n == ord("n"):
                out.append(10); i += 2
            elif n == ord("r"):
                out.append(13); i += 2
            elif n == ord("t"):
                out.append(9); i += 2
            elif n in (ord("("), ord(")"), ord("\\")):
                out.append(n); i += 2
            elif 48 <= n <= 55:
                j, val, cnt = i + 1, 0, 0
                while j < len(b) and cnt < 3 and 48 <= b[j] <= 55:
                    val = val * 8 + (b[j] - 48)
                    j += 1; cnt += 1
                out.append(val & 0xFF); i = j
            else:
                out.append(n); i += 2
        else:
            out.append(c); i += 1
    mentah = bytes(out)
    if mentah.startswith(b"\xfe\xff"):
        return mentah[2:].decode("utf-16-be", "replace")
    try:
        return mentah.decode("utf-8")
    except Exception:
        return mentah.decode("latin-1", "replace")


def _semua_stream(data, maks=80):
    """Buka semua stream FlateDecode; kembalikan daftar bytes isinya."""
    out = []
    for m in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
        mentah = m.group(1).strip(b"\r\n")
        try:
            out.append(zlib.decompress(mentah))
        except Exception:
            continue
        if len(out) >= maks:
            break
    return out


def _teks_pdf_kasar(data, batas_teks=600_000):
    """Tarik teks kasar dari stream PDF (untuk mencari DOI tercetak).

    Kembalikan (versi renggang, versi rapat): DOI kadang terpotong di
    batas potongan teks, jadi pencarian dijalankan pada dua-duanya.
    """
    potongan, total = [], 0
    for isi in _semua_stream(data):
        for sm in re.finditer(rb"\((?:\\.|[^\\()])*\)", isi):
            potongan.append(_pdf_unescape(sm.group(0)[1:-1]))
            total += len(sm.group(0))
        if total > batas_teks:
            break
    return " ".join(potongan), "".join(potongan)


def _doi_valid(kandidat):
    """Saring kandidat DOI hasil regex agar potongan teks tidak lolos."""
    if not kandidat or "/" not in kandidat:
        return False
    suf = kandidat.split("/", 1)[1]
    return "." in suf and len(kandidat) >= 14


def _info_pdf(data, kunci):
    """Baca /Title atau /Author dari kamus Info PDF (kurung atau hex)."""
    m = re.search(rb"/" + kunci + rb"\s*\((?:\\.|[^\\()])*\)", data)
    if m:
        mentah = m.group(0)
        return _pdf_unescape(mentah[mentah.index(b"(") + 1:-1]).strip()
    m = re.search(rb"/" + kunci + rb"\s*<([0-9A-Fa-f\s]+)>", data)
    if m:
        try:
            return _pdf_unescape(bytes.fromhex(
                re.sub(rb"\s", b"", m.group(1)).decode())).strip()
        except Exception:
            return ""
    return ""


def _terima_crossref(doi):
    """Terima hasil Crossref hanya bila masuk akal sebagai artikel:
    harus bertajuk. DOI komponen suplemen/gambar/tabel (…/.s001,
    .g002, .t003) digantikan DOI artikel induknya bila terdaftar.
    Kembalikan (dict, doi) atau None."""
    try:
        cr = _dari_crossref(doi)
    except Exception:
        return None
    if not (cr.get("title") or "").strip():
        return None
    suf = doi.split("/", 1)[1] if "/" in doi else ""
    akhir = suf.rsplit(".", 1)[-1] if "." in suf else ""
    if re.fullmatch(r"[gst]\d{3}", akhir):
        induk = doi.rsplit(".", 1)[0]
        if _doi_valid(induk):
            try:
                cr_induk = _dari_crossref(induk)
            except Exception:
                cr_induk = None
            if cr_induk and (cr_induk.get("title") or "").strip():
                return cr_induk, induk
    return cr, doi


def _perkaya_crossref(doi):
    """Coba DOI ke Crossref; bila ditolak, pangkas segmen titik
    terakhir lalu coba lagi (teks PDF rapat sering menempelkan kata
    berikutnya pada DOI). Kembalikan (dict_crossref, doi) atau
    (None, "")."""
    kandidat = (doi or "").rstrip(").,;")
    for _ in range(12):
        if not _doi_valid(kandidat):
            return None, ""
        diterima = _terima_crossref(kandidat)
        if diterima:
            return diterima
        if "." not in kandidat.split("/", 1)[1]:
            return None, ""
        kandidat = kandidat.rsplit(".", 1)[0]
    return None, ""


def _cari_doi_dari_teks(data):
    """Kumpulkan kandidat DOI dari teks PDF dan validasi ke Crossref.

    Teks rapat merekatkan kata sesudah DOI dan teks renggang kadang
    memotong DOI di tengah kata, jadi semua kandidat dikumpulkan,
    diurutkan dari yang paling ringkas, dan dicoba satu per satu
    (dengan pemangkasan segmen) sampai Crossref menerima.
    Kembalikan (dict_crossref, doi) atau (None, "").
    """
    renggang, rapat = _teks_pdf_kasar(data)
    kandidat = []
    for teks in (rapat, renggang):
        for md in re.finditer(r"10\.\d{4,9}/[^\s\"\'<>\])]+", teks):
            k = md.group(0).rstrip(").,;")
            if _doi_valid(k) and k not in kandidat:
                kandidat.append(k)
    kandidat.sort(key=lambda k: (k.count("."), len(k)))
    sisa = 25
    for k in kandidat:
        while sisa > 0:
            sisa -= 1
            diterima = _terima_crossref(k)
            if diterima:
                return diterima
            if "." not in k.split("/", 1)[1]:
                break
            k = k.rsplit(".", 1)[0]
            if not _doi_valid(k):
                break
    return None, ""


def urai_ris(data):
    """Uraikan berkas RIS menjadi daftar dict metadata.

    Setiap rekod TY..ER menjadi satu dict berbentuk hasil ekstrak
    metadata. Berkas tak terbaca menghasilkan daftar kosong.
    """
    if data[:2] in (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE):
        teks = data.decode("utf-16", "replace")
    else:
        try:
            teks = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            teks = data.decode("latin-1")
    rekod, cur = [], None
    for baris in teks.splitlines():
        m = re.match(r"^([A-Z][A-Z0-9])  - (.*)$", baris)
        if not m:
            continue
        tag, nilai = m.group(1), m.group(2).strip()
        if tag == "TY":
            cur = {"_tipe": nilai, "_penulis": []}
            rekod.append(cur)
        elif cur is None:
            continue
        elif tag == "ER":
            cur = None
        elif tag in ("AU", "A1"):
            if nilai:
                cur["_penulis"].append(nilai)
        elif tag not in cur:
            cur[tag] = nilai
    hasil = []
    for r in rekod:
        doi = re.sub(r"^https?://(dx\.)?doi\.org/", "",
                     (r.get("DO") or "").strip())
        tgl = (r.get("PY") or r.get("Y1") or r.get("DA") or "").strip()
        venue = (r.get("JO") or r.get("JF") or "").strip()
        if not venue:
            venue = (r.get("PB") or r.get("T2") or "").strip()
        hasil.append({
            "title": (r.get("TI") or r.get("T1") or "").strip(),
            "authors": "; ".join(r["_penulis"]),
            "venue": venue,
            "tanggal": tgl.replace("/", "-"),
            "doi": doi,
            "abstract": (r.get("AB") or r.get("N2") or "").strip(),
            "pdf_url": "",
            "sumber": "Manual",
            "url": (r.get("UR") or "").strip(),
        })
    return hasil


def ekstrak_pdf(data):
    """Metadata dari bytes PDF: Info -> XMP -> DOI tercetak -> Crossref.

    Tidak pernah melempar pengecualian.
    """
    hasil = {"title": "", "authors": "", "venue": "", "tanggal": "",
             "doi": "", "abstract": "", "pdf_url": "",
             "sumber": "Manual", "url": ""}
    doi_dari_xmp = False
    try:
        if not data or not data.startswith(b"%PDF"):
            return hasil, ("Berkas yang dijatuhkan bukan PDF. Seret "
                           "berkas PDF artikel/buku, atau tempel "
                           "tautannya.")
        xmp_teks = ""
        mx = re.search(rb"<x:xmpmeta.*?</x:xmpmeta>", data, re.S)
        if mx:
            xmp_teks = mx.group(0).decode("utf-8", "replace")
        else:
            for isi in _semua_stream(data):
                mx = re.search(rb"<x:xmpmeta.*?</x:xmpmeta>", isi, re.S)
                if mx:
                    xmp_teks = mx.group(0).decode("utf-8", "replace")
                    break
        if xmp_teks:
            x = xmp_teks
            mt = re.search(r"<dc:title>.*?<rdf:li[^>]*>([^<]+)</rdf:li>",
                           x, re.S)
            if mt:
                hasil["title"] = html.unescape(mt.group(1)).strip()
            mc = re.search(r"<dc:creator>(.*?)</dc:creator>", x, re.S)
            if mc:
                hasil["authors"] = "; ".join(
                    html.unescape(v).strip() for v in re.findall(
                        r"<rdf:li[^>]*>([^<]+)</rdf:li>", mc.group(1)))
            mv = re.search(r"<prism:publicationName[^>]*>([^<]+)</",
                           x)
            if mv:
                hasil["venue"] = html.unescape(mv.group(1)).strip()
            md = re.search(r"<prism:(?:coverDisplayDate|publicationDate)"
                           r"[^>]*>([^<]+)</", x)
            if md:
                hasil["tanggal"] = html.unescape(md.group(1)).strip()
            mi = re.search(r"10\.\d{4,9}/[^\s<\"']+", x)
            if mi and _doi_valid(mi.group(0).rstrip(").,;]")):
                hasil["doi"] = mi.group(0).rstrip(").,;]")
                doi_dari_xmp = True
        if not hasil["title"]:
            hasil["title"] = _info_pdf(data, b"Title")
        if (hasil["title"]
                and re.fullmatch(r"\S+ \d+\.\.\d+", hasil["title"])):
            hasil["title"] = ""
        if not hasil["authors"]:
            hasil["authors"] = _info_pdf(data, b"Author")
        if hasil["doi"]:
            cr, _doi_ok = _perkaya_crossref(hasil["doi"])
            if cr:
                for k in ("title", "authors", "venue", "tanggal",
                          "abstract"):
                    if cr.get(k):
                        hasil[k] = cr[k]
                hasil["doi"] = cr.get("doi", hasil["doi"])
                hasil["url"] = "https://doi.org/" + hasil["doi"]
                return hasil, ("Metadata diambil dari berkas PDF dan "
                               "diperkaya Crossref (DOI "
                               + hasil["doi"] + "). Periksa dan "
                               "lengkapi bila perlu, lalu simpan.")
            if not doi_dari_xmp:
                hasil["doi"] = ""
        if not hasil["doi"]:
            cr, doi_ketemu = _cari_doi_dari_teks(data)
            if cr:
                for k in ("title", "authors", "venue", "tanggal",
                          "abstract"):
                    if cr.get(k):
                        hasil[k] = cr[k]
                hasil["doi"] = cr.get("doi", doi_ketemu)
                hasil["url"] = "https://doi.org/" + hasil["doi"]
                return hasil, ("Metadata diambil dari berkas PDF dan "
                               "diperkaya Crossref (DOI "
                               + hasil["doi"] + "). Periksa dan "
                               "lengkapi bila perlu, lalu simpan.")
        if hasil["title"]:
            return hasil, ("Metadata diambil dari berkas PDF. Periksa "
                           "dan lengkapi bila perlu, lalu simpan.")
        return hasil, ("Berkas PDF terbaca, tetapi metadata dan DOI "
                       "tidak ditemukan di dalamnya. Silakan lengkapi "
                       "secara manual di Langkah 2.")
    except Exception:
        return hasil, ("Berkas PDF tidak bisa dibaca. Silakan lengkapi "
                       "metadata secara manual di Langkah 2.")


def simpan_berkas_pdf(nama_asli, data):
    """Simpan PDF unggahan ke folder berkas/; kembalikan path webnya."""
    folder = os.path.join(BASE, "berkas")
    os.makedirs(folder, exist_ok=True)
    bersih = re.sub(r"[^A-Za-z0-9._-]+", "-",
                    os.path.basename(nama_asli or "dokumen.pdf")
                    ).strip("-.") or "dokumen.pdf"
    if not bersih.lower().endswith(".pdf"):
        bersih += ".pdf"
    nama = (time.strftime("%Y%m%d") + "-" + secrets.token_hex(4)
            + "-" + bersih)
    with open(os.path.join(folder, nama), "wb") as fh:
        fh.write(data)
    return "/berkas/" + nama


def susun_paket(pat, items):
    """Kembalikan (subjek_email, html, teks) untuk paket seorang pemustaka."""
    cfg_trk = muat_tracking()
    now = time.localtime()
    edisi = f"{BULAN[now.tm_mon - 1]} {now.tm_year}"
    subjek_email = f"Layanan Diseminasi Paket Informasi Terseleksi: {edisi}"
    arts = [a for a in items if a["sumber"] not in SUMBER_BUKU]
    books = [a for a in items if a["sumber"] in SUMBER_BUKU]
    sumber = ", ".join(sorted({SUMBER_LABEL.get(a["sumber"], a["sumber"]) for a in items}))
    kata_kunci = pat["topik"] or pat["subjek"] or ""
    e = html.escape

    def blok_tautan(url, teks):
        return f"<a href='{e(url)}'>{e(teks)}</a>" if url else e(teks)

    h = [f"<h2>Diseminasi Paket Informasi Terseleksi</h2>",
         f"<h4>Subjek: {e(pat['subjek'] or '')}</h4>",
         f"<p>Hai <strong>{e(pat['nama'] or '')}</strong></p>",
         f"<p>Ini adalah layanan Diseminasi Informasi Terseleksi oleh "
         f"{e(NAMA_LAYANAN)}, {e(NAMA_INSTANSI)}.</p>",
         "<p><em>Kami meninjau daftar penerima layanan diseminasi informasi "
         "terseleksi setiap 3 bulan sejak paket informasi pertama dikirim. "
         "Jika sahabat dalam 3 bulan belum pernah memberi tanggapan maka "
         "tidak akan ada kiriman paket informasi terseleksi di bulan "
         "berikutnya. Apabila sahabat ingin tetap menjadi penerima layanan "
         "ini, silakan mengisi tanggapan "
         + blok_tautan(TAUTAN_TANGGAPAN, "di bawah ini") + ".</em></p>",
         "<h3>Kata Kunci</h3>",
         f"<p>Batasan pada penelusuran untuk diseminasi informasi terseleksi "
         f"bulan ini adalah <strong>{e(kata_kunci)}</strong>. Sumber "
         f"pencarian penelusuran yang kami gunakan adalah "
         f"<strong>{e(sumber)}</strong>.</p>"]
    t = ["Diseminasi Paket Informasi Terseleksi",
         f"Subjek: {pat['subjek'] or ''}", "",
         f"Hai {pat['nama'] or ''}", "",
         f"Ini adalah layanan Diseminasi Informasi Terseleksi oleh "
         f"{NAMA_LAYANAN}, {NAMA_INSTANSI}.", "",
         "Kami meninjau daftar penerima layanan diseminasi informasi "
         "terseleksi setiap 3 bulan sejak paket informasi pertama dikirim. "
         "Jika sahabat dalam 3 bulan belum pernah memberi tanggapan maka "
         "tidak akan ada kiriman paket informasi terseleksi di bulan "
         "berikutnya. Apabila sahabat ingin tetap menjadi penerima layanan "
         "ini, silakan mengisi tanggapan di bawah ini.", "",
         "Kata Kunci", "",
         f"Batasan pada penelusuran untuk diseminasi informasi terseleksi "
         f"bulan ini adalah {kata_kunci}. Sumber pencarian penelusuran yang "
         f"kami gunakan adalah {sumber}.", ""]

    def satu(a, judul_link):
        yr = tahun_dari(a["tanggal"])
        kepala = ", ".join(x for x in [yr, a["venue"] or ""] if x)
        link = tautan_paket(cfg_trk, a)
        hh = [f"<h4>{e(a['title'] or '')}</h4>",
              f"<p><strong>Oleh: {e(penulis_bersih(a['authors']))}</strong></p>",
              f"<p><strong>{e(kepala)}</strong></p>",
              f"<p>{e(a['abstract'] or '')}</p>"]
        tt = [a["title"] or "", f"Oleh: {penulis_bersih(a['authors'])}",
              kepala, "", a["abstract"] or ""]
        if link:
            hh.append(f"<p>{judul_link} <a href='{e(link)}'>{e(link)}</a></p>")
            tt.append(f"{judul_link}: {link}")
        tt.append("")
        return hh, tt

    if arts:
        h.append("<h3>Artikel Jurnal</h3>")
        t += ["Artikel Jurnal", ""]
        for a in arts:
            hh, tt = satu(a, "Tautan Fulltext")
            h += hh
            t += tt
    if books:
        h.append("<h3>Koleksi Buku</h3>")
        t += ["Koleksi Buku", ""]
        for a in books:
            hh, tt = satu(a, "Tautan Fulltext")
            h += hh
            t += tt

    h += ["<h3>Tanggapan</h3>",
          "<p><em>Berikan tanggapan sahabat agar kami bisa selalu memberi "
          "yang terbaik dalam menyajikan informasi terseleksi relevan yang "
          "dengan fokus atau minat sahabat.</em></p>",
          f"<h5>{blok_tautan(TAUTAN_TANGGAPAN, 'Masukan Tanggapan')}</h5>",
          f"<p>Demikian informasi terseleksi subjek {e(pat['subjek'] or '')} "
          "untuk edisi bulan ini, semoga bisa membantu Sahabat dalam "
          "menambah referensi untuk bahan bacaan.</p>",
          f"<p>Salam Literasi<br>{e(PENANDATANGAN_NAMA)}<br>"
          f"{e(PENANDATANGAN_JABATAN)}</p>",
          "<h3>Tanya Pustakawan</h3>",
          "<p>Apabila Sahabat ingin bertanya atau meminta bantuan kepada "
          "pustakawan terkait penelusuran data/informasi/literatur "
          "yang lebih kompleks, Sahabat dapat bertanya di layanan "
          f"{blok_tautan(TAUTAN_TANYA, 'Tanya Pustakawan')}.</p>",
          "<hr>",
          f"<p><small>Hak Cipta © 2020 {e(NAMA_INSTANSI)}, Seluruhnya "
          "dilindungi Hak Cipta.</small></p>",
          f"<p><small><strong>Alamat email Kami:</strong> "
          f"{e(EMAIL_LAYANAN)}</small></p>" if EMAIL_LAYANAN else "",
          "<p><small>Tidak ingin menerima kiriman Diseminasi Informasi ini "
          "lagi? anda dapat berhenti langganan "
          + blok_tautan(TAUTAN_BERHENTI, "disini") + ".</small></p>"]
    t += ["Tanggapan", "",
          "Berikan tanggapan sahabat agar kami bisa selalu memberi yang "
          "terbaik dalam menyajikan informasi terseleksi relevan yang "
          "dengan fokus atau minat sahabat.",
          "Masukan Tanggapan: " + (TAUTAN_TANGGAPAN or "(tautan belum diisi)"),
          "",
          f"Demikian informasi terseleksi subjek {pat['subjek'] or ''} "
          "untuk edisi bulan ini, semoga bisa membantu Sahabat dalam "
          "menambah referensi untuk bahan bacaan.", "",
          "Salam Literasi", PENANDATANGAN_NAMA, PENANDATANGAN_JABATAN, "",
          "Tanya Pustakawan", "",
          "Apabila Sahabat ingin bertanya atau meminta bantuan kepada "
          "pustakawan terkait penelusuran data/informasi/literatur "
          "yang lebih kompleks, Sahabat dapat bertanya di layanan Tanya "
          "Pustakawan" + (f": {TAUTAN_TANYA}" if TAUTAN_TANYA else "."),
          "", "---",
          f"Hak Cipta © 2020 {NAMA_INSTANSI}, Seluruhnya dilindungi "
          "Hak Cipta.",
          f"Alamat email Kami: {EMAIL_LAYANAN}" if EMAIL_LAYANAN else "",
          "Tidak ingin menerima kiriman Diseminasi Informasi ini lagi? "
          "anda dapat berhenti langganan"
          + (f" disini: {TAUTAN_BERHENTI}" if TAUTAN_BERHENTI else ".")]
    if cfg_trk:
        h.append("<p><small>Tautan artikel dalam email ini tercatat "
                 "secara otomatis untuk keperluan evaluasi "
                 "layanan.</small></p>")
        t += ["", "Tautan artikel dalam email ini tercatat secara "
              "otomatis untuk keperluan evaluasi layanan."]
    return subjek_email, "\n".join(h), "\n".join(t)


# ---------- pelacakan klik per artikel (Cloudflare Worker) ----------
# Konfigurasi di tracking.json di folder aplikasi:
# {"aktif": true, "base": "https://...workers.dev", "secret": "..."}
# Berkas dibuat lewat pasang-kunci-tracking; secret TIDAK pernah
# ditampilkan di halaman mana pun. Bila berkas tidak ada, aktif false,
# atau secret kosong: paket disusun seperti biasa tanpa pelacakan.
BERKAS_TRACKING = os.path.join(BASE, "tracking.json")


def muat_tracking():
    try:
        with open(BERKAS_TRACKING, encoding="utf-8-sig") as f:
            cfg = json.load(f)
    except Exception:
        return {}
    if not cfg.get("aktif") or not cfg.get("base") or not cfg.get("secret"):
        return {}
    return cfg


def _b64url(b):
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def tautan_tercatat(cfg, url_asli, patron_id, artikel_id):
    u = _b64url(url_asli.encode("utf-8"))
    pesan = f"{u}.{patron_id}.{artikel_id}".encode("utf-8")
    s = _b64url(hmac.new(cfg["secret"].encode("utf-8"), pesan,
                         hashlib.sha256).digest())
    return (f"{cfg['base'].rstrip('/')}/t?u={u}&p={patron_id}"
            f"&a={artikel_id}&s={s}")


def tautan_paket(cfg, a):
    """Tautan artikel untuk paket email; dibungkus pelacakan bila aktif."""
    link = tautan_item(a)
    if not cfg or not link or not link.startswith("http"):
        return link
    return tautan_tercatat(cfg, link, a["patron_id"], a["id"])


# ---------- handler ----------
class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def kirim(self, body, kode=200, headers=None):
        # gzip bila klien mendukung & isi cukup besar.
        b = body.encode()
        h = dict(headers or {})
        if len(b) > 1024 and "gzip" in (self.headers.get(
                "Accept-Encoding") or ""):
            b = gzip.compress(b, 6)
            h["Content-Encoding"] = "gzip"
            h["Vary"] = "Accept-Encoding"
        self.send_response(kode)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        for k, v in h.items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(b)

    def alih(self, ke, headers=None):
        h = {"Location": ke}
        h.update(headers or {})
        self.kirim("", 303, h)

    def form(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > 40_000_000:
            return {}
        mentah = self.rfile.read(n)
        if (self.headers.get("Content-Type") or "").startswith(
                "multipart/form-data"):
            f, files = parse_multipart(self.headers.get("Content-Type"),
                                       mentah)
            self._files = files
            return f
        return {k: v[0] for k, v in parse_qs(mentah.decode()).items()}

    def wajib_login(self):
        user, tok = sesi_user(self)
        if not user:
            self.alih("/masuk")
            return None, None
        return user, tok

    def cek_csrf(self, user, f):
        return hmac.compare_digest(f.get("csrf", ""), user["csrf"] or "")

    # ----- GET -----
    def do_GET(self):
        p = urlparse(self.path).path
        c = db(); n_user = c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]; c.close()
        if n_user == 0:
            return self.kirim(form_setup())
        if p == "/masuk":
            return self.kirim(form_login())
        if p == "/keluar":
            _, tok = sesi_user(self)
            if tok:
                c = db(); c.execute("DELETE FROM sessions WHERE token=?", (tok,)); c.commit(); c.close()
            return self.alih("/masuk", {"Set-Cookie": "sdi_sesi=; Max-Age=0; Path=/"})
        user, _ = self.wajib_login()
        if not user:
            return
        if p == "/":
            return self.kirim(self.daftar_pemustaka(user))
        if p == "/pemustaka-baru" and user["role"] == "admin":
            return self.kirim(self.pemustaka_baru(user))
        if p.startswith("/pemustaka/") and p.endswith("/tambah"):
            return self.kirim(self.tambah_manual(user, p.split("/")[2]))
        if p.startswith("/berkas/"):
            return self.sajikan_berkas(p.split("/")[2])
        if p.startswith("/pemustaka/"):
            kunci_f = parse_qs(urlparse(self.path).query).get("kunci", [""])[0]
            return self.kirim(self.rincian_pemustaka(user, p.split("/")[2],
                                                     kunci_f))
        if p == "/siap-kirim":
            return self.kirim(self.siap_kirim(user))
        if p == "/klik":
            return self.kirim(self.klik_artikel(user))
        if p.startswith("/paket/"):
            return self.kirim(self.paket_email(user, p.split("/")[2]))
        if p == "/akun" and user["role"] == "admin":
            return self.kirim(self.akun(user))
        if p == "/pengaturan-email" and user["role"] == "admin":
            return self.kirim(self.pengaturan_email(user))
        if p == "/ganti-sandi":
            return self.kirim(page("Ganti Sandi", f"""<div class='card' style='max-width:420px'>
            <h2>Ganti Kata Sandi</h2><form method='post' action='/ganti-sandi'>
            <input type='hidden' name='csrf' value='{user['csrf']}'>
            <label>Sandi baru (min. 8 karakter)</label>
            <input name='password' type='password' minlength='8' required>
            <button>Simpan</button></form></div>""", user))
        return self.kirim(page("Tidak ada", "<p>Halaman tidak ditemukan.</p>", user), 404)

    def daftar_pemustaka(self, user):
        c = db()
        rows = c.execute("""SELECT p.*, 
          SUM(a.status='menunggu') tunggu, SUM(a.status='disetujui') setuju,
          SUM(a.status='terkirim') kirim, COUNT(a.id) total
          FROM patrons p LEFT JOIN articles a ON a.patron_id=p.id
          GROUP BY p.id ORDER BY p.nama""").fetchall()
        kunci_per = {}
        for kr in c.execute("SELECT patron_id, kunci FROM articles "
                            "WHERE kunci IS NOT NULL AND kunci != ''"):
            kunci_per.setdefault(kr["patron_id"], []).append(kr)
        c.close()
        isi = f"<h2>Pemustaka SDI ({len(rows)})</h2>"
        if user["role"] == "admin":
            isi += ("<p><a class='btn' style='text-decoration:none' "
                    "href='/pemustaka-baru'>Tambah Pemustaka</a></p>")
        for r in rows:
            pantau = (r["pantau"] if "pantau" in r.keys() else 1)
            lencana = ("<span class='badge'>pantau aktif</span>" if pantau
                       else "<span class='badge' style='background:#ddd'>"
                            "pantauan nonaktif</span>")
            kump_r = kumpulkan_kunci(kunci_per.get(r["id"], []))
            kunci_baris = (
                f"<span class='kecil'>kata kunci: "
                f"{kumpulan_kunci_html(r['id'], kump_r, False)}</span><br>"
                if kump_r else "")
            isi += (f"<div class='card'><a href='/pemustaka/{r['id']}'><strong>{html.escape(r['nama'])}</strong></a>"
                    f" <span class='kecil'>{html.escape(r['subjek'] or '')} — {html.escape(r['topik'] or '')}</span><br>"
                    f"{kunci_baris}"
                    f"<span class='badge'>menunggu: {r['tunggu'] or 0}</span>"
                    f"<span class='badge'>disetujui: {r['setuju'] or 0}</span>"
                    f"<span class='badge'>terkirim: {r['kirim'] or 0}</span>"
                    f"{lencana}"
                    f"<span class='kecil'>bentuk: {html.escape(r['bentuk'] or '')}</span></div>")
        return page("Pemustaka", isi, user)

    def pemustaka_baru(self, user, pesan=""):
        isi = f"""<h2>Tambah Pemustaka</h2>
        <p class='kecil'>{html.escape(pesan)}</p>
        <div class='card'><form method='post' action='/pemustaka-baru'>
        <input type='hidden' name='csrf' value='{user['csrf']}'>
        <label>Nama lengkap *</label><input name='nama' required>
        <label>Email *</label><input name='email' type='email' required>
        <label>Subjek *</label><input name='subjek' required
          placeholder='mis. Ilmu Perpustakaan'>
        <label>Topik / uraian kebutuhan *</label>
        <textarea name='topik' required rows='3' style='width:100%;box-sizing:border-box;padding:8px;border:1px solid #bbb;border-radius:6px;font-size:14px'
          placeholder='Tulis kebutuhan informasinya selengkap mungkin'></textarea>
        <label>Bentuk yang diminta *</label>
        <label style='font-weight:400'><input type='checkbox' name='bentuk_artikel' value='1' style='width:auto' checked> Artikel Jurnal</label>
        <label style='font-weight:400'><input type='checkbox' name='bentuk_buku' value='1' style='width:auto'> Buku</label>
        <label>Kata kunci penelusuran (satu per baris; boleh dikosongkan — Suroso akan melengkapinya)</label>
        <textarea name='queries' rows='3' style='width:100%;box-sizing:border-box;padding:8px;border:1px solid #bbb;border-radius:6px;font-size:14px'></textarea>
        <label>Pinjam data sejak (format 2025-01-01)</label>
        <input name='sejak' value='2025-01-01'>
        <label>Catatan</label><input name='catatan'>
        <button>Simpan Pemustaka</button></form>
        <p class='kecil'>Pemustaka baru langsung tampil di daftar dan ikut
        sapuan harian berikutnya (sinkronisasi profil berjalan tiap pagi
        sebelum sapuan). Riwayat dan artikel lamanya tidak terpengaruh.</p></div>"""
        return page("Tambah Pemustaka", isi, user)

    def rincian_pemustaka(self, user, pid, filter_kunci="", pesan=""):
        c = db()
        pat = c.execute("SELECT * FROM patrons WHERE id=?", (pid,)).fetchone()
        if not pat:
            c.close(); return page("Tidak ada", "<p>Pemustaka tidak ditemukan.</p>", user)
        arts = c.execute("SELECT * FROM articles WHERE patron_id=? "
                         "ORDER BY (status='menunggu') DESC, skor DESC", (pid,)).fetchall()
        c.close()
        total_arts = len(arts)
        if filter_kunci:
            arts = [a for a in arts
                    if kunci_mengandung(a["kunci"] if "kunci" in a.keys() else "",
                                        filter_kunci)]
        isi = (f"<h2>{html.escape(pat['nama'])}</h2><p class='kecil'>"
               f"{html.escape(pat['subjek'] or '')} — {html.escape(pat['topik'] or '')}<br>"
               f"Email: {html.escape(pat['email'] or '')} · Bentuk: {html.escape(pat['bentuk'] or '')}<br>"
               f"{html.escape(pat['catatan'] or '')}</p>")
        if pesan:
            isi += f"<div class='card'>{html.escape(pesan)}</div>"
        kump = kumpulkan_kunci(arts)
        if kump:
            isi += (f"<div class='card'><strong>Filter Kata Kunci</strong><br>"
                    f"<span class='kecil'>"
                    f"{kumpulan_kunci_html(pid, kump)}</span><br>"
                    f"<span class='kecil'>Klik kata kunci untuk menyaring "
                    f"hasil pantauan pemustaka ini.</span></div>")
        isi += (f"<p><a class='btn' style='text-decoration:none' "
                f"href='/pemustaka/{pid}/tambah'>Tambah Hasil Manual</a></p>")
        isi += (f"<p><form method='post' action='/pemustaka/{pid}/nilai-ai' style='display:inline'>"
                f"<input type='hidden' name='csrf' value='{user['csrf']}'>"
                f"<button>Nilai Semua yang Menunggu dengan AI</button></form>"
                f" <span class='kecil'>Menilai relevansi tiap artikel yang masih "
                f"menunggu; skor + alasan AI tampil di kartu. Keputusan kirim "
                f"tetap di tangan tim.</span></p>")
        if user["role"] == "admin":
            pantau = pat["pantau"] if "pantau" in pat.keys() else 1
            if pantau:
                isi += (f"<div class='card'><span class='badge'>pantau aktif</span> "
                        f"Pemustaka ini dicarikan bahan baru setiap pagi.<br><br>"
                        f"<form method='post' action='/pemustaka/{pid}/pantau' "
                        f"onsubmit=\"return confirm('Nonaktifkan pantauan untuk pemustaka ini? Riwayat artikelnya tetap tersimpan.')\">"
                        f"<input type='hidden' name='csrf' value='{user['csrf']}'>"
                        f"<input type='hidden' name='aksi' value='0'>"
                        f"<button class='btn tolak'>Nonaktifkan Pantauan</button></form></div>")
            else:
                isi += (f"<div class='card'><span class='badge' style='background:#ddd'>pantauan nonaktif</span> "
                        f"Pemustaka ini tidak dicarikan bahan baru; riwayatnya tetap tersimpan.<br><br>"
                        f"<form method='post' action='/pemustaka/{pid}/pantau'>"
                        f"<input type='hidden' name='csrf' value='{user['csrf']}'>"
                        f"<input type='hidden' name='aksi' value='1'>"
                        f"<button>Aktifkan Lagi</button></form></div>")
        if filter_kunci:
            isi += (f"<div class='card'>Menampilkan {len(arts)} dari {total_arts} "
                    f"hasil yang relevan dengan kata kunci "
                    f"<strong>{html.escape(filter_kunci)}</strong> — "
                    f"<a href='/pemustaka/{pid}'>tampilkan semua</a></div>")
        if not arts:
            isi += "<div class='card'>Belum ada artikel/buku untuk pemustaka ini.</div>"
        for a in arts:
            penulis = html.escape((a["authors"] or "").strip("[]'").replace("', '", "; "))
            doi = html.escape(a["doi"] or "")
            link = f"<a href='https://doi.org/{doi}' target='_blank'>{doi}</a>" if doi else "-"
            pdf = f" · <a href='{html.escape(a['pdf_url'])}' target='_blank'>PDF terbuka</a>" if a["pdf_url"] else ""
            tombol = ""
            if a["status"] == "menunggu":
                tombol = (f"<form method='post' action='/aksi' style='display:inline'>"
                          f"<input type='hidden' name='csrf' value='{user['csrf']}'>"
                          f"<input type='hidden' name='id' value='{a['id']}'>"
                          f"<button name='aksi' value='disetujui'>Setujui</button> "
                          f"<button class='btn tolak' name='aksi' value='ditolak'>Tolak</button> "
                          f"<button class='btn netral' name='aksi' value='nilai_ai'>Nilai AI</button></form>")
            else:
                tombol = (f"<span class='badge'>{a['status']}</span>"
                          f"<form method='post' action='/aksi' style='display:inline'>"
                          f"<input type='hidden' name='csrf' value='{user['csrf']}'>"
                          f"<input type='hidden' name='id' value='{a['id']}'>"
                          f"<button class='btn netral' name='aksi' value='menunggu'>Kembalikan</button></form>")
            skor_teks = ("entri manual" if (a["sumber"] or "") == "Manual"
                         else f"skor {a['skor']}")
            url_a = a["url"] if "url" in a.keys() else ""
            taut = (f" · <a href='{html.escape(url_a)}' target='_blank'>"
                    f"Halaman sumber</a>") if url_a else ""
            kunci_html_teks = format_kunci_html(
                a["kunci"] if "kunci" in a.keys() else "", pid)
            kunci_html = (f"<br><span class='kecil'>relevan dengan kata kunci: "
                          f"{kunci_html_teks}</span>") if kunci_html_teks else ""
            ai_skor = a["ai_skor"] if "ai_skor" in a.keys() else None
            ai_alasan = a["ai_alasan"] if "ai_alasan" in a.keys() else ""
            ai_html = ""
            if ai_skor is not None:
                ai_html = (f"<br><span class='kecil'>Skor AI: {ai_skor}/100"
                           f"{' — ' + html.escape(ai_alasan) if ai_alasan else ''}</span>")
            isi += (f"<div class='card'><strong>{html.escape(a['title'] or '')}</strong><br>"
                    f"<span class='kecil'>{penulis} · {html.escape(a['venue'] or '')} · {html.escape(a['tanggal'] or '')} · {skor_teks}</span><br>"
                    f"<span class='kecil'>DOI: {link}{pdf}{taut}</span>{kunci_html}{ai_html}"
                    f"<p class='kecil'>{html.escape((a['abstract'] or '')[:300])}</p>{tombol}</div>")
        return page(pat["nama"], isi, user)

    def tambah_manual(self, user, pid, meta=None, catatan=""):
        c = db()
        pat = c.execute("SELECT * FROM patrons WHERE id=?", (pid,)).fetchone()
        c.close()
        if not pat:
            return page("Tidak ada",
                        "<p>Pemustaka tidak ditemukan.</p>", user)
        m = meta or {}

        def v(k):
            return html.escape(m.get(k, "") or "", quote=True)

        isi = (f"<h2>Tambah Hasil Manual — {html.escape(pat['nama'])}</h2>"
               f"<p class='kecil'><a href='/pemustaka/{pid}'>&larr; "
               f"kembali ke profil pemustaka</a></p>")
        if catatan:
            isi += f"<div class='card'>{html.escape(catatan)}</div>"
        isi += f"""<div class='card'><h3>Langkah 1 — Tempel, Seret Tautan, atau Seret Berkas PDF / RIS</h3>
        <form method='post' action='/pemustaka/{pid}/ambil-metadata' enctype='multipart/form-data' id='form-ambil'>
        <input type='hidden' name='csrf' value='{user['csrf']}'>
        <div class='zona-seret' id='zona-seret'>
        <p style='margin:2px 0 6px'>Seret tautan artikel/buku dari tab lain
        atau berkas PDF / .ris dari komputermu ke kotak ini — metadata
        diambil otomatis. Berkas .ris (ekspor Zotero, EndNote, atau
        Mendeley) yang berisi banyak rekod akan langsung diimpor
        semuanya ke antrean tinjau. Bisa juga tempel tautan/DOI di
        kolom berikut atau pilih berkas PDF / .ris, lalu klik
        Ambil Metadata.</p>
        <input name='url' id='url-manual' placeholder='https://...'
          value='{v("url")}'>
        <input type='file' name='berkas_pdf' id='input-pdf' accept='application/pdf,.ris'>
        </div><br>
        <button>Ambil Metadata</button></form></div>
        <div class='card'><h3>Langkah 2 — Periksa &amp; Lengkapi Metadata</h3>
        <form method='post' action='/pemustaka/{pid}/tambah'>
        <input type='hidden' name='csrf' value='{user['csrf']}'>
        <label>Judul *</label><input name='title' required value='{v("title")}'>
        <label>Penulis (pisahkan dengan titik koma)</label>
        <input name='authors' value='{v("authors")}'>
        <label>Jurnal / penerbit</label><input name='venue' value='{v("venue")}'>
        <label>Tanggal / tahun terbit</label>
        <input name='tanggal' value='{v("tanggal")}' placeholder='mis. 2026 atau 2026-05-14'>
        <label>DOI (tanpa awalan https://doi.org/)</label>
        <input name='doi' value='{v("doi")}'>
        <label>Tautan halaman artikel</label><input name='url' value='{v("url")}'>
        <label>Tautan PDF (bila ada)</label><input name='pdf_url' value='{v("pdf_url")}'>
        <label>Sumber</label><input name='sumber' value='{v("sumber") or "Manual"}'>
        <label>Abstrak</label>
        <textarea name='abstract' rows='5'>{html.escape(m.get("abstract", "") or "")}</textarea>
        <button>Simpan ke Antrean Tinjau</button></form>
        <p class='kecil'>Hasil tersimpan berstatus <strong>menunggu</strong>
        di profil pemustaka ini — sama seperti hasil sapuan otomatis,
        jadi tetap ditinjau dulu sebelum disetujui.</p></div>"""
        isi += """<script>
var z = document.getElementById('zona-seret'),
    u = document.getElementById('url-manual');
['dragover', 'dragenter'].forEach(function(e){
  z.addEventListener(e, function(ev){ ev.preventDefault();
    z.classList.add('seret'); });
});
['dragleave', 'drop'].forEach(function(e){
  z.addEventListener(e, function(ev){ ev.preventDefault();
    z.classList.remove('seret'); });
});
z.addEventListener('drop', function(ev){
  var berkas = ev.dataTransfer.files;
  if (berkas && berkas.length){
    try { document.getElementById('input-pdf').files = berkas; }
    catch(e){}
    document.getElementById('form-ambil').submit();
    return;
  }
  var t = ev.dataTransfer.getData('text/uri-list')
       || ev.dataTransfer.getData('text/plain');
  if (t){ u.value = t.trim().split('\n')[0];
    document.getElementById('form-ambil').submit(); }
});
z.addEventListener('click', function(){ u.focus(); });
</script>"""
        return page("Tambah Hasil Manual", isi, user)

    def ambil_metadata(self, user, pid, f):
        c = db()
        ada = c.execute("SELECT id FROM patrons WHERE id=?",
                        (pid,)).fetchone()
        c.close()
        if not ada:
            return page("Tidak ada",
                        "<p>Pemustaka tidak ditemukan.</p>", user)
        berkas = getattr(self, "_files", {}).get("berkas_pdf")
        if berkas and berkas[2]:
            nama_asli, _tipe, data = berkas
            if nama_asli.lower().endswith(".ris") or (
                    not data.startswith(b"%PDF")
                    and re.search(rb"(?m)^TY  - ", data[:400])):
                daftar = urai_ris(data)
                if not daftar:
                    return self.tambah_manual(
                        user, pid, None,
                        "Berkas .ris tidak berisi rekod yang terbaca. "
                        "Pastikan berkasnya ekspor RIS (diawali baris "
                        "TY  - ).")
                if len(daftar) == 1:
                    return self.tambah_manual(
                        user, pid, daftar[0],
                        "Metadata dibaca dari berkas .ris. Periksa dan "
                        "lengkapi bila perlu, lalu simpan.")
                c = db()
                masuk = ganda = tanpa_judul = 0
                for m in daftar:
                    judul = m["title"].strip()
                    if not judul:
                        tanpa_judul += 1
                        continue
                    dup = None
                    if m["doi"]:
                        dup = c.execute(
                            "SELECT id FROM articles WHERE patron_id=? "
                            "AND doi=?", (pid, m["doi"])).fetchone()
                    if not dup:
                        dup = c.execute(
                            "SELECT id FROM articles WHERE patron_id=? "
                            "AND lower(title)=lower(?)",
                            (pid, judul)).fetchone()
                    if dup:
                        ganda += 1
                        continue
                    c.execute(
                        "INSERT INTO articles(patron_id,title,authors,"
                        "venue,tanggal,doi,abstract,pdf_url,sumber,skor,"
                        "status,diubah_oleh,diubah_pada,kunci,url) "
                        "VALUES(?,?,?,?,?,?,?,?,?,0,'menunggu',?,?,?,?)",
                        (pid, judul, m["authors"], m["venue"],
                         m["tanggal"], m["doi"], m["abstract"], "",
                         m["sumber"] or "Manual", user["username"],
                         time.time(), "", m["url"]))
                    masuk += 1
                c.commit(); c.close()
                ringkas = (f"<div class='card'><h3>Impor .ris Selesai</h3>"
                           f"<p><strong>{masuk}</strong> hasil ditambahkan "
                           f"ke antrean tinjau pemustaka ini."
                           + (f" {ganda} dilewati karena sudah ada "
                              f"(judul/DOI sama)." if ganda else "")
                           + (f" {tanpa_judul} dilewati karena tanpa "
                              f"judul." if tanpa_judul else "")
                           + f"</p><p><a href='/pemustaka/{pid}'>Ke profil "
                             f"pemustaka</a></p></div>")
                return page("Impor RIS", ringkas, user)
            meta, catatan = ekstrak_pdf(data)
            if data.startswith(b"%PDF"):
                meta["pdf_url"] = simpan_berkas_pdf(nama_asli, data)
                catatan += (" Berkas PDF-nya tersimpan di aplikasi dan "
                            "tautannya terisi otomatis di Langkah 2.")
            return self.tambah_manual(user, pid, meta, catatan)
        meta, catatan = ekstrak_metadata(f.get("url", ""))
        return self.tambah_manual(user, pid, meta, catatan)

    def simpan_manual(self, user, pid, f):
        judul = (f.get("title") or "").strip()
        if not judul:
            return self.kirim(self.tambah_manual(
                user, pid, dict(f), "Judul wajib diisi."))
        c = db()
        pat = c.execute("SELECT id FROM patrons WHERE id=?",
                        (pid,)).fetchone()
        if not pat:
            c.close()
            return page("Tidak ada",
                        "<p>Pemustaka tidak ditemukan.</p>", user)
        doi = re.sub(r"^https?://(dx\.)?doi\.org/", "",
                     (f.get("doi") or "").strip())
        duplikat = None
        if doi:
            duplikat = c.execute(
                "SELECT id FROM articles WHERE patron_id=? AND doi=?",
                (pid, doi)).fetchone()
        if not duplikat:
            duplikat = c.execute(
                "SELECT id FROM articles WHERE patron_id=? "
                "AND lower(title)=lower(?)", (pid, judul)).fetchone()
        if duplikat:
            c.close()
            return self.kirim(self.tambah_manual(
                user, pid, dict(f),
                "Hasil ini sepertinya sudah ada di antrean pemustaka ini "
                "(judul/DOI sama), jadi tidak disimpan ganda."))
        c.execute(
            "INSERT INTO articles(patron_id,title,authors,venue,tanggal,"
            "doi,abstract,pdf_url,sumber,skor,status,diubah_oleh,"
            "diubah_pada,kunci,url) VALUES(?,?,?,?,?,?,?,?,?,0,"
            "'menunggu',?,?,?,?)",
            (pid, judul, (f.get("authors") or "").strip(),
             (f.get("venue") or "").strip(),
             (f.get("tanggal") or "").strip(), doi,
             (f.get("abstract") or "").strip(),
             (f.get("pdf_url") or "").strip(),
             (f.get("sumber") or "").strip() or "Manual",
             user["username"], time.time(), "",
             (f.get("url") or "").strip()))
        c.commit(); c.close()
        return self.alih(f"/pemustaka/{pid}")

    def sajikan_berkas(self, nama):
        if not re.fullmatch(r"[A-Za-z0-9._-]+", nama or ""):
            return self.kirim(page("Tidak ada",
                                   "<p>Berkas tidak ditemukan.</p>"), 404)
        path = os.path.join(BASE, "berkas", nama)
        if not os.path.isfile(path):
            return self.kirim(page("Tidak ada",
                                   "<p>Berkas tidak ditemukan.</p>"), 404)
        with open(path, "rb") as fh:
            data = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", "application/pdf")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition",
                         "inline; filename=" + nama)
        self.end_headers()
        self.wfile.write(data)

    def klik_artikel(self, user):
        e = html.escape
        c = db()
        kolom = [r[1] for r in c.execute("PRAGMA table_info(patrons)")]
        ada_pantau = "pantau" in kolom
        nama_pat, subjek_pat, pat_subjek = {}, {}, {}
        for r in c.execute("SELECT * FROM patrons"):
            nama_pat[r["id"]] = r["nama"]
            s = (r["subjek"] or "").strip() or "Tanpa Subjek"
            subjek_pat[r["id"]] = s
            d = pat_subjek.setdefault(s, {"total": 0, "aktif": 0})
            d["total"] += 1
            if not ada_pantau or r["pantau"]:
                d["aktif"] += 1
        n_aktif = sum(d["aktif"] for d in pat_subjek.values())
        judul_art = {str(r["id"]): r["title"] for r in
                     c.execute("SELECT id, title FROM articles")}

        def tgl(v):
            try:
                return datetime.fromtimestamp(float(v)).strftime("%Y-%m-%d")
            except Exception:
                s = str(v or "")
                return s[:10] if len(s) >= 10 and s[4] == "-" else None

        paket, art_subjek = set(), {}
        for pid, dp in c.execute("SELECT patron_id, diubah_pada FROM "
                                 "articles WHERE status='terkirim'"):
            t = tgl(dp)
            if t:
                paket.add((pid, t))
            s = subjek_pat.get(pid, "Tanpa Subjek")
            art_subjek[s] = art_subjek.get(s, 0) + 1
        n_email = len(paket)
        paket_subjek = {}
        for pid, _t in paket:
            s = subjek_pat.get(pid, "Tanpa Subjek")
            paket_subjek[s] = paket_subjek.get(s, 0) + 1
        c.close()

        clicks, gagal_klik = None, False
        try:
            with open(BERKAS_TRACKING, encoding="utf-8-sig") as f:
                cfg = json.load(f)
        except Exception:
            cfg = {}
        if cfg.get("base") and cfg.get("secret"):
            jendela = int(time.time()) // 300
            req = urllib.request.Request(
                tautan_tercatat(cfg, "rekap", "rekap", jendela),
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; "
                         "Win64; x64) AppleWebKit/537.36 (KHTML, like "
                         "Gecko) Chrome/126.0 Safari/537.36"})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    clicks = json.loads(
                        r.read().decode("utf-8")).get("clicks", [])
            except Exception:
                gagal_klik = True
        else:
            gagal_klik = True
        sah, n_pindai, per_pat, per_art = [], 0, {}, {}
        if clicks is not None:
            sah = [k for k in clicks if not k.get("is_scanner")]
            n_pindai = len(clicks) - len(sah)
            for k in sah:
                p = per_pat.setdefault(k["patron"],
                                       {"art": set(), "n": 0, "akhir": ""})
                p["art"].add(str(k["article"]))
                p["n"] += 1
                if str(k["clicked_at"]) > p["akhir"]:
                    p["akhir"] = str(k["clicked_at"])
                a = per_art.setdefault(str(k["article"]),
                                       {"n": 0, "pat": set()})
                a["n"] += 1
                a["pat"].add(k["patron"])

        def wib(s):
            try:
                dt = datetime.strptime(str(s), "%Y-%m-%d %H:%M:%S")
                return (dt + timedelta(hours=7)).strftime("%d-%m-%Y %H:%M")
            except Exception:
                return str(s or "")

        def kartu_angka(label, nilai, ket=""):
            return (f"<div class='card' style='flex:1;min-width:180px'>"
                    f"<div style='font-size:2em;font-weight:bold'>{nilai}"
                    f"</div><div>{label}</div>"
                    + (f"<div class='kecil'>{ket}</div>" if ket else "")
                    + "</div>")

        klik_ket = ("pencatat belum terjangkau" if gagal_klik else
                    f"{len(sah)} klik tercatat"
                    + (f", {n_pindai} klik pemindai disisihkan"
                       if n_pindai else ""))
        h = ["<h2>Dasbor SDI</h2>",
             "<div style='display:flex;gap:12px;flex-wrap:wrap'>",
             kartu_angka("Email Terkirim", n_email,
                         "paket yang ditandai terkirim"),
             kartu_angka("Pemustaka Aktif Dipantau", n_aktif,
                         f"dari {len(nama_pat)} pemustaka terdaftar"),
             kartu_angka("Artikel Diklik",
                         "—" if gagal_klik else len(per_art), klik_ket),
             "</div>",
             "<p class='kecil'>Jumlah email dihitung dari kelompok artikel "
             "berstatus terkirim untuk pemustaka yang sama pada tanggal "
             "yang sama, karena satu paket ditandai terkirim bersamaan dan "
             "pengiriman manual lewat Gmail tidak tercatat otomatis di "
             "aplikasi. Klik tercatat hanya dari paket yang disusun sejak "
             "pelacakan diaktifkan (4 Desember 2026).</p>"]
        baris = ["<div class='card'><h3>Berdasarkan Subjek</h3><table "
                 "style='width:100%;border-collapse:collapse'>"
                 "<tr><th style='text-align:left'>Subjek</th>"
                 "<th>Pemustaka</th><th>Aktif Dipantau</th>"
                 "<th>Paket Terkirim</th><th>Artikel Terkirim</th></tr>"]
        for s in sorted(pat_subjek, key=lambda s: -pat_subjek[s]["total"]):
            d = pat_subjek[s]
            baris.append(
                f"<tr><td>{e(s)}</td>"
                f"<td style='text-align:center'>{d['total']}</td>"
                f"<td style='text-align:center'>{d['aktif']}</td>"
                f"<td style='text-align:center'>{paket_subjek.get(s, 0)}</td>"
                f"<td style='text-align:center'>{art_subjek.get(s, 0)}</td>"
                "</tr>")
        baris.append(
            f"<tr><td><strong>Total</strong></td>"
            f"<td style='text-align:center'><strong>{len(nama_pat)}</strong>"
            f"</td><td style='text-align:center'><strong>{n_aktif}</strong>"
            f"</td><td style='text-align:center'><strong>{n_email}</strong>"
            f"</td><td style='text-align:center'><strong>"
            f"{sum(art_subjek.values())}</strong></td></tr>")
        baris.append("</table></div>")
        h.append("".join(baris))
        if gagal_klik:
            h.append("<div class='card'><p>Rincian klik belum dapat "
                     "ditampilkan: pencatat klik belum terjangkau.</p></div>")
        elif not sah:
            h.append("<div class='card'><p>Belum ada klik tercatat.</p>"
                     "</div>")
        else:
            baris = ["<div class='card'><h3>Rincian Klik per Pemustaka</h3>"
                     "<table style='width:100%;border-collapse:collapse'>"
                     "<tr><th style='text-align:left'>Pemustaka</th>"
                     "<th>Artikel Terklik</th><th>Total Klik</th>"
                     "<th style='text-align:left'>Klik Terakhir (WIB)</th>"
                     "</tr>"]
            for pid, p in sorted(per_pat.items(), key=lambda kv: -kv[1]["n"]):
                baris.append(
                    f"<tr><td>{e(nama_pat.get(pid) or pid)}</td>"
                    f"<td style='text-align:center'>{len(p['art'])}</td>"
                    f"<td style='text-align:center'>{p['n']}</td>"
                    f"<td>{e(wib(p['akhir']))}</td></tr>")
            baris.append("</table></div>")
            h.append("".join(baris))
            baris = ["<div class='card'><h3>Artikel Paling Banyak Diklik"
                     "</h3><table "
                     "style='width:100%;border-collapse:collapse'>"
                     "<tr><th style='text-align:left'>Artikel</th>"
                     "<th>Pemustaka</th><th>Total Klik</th></tr>"]
            for aid, a in sorted(per_art.items(),
                                 key=lambda kv: -kv[1]["n"])[:20]:
                baris.append(
                    f"<tr><td>{e(judul_art.get(aid) or ('Artikel #' + aid))}"
                    f"</td><td style='text-align:center'>{len(a['pat'])}</td>"
                    f"<td style='text-align:center'>{a['n']}</td></tr>")
            baris.append("</table></div>")
            h.append("".join(baris))
        return page("Dasbor", "".join(h), user)

    def siap_kirim(self, user):
        c = db()
        rows = c.execute("""SELECT a.*, p.nama, p.email FROM articles a JOIN patrons p
          ON p.id=a.patron_id WHERE a.status IN ('disetujui','terkirim')
          ORDER BY p.nama, a.status DESC""").fetchall()
        c.close()
        isi = "<h2>Siap Kirim</h2><p class='kecil'>Artikel yang disetujui. Susun paket email dari template, kirim manual ke email pemustaka, lalu tandai terkirim.</p>"
        if not rows:
            isi += "<div class='card'>Belum ada artikel yang disetujui.</div>"
        sudah = set()
        for a in rows:
            if a["patron_id"] not in sudah:
                sudah.add(a["patron_id"])
                n_setuju = sum(1 for x in rows
                               if x["patron_id"] == a["patron_id"]
                               and x["status"] == "disetujui")
                if n_setuju:
                    isi += (f"<div class='card' style='background:#FFF3D6'>"
                            f"<strong>{html.escape(a['nama'])}</strong> — "
                            f"{n_setuju} item disetujui<br><br>"
                            f"<a class='btn' style='text-decoration:none' "
                            f"href='/paket/{a['patron_id']}'>Buat Paket Email</a></div>")
            tombol = ""
            if a["status"] == "disetujui":
                tombol = (f"<form method='post' action='/aksi'>"
                          f"<input type='hidden' name='csrf' value='{user['csrf']}'>"
                          f"<input type='hidden' name='id' value='{a['id']}'>"
                          f"<button name='aksi' value='terkirim'>Tandai Terkirim</button></form>")
            isi += (f"<div class='card'><strong>{html.escape(a['title'] or '')}</strong><br>"
                    f"<span class='kecil'>Untuk: {html.escape(a['nama'])} ({html.escape(a['email'] or '')}) · DOI: {html.escape(a['doi'] or '-')} · status: {a['status']}</span>{tombol}</div>")
        return page("Siap Kirim", isi, user)

    def paket_email(self, user, pid):
        c = db()
        pat = c.execute("SELECT * FROM patrons WHERE id=?", (pid,)).fetchone()
        if not pat:
            c.close()
            return page("Tidak ada", "<p>Pemustaka tidak ditemukan.</p>", user)
        items = c.execute("SELECT * FROM articles WHERE patron_id=? "
                          "AND status='disetujui' ORDER BY skor DESC",
                          (pid,)).fetchall()
        c.close()
        if not items:
            return page("Paket Email",
                        "<div class='card'>Belum ada artikel/buku berstatus "
                        "<strong>disetujui</strong> untuk pemustaka ini. "
                        "Setujui dulu dari antrean tinjau, lalu kembali ke "
                        "sini.</div>", user)
        subjek_email, isi_html, isi_teks = susun_paket(pat, items)
        # Gmail menolak URL tulis yang panjang (400 Bad Request), jadi badan
        # email hanya ikut di URL bila paketnya pendek (total URL <= 6000
        # karakter). Paket panjang: badan email disalin ke papan klip oleh
        # tombolnya (execCommand, jalan juga di halaman HTTP biasa) dan
        # pengguna menempelnya (Ctrl+V) di jendela Gmail yang terbuka.
        gmail_pendek = ("https://mail.google.com/mail/?view=cm&fs=1&to="
                        + quote(pat["email"] or "") + "&su="
                        + quote(subjek_email))
        gmail_isi = gmail_pendek + "&body=" + quote(isi_teks)
        gmail = gmail_isi if len(gmail_isi) <= 6000 else gmail_pendek
        cfg = muat_pengaturan()
        if cfg.get("email_pengirim") and cfg.get("smtp_pass"):
            blok_kirim = (
                f"<form method='post' action='/paket/{pid}/kirim' "
                f"onsubmit=\"return confirm('Kirim paket ini sekarang ke "
                f"{html.escape(pat['email'] or '')}?')\">"
                f"<input type='hidden' name='csrf' value='{user['csrf']}'>"
                f"<button style='background:#B3261E'>Kirim Email Ini "
                f"Sekarang</button></form>"
                f"<p class='kecil'>Mengirim langsung dari "
                f"{html.escape(cfg['email_pengirim'])}; item-item ini "
                f"otomatis tertandai terkirim setelahnya.</p>")
        elif user["role"] == "admin":
            blok_kirim = ("<p class='kecil'>Pengiriman langsung belum aktif: "
                          "isi dulu menu Pengaturan Email.</p>")
        else:
            blok_kirim = ("<p class='kecil'>Pengiriman langsung belum "
                          "diatur admin.</p>")
        isi = (f"<h2>Paket Email — {html.escape(pat['nama'])}</h2>"
               f"<div class='card'><span class='kecil'>Kepada: "
               f"{html.escape(pat['nama'])} ({html.escape(pat['email'] or '')})<br>"
               f"Subjek email: <strong>{html.escape(subjek_email)}</strong><br>"
               f"Isi: {len(items)} item yang disetujui.</span><br><br>"
               f"<button onclick='salinPaket()'>Salin Isi Email</button> "
               f"<button onclick='bukaGmail(this)' "
               f"data-gmail='{html.escape(gmail)}'>Buka di Gmail</button> "
               f"<a class='btn netral' style='text-decoration:none' "
               f"href='/siap-kirim'>Kembali ke Siap Kirim</a>"
               f"<p class='kecil'>Dua cara kirim: (1) klik <strong>Salin Isi "
               f"Email</strong>, buka Gmail, tulis email baru ke alamat "
               f"pemustaka, isi subjek di atas, lalu tempel (Ctrl+V) di "
               f"badan email — formatnya ikut terbawa. (2) klik <strong>Buka "
               f"di Gmail</strong>: untuk paket pendek isi email langsung "
               f"terisi; untuk paket panjang isi email tersalin otomatis — "
               f"setelah jendela Gmail terbuka, klik badan email lalu "
               f"tekan <strong>Ctrl+V</strong>, baru kirim.</p>{blok_kirim}</div>"
               f"<textarea id='paket-teks' style='position:absolute;"
               f"left:-9999px;top:0;width:10px;height:10px'>"
               f"{html.escape(isi_teks)}</textarea>"
               f"<div class='card' id='paket'>{isi_html}</div>"
               "<script>function salinPaket(){var el=document.getElementById"
               "('paket');var r=document.createRange();r.selectNode(el);"
               "var s=window.getSelection();s.removeAllRanges();s.addRange(r);"
               "try{document.execCommand('copy');alert('Isi email tersalin. "
               "Tempel (Ctrl+V) di jendela tulis Gmail.');}catch(e){"
               "alert('Penyalinan otomatis gagal; blok isi email lalu "
               "tekan Ctrl+C.');}s.removeAllRanges();}"
               "function bukaGmail(b){var ta=document.getElementById"
               "('paket-teks');ta.select();"
               "ta.setSelectionRange(0,ta.value.length);"
               "try{document.execCommand('copy');}catch(e){}"
               "if(window.getSelection){window.getSelection()"
               ".removeAllRanges();}"
               "window.open(b.getAttribute('data-gmail'),'_blank');}</script>")
        return page("Paket Email", isi, user)

    def kirim_paket(self, user, pid):
        c = db()
        pat = c.execute("SELECT * FROM patrons WHERE id=?", (pid,)).fetchone()
        if not pat:
            c.close()
            return page("Tidak ada", "<p>Pemustaka tidak ditemukan.</p>", user)
        items = c.execute("SELECT * FROM articles WHERE patron_id=? "
                          "AND status='disetujui' ORDER BY skor DESC",
                          (pid,)).fetchall()
        c.close()
        if not items:
            return page("Kirim Paket",
                        "<div class='card'>Tidak ada item berstatus "
                        "disetujui untuk dikirim.</div>", user)
        cfg = muat_pengaturan()
        if not (cfg.get("email_pengirim") and cfg.get("smtp_pass")):
            return page("Kirim Paket",
                        "<div class='card'>Pengiriman langsung belum diatur. "
                        "Admin perlu mengisi menu Pengaturan Email terlebih "
                        "dahulu.</div>", user)
        subjek_email, isi_html, isi_teks = susun_paket(pat, items)
        ok, pesan = kirim_email(cfg, pat["email"], subjek_email, isi_teks,
                                "<html><body>" + isi_html + "</body></html>")
        if not ok:
            return page("Kirim Paket",
                        f"<div class='card'><strong>Gagal mengirim.</strong>"
                        f"<br>{html.escape(pesan)}<br><br>"
                        f"<a class='btn netral' style='text-decoration:none' "
                        f"href='/paket/{pid}'>Kembali ke Paket</a></div>", user)
        c = db()
        c.executemany("UPDATE articles SET status='terkirim', "
                      "diubah_oleh=?, diubah_pada=? WHERE id=?",
                      [(user["username"], time.time(), a["id"]) for a in items])
        c.commit(); c.close()
        return page("Kirim Paket",
                    f"<div class='card'><strong>Paket terkirim</strong> ke "
                    f"{html.escape(pat['nama'])} "
                    f"({html.escape(pat['email'] or '')}) — {len(items)} item "
                    f"kini berstatus terkirim.<br><br>"
                    f"<a class='btn' style='text-decoration:none' "
                    f"href='/siap-kirim'>Ke Siap Kirim</a></div>", user)

    def pengaturan_email(self, user, pesan=""):
        cfg = muat_pengaturan()
        tersimpan = "sudah tersimpan" if cfg.get("smtp_pass") else "belum diisi"
        ai_status = "sudah tersimpan" if cfg.get("ai_kunci") else "belum diisi"
        isi = f"""<h2>Pengaturan Email Pengirim</h2>
        <p class='kecil'>{html.escape(pesan)}</p>
        <div class='card'><form method='post' action='/pengaturan-email'>
        <input type='hidden' name='csrf' value='{user['csrf']}'>
        <label>Alamat Gmail pengirim</label>
        <input name='email_pengirim' type='email' required value='{html.escape(cfg.get('email_pengirim') or EMAIL_LAYANAN)}'>
        <label>Nama tampilan pengirim</label>
        <input name='nama_pengirim' value='{html.escape(cfg.get('nama_pengirim') or NAMA_LAYANAN)}'>
        <label>App Password Gmail (16 huruf, tanpa spasi) — status: {tersimpan}</label>
        <input name='smtp_pass' type='password' autocomplete='new-password' placeholder='kosongkan bila tidak diubah'>
        <button name='aksi' value='simpan'>Simpan Pengaturan</button></form>
        <p class='kecil'>App Password dibuat di akun Google pengirim: Verifikasi
        2 Langkah harus aktif, lalu buka myaccount.google.com/apppasswords.
        Sandi ini tersimpan di berkas pengaturan.json di folder aplikasi —
        jangan bagikan folder ini kepada siapa pun.</p></div>
        <div class='card'><h3>Kirim Email Uji</h3>
        <form method='post' action='/pengaturan-email'>
        <input type='hidden' name='csrf' value='{user['csrf']}'>
        <label>Alamat tujuan uji (mis. email pribadi Anda)</label>
        <input name='tujuan_uji' type='email' required>
        <button name='aksi' value='uji'>Kirim Email Uji</button></form></div>
        <div class='card'><h3>Penilaian AI (DeepSeek)</h3>
        <form method='post' action='/pengaturan-email'>
        <input type='hidden' name='csrf' value='{user['csrf']}'>
        <label>Alamat API (OpenAI-compatible)</label>
        <input name='ai_base_url' value='{html.escape(cfg.get('ai_base_url') or AI_BASE_URL_BAWAAN)}'>
        <label>Model</label>
        <input name='ai_model' value='{html.escape(cfg.get('ai_model') or AI_MODEL_BAWAAN)}'>
        <label>Kunci API — status: {ai_status}</label>
        <input name='ai_kunci' type='password' autocomplete='new-password' placeholder='kosongkan bila tidak diubah'>
        <button name='aksi' value='simpan_ai'>Simpan Pengaturan AI</button></form>
        <form method='post' action='/pengaturan-email'>
        <input type='hidden' name='csrf' value='{user['csrf']}'>
        <button name='aksi' value='uji_ai'>Tes Koneksi AI</button></form>
        <p class='kecil'>AI menilai relevansi tiap artikel di antrean (skor 0–100 +
        alasan satu kalimat) saat tim menekan "Nilai dengan AI". Keputusan kirim
        tetap di tangan tim. Kunci tersimpan di berkas pengaturan.json di folder
        aplikasi — jangan bagikan folder ini kepada siapa pun. Dua penyedia yang
        umum dipakai: DeepInfra (alamat dan model bawaan di atas; berbayar murah,
        sekitar Rp200 per seratus penilaian) dan SandBase (gratis; alamat
        https://api.sandbase.ai/v1, model deepseek/deepseek-v4.1-flash:free).
        Tanpa kunci, tombol AI menampilkan pesan dan tidak memanggil apa pun.</p></div>"""
        return page("Pengaturan Email", isi, user)

    def akun(self, user):
        c = db()
        rows = c.execute("SELECT username, nama, role FROM users ORDER BY id").fetchall()
        c.close()
        isi = "<h2>Akun Tim</h2><table><tr><th>Pengguna</th><th>Nama</th><th>Peran</th></tr>"
        for r in rows:
            isi += f"<tr><td>{html.escape(r['username'])}</td><td>{html.escape(r['nama'])}</td><td>{r['role']}</td></tr>"
        isi += f"""</table><div class='card'><h3>Tambah Akun</h3>
        <form method='post' action='/akun'>
        <input type='hidden' name='csrf' value='{user['csrf']}'>
        <label>Nama lengkap</label><input name='nama' required>
        <label>Nama pengguna</label><input name='username' required>
        <label>Kata sandi awal (min. 8 karakter)</label><input name='password' type='password' minlength='8' required>
        <button>Tambah</button></form>
        <p class='kecil'>Sampaikan sandi awal secara langsung; pemilik akun bisa menggantinya lewat menu Ganti Sandi.</p></div>"""
        return page("Akun Tim", isi, user)

    # ----- POST -----
    def do_POST(self):
        p = urlparse(self.path).path
        f = self.form()
        c = db(); n_user = c.execute("SELECT COUNT(*) n FROM users").fetchone()["n"]
        if p == "/setup" and n_user == 0:
            if len(f.get("password", "")) < 8:
                c.close(); return self.kirim(form_setup())
            c.execute("INSERT INTO users(username,nama,pass,role,dibuat) VALUES(?,?,?,'admin',?)",
                      (f["username"].strip(), f["nama"].strip(), hash_pass(f["password"]), time.time()))
            uid = c.execute("SELECT last_insert_rowid() i").fetchone()["i"]
            c.commit(); c.close()
            tok = buat_sesi(uid)
            return self.alih("/", {"Set-Cookie": f"sdi_sesi={tok}; HttpOnly; SameSite=Lax; Path=/; Max-Age={SESSION_DAYS*86400}"})
        c.close()
        if p == "/masuk":
            c = db()
            u = c.execute("SELECT * FROM users WHERE username=?", (f.get("username", "").strip(),)).fetchone()
            c.close()
            if u and cek_pass(f.get("password", ""), u["pass"]):
                tok = buat_sesi(u["id"])
                return self.alih("/", {"Set-Cookie": f"sdi_sesi={tok}; HttpOnly; SameSite=Lax; Path=/; Max-Age={SESSION_DAYS*86400}"})
            time.sleep(1)
            return self.kirim(form_login("Nama pengguna atau kata sandi salah."))
        user, _ = self.wajib_login()
        if not user:
            return
        if not self.cek_csrf(user, f):
            return self.kirim(page("Ditolak", "<p>Sesi formulir tidak sah. Muat ulang halaman.</p>", user), 403)
        if p == "/aksi" and f.get("aksi") == "nilai_ai":
            c = db()
            a = c.execute("SELECT * FROM articles WHERE id=?", (int(f["id"]),)).fetchone()
            if not a:
                c.close()
                return self.alih("/")
            pat = c.execute("SELECT * FROM patrons WHERE id=?", (a["patron_id"],)).fetchone()
            cfg = muat_pengaturan()
            skor, alasan = nilai_relevansi_ai(
                cfg, (pat["topik"] or pat["subjek"]) if pat else "",
                a["title"] or "", a["abstract"] or "", a["sumber"] or "")
            if skor is not None:
                c.execute("UPDATE articles SET ai_skor=?, ai_alasan=? WHERE id=?",
                          (skor, alasan, a["id"]))
                c.commit()
                pesan = f"AI menilai '{(a['title'] or '')[:60]}': {skor}/100."
            else:
                pesan = f"Penilaian AI gagal: {alasan}"
            pid = a["patron_id"]
            c.close()
            return self.kirim(self.rincian_pemustaka(user, pid, "", pesan))
        if p == "/aksi" and f.get("aksi") in ("disetujui", "ditolak", "menunggu", "terkirim"):
            c = db()
            c.execute("UPDATE articles SET status=?, diubah_oleh=?, diubah_pada=? WHERE id=?",
                      (f["aksi"], user["username"], time.time(), int(f["id"])))
            c.commit()
            a = c.execute("SELECT patron_id FROM articles WHERE id=?", (int(f["id"]),)).fetchone()
            c.close()
            ref = self.headers.get("Referer") or "/"
            if "/siap-kirim" in ref:
                return self.alih("/siap-kirim")
            return self.alih(f"/pemustaka/{a['patron_id']}" if a else "/")
        if p == "/akun" and user["role"] == "admin":
            if len(f.get("password", "")) >= 8:
                c = db()
                try:
                    c.execute("INSERT INTO users(username,nama,pass,role,dibuat) VALUES(?,?,?,'tim',?)",
                              (f["username"].strip(), f["nama"].strip(), hash_pass(f["password"]), time.time()))
                    c.commit()
                except sqlite3.IntegrityError:
                    pass
                c.close()
            return self.alih("/akun")
        if p == "/ganti-sandi":
            if len(f.get("password", "")) >= 8:
                c = db()
                c.execute("UPDATE users SET pass=? WHERE id=?", (hash_pass(f["password"]), user["user_id"]))
                c.commit(); c.close()
            return self.alih("/")
        if p == "/pengaturan-email" and user["role"] == "admin":
            cfg = muat_pengaturan()
            if f.get("aksi") == "simpan":
                cfg["email_pengirim"] = f.get("email_pengirim", "").strip()
                cfg["nama_pengirim"] = f.get("nama_pengirim", "").strip()
                if f.get("smtp_pass", "").strip():
                    cfg["smtp_pass"] = f["smtp_pass"].replace(" ", "")
                simpan_pengaturan(cfg)
                return self.kirim(self.pengaturan_email(user, "Pengaturan tersimpan."))
            if f.get("aksi") == "uji":
                if not (cfg.get("email_pengirim") and cfg.get("smtp_pass")):
                    return self.kirim(self.pengaturan_email(
                        user, "Isi dan simpan pengaturan dulu sebelum uji kirim."))
                tujuan = f.get("tujuan_uji", "").strip()
                ok, pesan = kirim_email(
                    cfg, tujuan, "Email Uji — Pantau SDI",
                    "Ini email uji dari aplikasi Pantau SDI. Bila email ini "
                    "sampai, jalur kirim langsung sudah bekerja.",
                    "<p>Ini email uji dari aplikasi <strong>Pantau SDI</"
                    "strong>. Bila email ini sampai, jalur kirim langsung "
                    "sudah bekerja.</p>")
                return self.kirim(self.pengaturan_email(
                    user, f"Email uji terkirim ke {tujuan}." if ok else pesan))
            if f.get("aksi") == "simpan_ai":
                cfg["ai_base_url"] = f.get("ai_base_url", "").strip() or AI_BASE_URL_BAWAAN
                cfg["ai_model"] = f.get("ai_model", "").strip() or AI_MODEL_BAWAAN
                if f.get("ai_kunci", "").strip():
                    cfg["ai_kunci"] = f["ai_kunci"].strip()
                simpan_pengaturan(cfg)
                return self.kirim(self.pengaturan_email(user, "Pengaturan AI tersimpan."))
            if f.get("aksi") == "uji_ai":
                if not cfg.get("ai_kunci"):
                    return self.kirim(self.pengaturan_email(
                        user, "Isi dan simpan kunci API AI dulu sebelum tes koneksi."))
                ok, pesan = tes_koneksi_ai(cfg)
                return self.kirim(self.pengaturan_email(user, pesan))
            return self.alih("/pengaturan-email")
        if p.startswith("/paket/") and p.endswith("/kirim"):
            return self.kirim(self.kirim_paket(user, p.split("/")[2]))
        if p == "/pemustaka-baru" and user["role"] == "admin":
            nama = f.get("nama", "").strip()
            email = f.get("email", "").strip()
            subjek = f.get("subjek", "").strip()
            topik = f.get("topik", "").strip()
            bentuk = (["Artikel Jurnal"] if f.get("bentuk_artikel") else []) \
                + (["Buku"] if f.get("bentuk_buku") else [])
            if not (nama and "@" in email and subjek and topik and bentuk):
                return self.kirim(self.pemustaka_baru(
                    user, "Ada isian wajib yang kurang tepat: periksa nama, "
                          "email, subjek, topik, dan minimal satu bentuk."))
            slug = re.sub(r"[^a-z0-9]+", "-", nama.lower()).strip("-") or "pemustaka"
            c = db()
            dasar = slug
            n = 2
            while c.execute("SELECT 1 FROM patrons WHERE id=?", (slug,)).fetchone():
                slug = f"{dasar}-{n}"
                n += 1
            c.execute("INSERT INTO patrons(id,nama,email,subjek,topik,bentuk,"
                      "catatan,pantau,queries,sejak) VALUES(?,?,?,?,?,?,?,1,?,?)",
                      (slug, nama, email, subjek, topik, ", ".join(bentuk),
                       f.get("catatan", "").strip(),
                       f.get("queries", "").strip(),
                       f.get("sejak", "2025-01-01").strip() or "2025-01-01"))
            c.commit(); c.close()
            return self.alih(f"/pemustaka/{slug}")
        if p.startswith("/pemustaka/") and p.endswith("/ambil-metadata"):
            return self.kirim(self.ambil_metadata(user, p.split("/")[2], f))
        if p.startswith("/pemustaka/") and p.endswith("/tambah"):
            return self.kirim(self.simpan_manual(user, p.split("/")[2], f))
        if p.startswith("/pemustaka/") and p.endswith("/pantau") \
                and user["role"] == "admin":
            pid = p.split("/")[2]
            c = db()
            c.execute("UPDATE patrons SET pantau=? WHERE id=?",
                      (1 if f.get("aksi") == "1" else 0, pid))
            c.commit(); c.close()
            return self.alih(f"/pemustaka/{pid}")
        if p.startswith("/pemustaka/") and p.endswith("/nilai-ai"):
            pid = p.split("/")[2]
            cfg = muat_pengaturan()
            c = db()
            pat = c.execute("SELECT * FROM patrons WHERE id=?", (pid,)).fetchone()
            arts = c.execute("SELECT * FROM articles WHERE patron_id=? "
                             "AND status='menunggu'", (pid,)).fetchall()
            ok = 0
            galat = ""
            for a in arts:
                skor, alasan = nilai_relevansi_ai(
                    cfg, (pat["topik"] or pat["subjek"]) if pat else "",
                    a["title"] or "", a["abstract"] or "", a["sumber"] or "")
                if skor is not None:
                    c.execute("UPDATE articles SET ai_skor=?, ai_alasan=? WHERE id=?",
                              (skor, alasan, a["id"]))
                    ok += 1
                elif not galat:
                    galat = alasan
            c.commit(); c.close()
            if ok:
                pesan = f"AI menilai {ok} dari {len(arts)} artikel yang menunggu."
                if galat:
                    pesan += f" Sebagian gagal: {galat}"
            elif arts:
                pesan = f"Penilaian AI gagal: {galat or 'tidak ada artikel'}"
            else:
                pesan = "Tidak ada artikel yang menunggu untuk dinilai."
            return self.kirim(self.rincian_pemustaka(user, pid, "", pesan))
        return self.kirim(page("Tidak ada", "<p>Halaman tidak ditemukan.</p>", user), 404)

if __name__ == "__main__":
    init_db()
    print(f"Pantau SDI berjalan di port {PORT}, basis data: {DB}")
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
