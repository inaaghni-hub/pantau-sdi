#!/usr/bin/env python3
"""Isi basis data Pantau SDI dari profil-asli.json + hasil-asli-*.json.

Pemakaian: python3 seed.py <folder-data-sumber>
  python3 seed.py .      # memuat contoh-profil.json di folder ini (tanpa artikel)
  python3 seed.py data   # memuat profil + hasil-asli-*.json dari folder data/
Berkas profil yang dicari di folder sumber: profil-asli.json dulu, lalu
contoh-profil.json; bila tidak ada di folder sumber, dicari juga di
folder aplikasi (tempat contoh-profil.json berada). Aman diulang: pemustaka yang SUDAH ada tidak ditimpa
(aplikasi adalah sumber utama data pemustaka — tambah/nonaktif dari
aplikasi; perubahan mengalir ke profil sapuan lewat
scripts/sinkron_profil.py); pemustaka baru dari profil ditambahkan.
Artikel dilewati bila DOI yang sama sudah ada untuk pemustaka itu
(status tinjauan tidak ditimpa).
"""
import glob, json, os, re, sqlite3, sys

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "data.db")
SRC = sys.argv[1] if len(sys.argv) > 1 else "."

sys.path.insert(0, BASE)
from app import init_db  # noqa: E402

init_db()


def cari_profil(folder):
    """Cari berkas profil: profil-asli.json, lalu contoh-profil.json;
    di folder sumber dulu, lalu di folder aplikasi."""
    for f in (folder, BASE):
        for nama in ("profil-asli.json", "contoh-profil.json"):
            p = os.path.join(f, nama)
            if os.path.exists(p):
                return p
    return os.path.join(folder, "profil-asli.json")  # tak ada: galat baca yang jelas


profil = json.load(open(cari_profil(SRC), encoding="utf-8"))["profil"]
c = sqlite3.connect(DB)
for p in profil:
    c.execute("""INSERT OR IGNORE INTO patrons
                 (id,nama,email,subjek,topik,bentuk,catatan,pantau,queries,sejak)
                 VALUES(?,?,?,?,?,?,?,?,?,?)""",
              (p["id"], p.get("nama", ""), p.get("email", ""), p.get("subjek", ""),
               p.get("topik", ""), ", ".join(p.get("bentuk") or []),
               p.get("catatan", ""), 1 if p.get("pantau", True) else 0,
               "\n".join(p.get("queries") or []), p.get("since", "2025-01-01")))
n_art = 0
for berkas in sorted(glob.glob(os.path.join(SRC, "hasil-asli-*.json"))):
    m = re.match(r"hasil-asli-(.+)-\d{4}-\d{2}-\d{2}\.json$", os.path.basename(berkas))
    if not m:
        continue
    slug = m.group(1)
    for a in json.load(open(berkas, encoding="utf-8")):
        doi = (a.get("doi") or "").strip()
        if doi:
            ada = c.execute("SELECT 1 FROM articles WHERE patron_id=? AND doi=? AND doi<>''",
                            (slug, doi)).fetchone()
        else:
            # Tanpa DOI (kebanyakan buku): kunci alami judul + sumber.
            ada = c.execute("""SELECT 1 FROM articles WHERE patron_id=? AND doi=''
                               AND lower(title)=lower(?) AND sumber=?""",
                            (slug, a.get("title", ""), a.get("source", ""))).fetchone()
        if ada:
            continue
        pdf = a.get("pdf_url")
        c.execute("""INSERT INTO articles(patron_id,title,authors,venue,tanggal,doi,
                     abstract,pdf_url,sumber,skor,kunci) VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                  (slug, a.get("title", ""), str(a.get("authors", "")),
                   a.get("venue", ""), a.get("date", ""), doi, a.get("abstract", ""),
                   pdf if pdf and pdf != "None" else "", a.get("source", ""),
                   int(a.get("skor") or 0),
                   json.dumps(a.get("kunci_cocok") or {}, ensure_ascii=False)))
        n_art += 1
c.commit()
print("pemustaka:", c.execute("SELECT COUNT(*) FROM patrons").fetchone()[0])
print("artikel baru dimasukkan:", n_art)
print("total artikel:", c.execute("SELECT COUNT(*) FROM articles").fetchone()[0])
c.close()
