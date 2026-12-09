#!/usr/bin/env python3
"""Sinkronkan data pemustaka dari aplikasi ke profil sapuan.

Aplikasi (data.db) adalah sumber utama data pemustaka: tambah pemustaka
dan nonaktifkan pantauan dilakukan dari aplikasi. Skrip ini menarik daftar
pemustaka dari basis data aplikasi, lalu menggabungkannya ke
data/profil-asli.json yang dibaca sapuan harian:

- id yang sudah ada: nama/email/subjek/topik/bentuk/pantau diperbarui dari
  aplikasi; kata kunci (strong/context/generic) dan exclude_title TIDAK
  disentuh. queries/sejak diperbarui bila di aplikasi terisi.
- id baru dari aplikasi: dibuatkan profil rangka (queries dari isian
  aplikasi bila ada) dan ditandai "perlu_kata_kunci": true sampai daftar
  kata kuncinya dilengkapi — sapuan melewatinya secara aman sebelum itu
  (skor selalu 0 tanpa kata kunci).

Pemakaian:
  python3 sinkron_profil.py --lokal dump.json   # dari berkas dump lokal (cara umum)
  python3 sinkron_profil.py                     # tarik dari mesin aplikasi lewat SSH
                                                # (butuh isi SSH_HOST/SSH_USER/PY_PC di bawah)
"""
import json, subprocess, sys
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
PROFIL = BASE / "data" / "profil-asli.json"

# --- Sinkron lewat SSH (opsional) ---
# Isi nilai-nilai ini bila aplikasi berjalan di mesin lain yang dijangkau
# lewat SSH; kosongkan bila hanya memakai mode --lokal.
SSH_HOST = ""   # contoh: "100.64.0.10" (alamat Tailscale/IP mesin aplikasi)
SSH_USER = ""   # contoh: "nama-pengguna"
# Perintah Python di mesin aplikasi (untuk menjalankan dump_pemustaka.py).
PY_PC = ""      # contoh Windows: r"C:\Users\nama-pengguna\AppData\Local\Programs\Python\Python313\python.exe"
# ProxyCommand SSH bila perlu (mis. Tailscale lewat proksi); kosong = langsung.
SSH_PROXY = ""  # contoh: "python3 ~/workspace/tailscale-ssh/connect.py %h %p"
SSH_KEY = str(Path.home() / ".ssh" / "id_ed25519")


def _ssh_dasar(perintah):
    """Bangun awalan perintah SSH/SCP dari konstanta di atas."""
    if not SSH_HOST or not SSH_USER:
        raise SystemExit("SSH belum dikonfigurasi: isi SSH_HOST dan SSH_USER di "
                         "bagian atas scripts/sinkron_profil.py, atau pakai "
                         "mode --lokal (python3 sinkron_profil.py --lokal dump.json).")
    args = [perintah]
    if SSH_PROXY:
        args += ["-o", f"ProxyCommand={SSH_PROXY}"]
    args += ["-o", "StrictHostKeyChecking=accept-new", "-i", SSH_KEY]
    return args


def _target_ssh():
    return f"{SSH_USER}@{SSH_HOST}"

DUMPER = '''
import json, os, sqlite3, sys
sys.stdout.reconfigure(encoding="utf-8")
BASE = os.path.dirname(os.path.abspath(__file__))
c = sqlite3.connect(os.path.join(BASE, "data.db"))
c.row_factory = sqlite3.Row
kolom = [r[1] for r in c.execute("PRAGMA table_info(patrons)")]
rows = []
for r in c.execute("SELECT * FROM patrons"):
    d = dict(r)
    if "pantau" not in kolom:
        d["pantau"] = 1
    if "queries" not in kolom:
        d["queries"] = ""
    if "sejak" not in kolom:
        d["sejak"] = "2025-01-01"
    rows.append(d)
print(json.dumps(rows, ensure_ascii=False))
'''


def tarik_dari_kantor():
    if not PY_PC:
        raise SystemExit("PY_PC belum dikonfigurasi: isi path Python di mesin aplikasi "
                         "di bagian atas scripts/sinkron_profil.py.")
    tmp = Path("/tmp/dump_pemustaka.py")
    tmp.write_text(DUMPER, encoding="utf-8")
    subprocess.run(_ssh_dasar("scp") + [str(tmp), f"{_target_ssh()}:pantau-sdi/dump_pemustaka.py"],
                   check=True, capture_output=True, timeout=120)
    r = subprocess.run(_ssh_dasar("ssh") + [f"{PY_PC} pantau-sdi\\dump_pemustaka.py"],
                       check=True, capture_output=True, timeout=120)
    return json.loads(r.stdout.decode("utf-8"))


def gabung(baris_db):
    # Klon baru: bila berkas profil belum ada, mulai dari daftar kosong
    # (berkas profil dibuat oleh sinkron ini; contoh-profil.json tetap utuh).
    if PROFIL.exists():
        data = json.loads(PROFIL.read_text(encoding="utf-8"))
    else:
        data = {"profil": []}
    profil = {p["id"]: p for p in data["profil"]}
    berubah, baru, perlu = 0, [], []
    for d in baris_db:
        pid = d["id"]
        bentuk = [b.strip() for b in (d.get("bentuk") or "").split(",") if b.strip()]
        queries_db = [q.strip() for q in (d.get("queries") or "").splitlines()
                      if q.strip()]
        if pid in profil:
            p = profil[pid]
            sesudah = dict(p)
            for k in ("nama", "email", "subjek", "topik"):
                sesudah[k] = d.get(k) or ""
            sesudah["bentuk"] = bentuk
            sesudah["pantau"] = bool(d.get("pantau", 1))
            if d.get("catatan"):
                sesudah["catatan"] = d["catatan"]
            if queries_db:
                sesudah["queries"] = queries_db
            # sejak: nilai bawaan migrasi di aplikasi adalah 2025-01-01;
            # jangan timpa tanggal kurasi di profil dengan nilai bawaan itu.
            if d.get("sejak") and (d["sejak"] != "2025-01-01"
                                   or p.get("since") == "2025-01-01"):
                sesudah["since"] = d["sejak"]
            if sesudah != p:
                profil[pid] = sesudah
                berubah += 1
        else:
            profil[pid] = {
                "id": pid, "nama": d.get("nama") or "",
                "email": d.get("email") or "", "subjek": d.get("subjek") or "",
                "topik": d.get("topik") or "", "bentuk": bentuk,
                "catatan": d.get("catatan") or "",
                "queries": queries_db, "since": d.get("sejak") or "2025-01-01",
                "strong": [], "context": [], "generic": [], "exclude_title": [],
                "pantau": bool(d.get("pantau", 1)),
            }
            baru.append(pid)
    for p in profil.values():
        if not p.get("queries") or not p.get("strong"):
            p["perlu_kata_kunci"] = True
            perlu.append(p["id"])
        else:
            p.pop("perlu_kata_kunci", None)
    data["profil"] = list(profil.values())
    PROFIL.parent.mkdir(parents=True, exist_ok=True)
    PROFIL.write_text(json.dumps(data, ensure_ascii=False, indent=1),
                      encoding="utf-8")
    print(f"sinkron: {len(baris_db)} pemustaka dari aplikasi; "
          f"{berubah} diperbarui; {len(baru)} baru: {baru or '-'}")
    print(f"perlu dilengkapi kata kunci: {perlu or '-'}")


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--lokal":
        gabung(json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")))
    else:
        gabung(tarik_dari_kantor())
