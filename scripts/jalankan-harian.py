#!/usr/bin/env python3
"""Jalankan pantauan harian SDI (layanan perpustakaan) — kerajaan + kesehatan.

Dipakai cron harian ~07:00 WIB. Alurnya:
1. Jalankan pantau.py untuk tiap profil aktif (default: kerajaan, kesehatan).
   Profil teknologi TIDAK ikut dulu: kata kuncinya di pilot condong ke
   AI-untuk-kesehatan dan perlu dipersempit per kebutuhan pemustaka.
2. Bandingkan hasilnya dengan data/seen.json (DOI/judul yang sudah pernah
   dilaporkan). Hanya temuan BARU yang masuk digest.
3. Tulis data/digest-YYYY-MM-DD.json + laporan/digest-YYYY-MM-DD.md.
   Kalau tidak ada temuan baru, digest tetap ditulis dengan keterangan
   "tidak ada temuan baru" supaya cron bisa DIAM (tidak melapor ke user).
4. Semua kandidat hari ini dicatat ke seen.json, jadi tidak dilaporkan ulang.

PENTING: skrip ini TIDAK mengirim apa pun ke pemustaka. Digest hanya untuk
ditinjau user dulu; pengiriman ke email pemustaka hanya setelah user
menyetujui tiap artikelnya.

Pemakaian:
  python3 jalankan-harian.py            # jalan penuh (butuh internet)
  python3 jalankan-harian.py --uji      # pakai hasil-<profil>-<hari ini>.json
                                        # yang sudah ada, tanpa ke internet
                                        # (untuk menguji logika dedup/digest)
Stdlib only.
"""
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
PROFIL_AKTIF = ["kerajaan", "kesehatan"]
SEEN_FILE = BASE / "data" / "seen.json"


def kunci(item):
    raw = (item.get("doi") or item.get("title", "")).strip().lower()
    raw = re.sub(r"^https?://(dx\.)?doi\.org/", "", raw)
    return raw.rstrip(".")  # '...1902.' dan '...1902' adalah DOI yang sama


def muat_seen():
    if not SEEN_FILE.exists():
        return {}
    try:
        return json.loads(SEEN_FILE.read_text())
    except Exception:
        return {}


def simpan_seen(seen):
    SEEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    SEEN_FILE.write_text(json.dumps(seen, ensure_ascii=False, indent=1))


def jalankan_profil(nama, uji=False):
    """Kembalikan daftar kandidat hari ini untuk satu profil."""
    hasil = BASE / "data" / f"hasil-{nama}-{date.today().isoformat()}.json"
    if uji:
        if not hasil.exists():
            print(f"[{nama}] --uji: berkas {hasil.name} tidak ada", file=sys.stderr)
            return None
    else:
        proc = subprocess.run(
            [sys.executable, str(BASE / "scripts" / "pantau.py"), nama],
            capture_output=True, text=True, timeout=900,
        )
        print(proc.stdout, end="")
        if proc.returncode != 0:
            print(f"[{nama}] pantau.py gagal:\n{proc.stderr}", file=sys.stderr)
            return None
        if not hasil.exists():
            print(f"[{nama}] berkas hasil tidak terbentuk", file=sys.stderr)
            return None
    try:
        return json.loads(hasil.read_text())
    except Exception as e:
        print(f"[{nama}] gagal membaca {hasil.name}: {e}", file=sys.stderr)
        return None


def tulis_digest(tanggal, baru_per_profil, gagal):
    """Tulis digest JSON + Markdown; kembalikan path Markdown."""
    data = {"tanggal": tanggal, "baru": baru_per_profil, "gagal": gagal}
    (BASE / "data").mkdir(parents=True, exist_ok=True)
    (BASE / "data" / f"digest-{tanggal}.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=1))

    baris = [f"# Digest pantauan artikel — {tanggal}", ""]
    total = sum(len(v) for v in baru_per_profil.values())
    if total == 0 and not gagal:
        baris.append("Tidak ada temuan baru hari ini.")
        baris.append("")
    for nama in PROFIL_AKTIF:
        items = baru_per_profil.get(nama, [])
        baris.append(f"## {nama.capitalize()} — {len(items)} baru")
        baris.append("")
        for it in items:
            penulis = ", ".join(it.get("authors") or []) or "-"
            abstrak = (it.get("abstract") or "").strip()
            ringkasan = (abstrak[:300] + "…") if len(abstrak) > 300 else abstrak
            baris.append(f"### {it.get('title', '-')}")
            baris.append("")
            baris.append(f"- Penulis: {penulis}")
            baris.append(f"- Jurnal: {it.get('venue') or '-'} ({it.get('date') or '-'})")
            baris.append(f"- DOI: {it.get('doi') or '-'}")
            baris.append(f"- Sudut: {it.get('sudut') or '-'} | skor {it.get('skor')}")
            if ringkasan:
                baris.append(f"- Ringkasan: {ringkasan}")
            baris.append(f"- PDF: {it.get('pdf_file') or '-'}")
            baris.append("")
    for nama in gagal:
        baris.append(f"## {nama.capitalize()} — GAGAL dijalankan, cek galat log")
        baris.append("")
    path = BASE / "laporan" / f"digest-{tanggal}.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(baris), encoding="utf-8")
    return path


def main():
    uji = "--uji" in sys.argv
    tanggal = date.today().isoformat()
    seen = muat_seen()
    baru_per_profil = {}
    gagal = []
    for nama in PROFIL_AKTIF:
        cands = jalankan_profil(nama, uji=uji)
        if cands is None:
            gagal.append(nama)
            baru_per_profil[nama] = []
            continue
        baru = [it for it in cands if kunci(it) not in seen]
        baru_per_profil[nama] = baru
        for it in cands:
            k = kunci(it)
            if k:
                seen[k] = {"title": it.get("title", ""), "doi": it.get("doi", ""),
                           "profil": nama, "tanggal": tanggal}
    simpan_seen(seen)
    path = tulis_digest(tanggal, baru_per_profil, gagal)
    total = sum(len(v) for v in baru_per_profil.values())
    print(f"[harian {tanggal}] temuan baru: {total} "
          f"({', '.join(f'{n}={len(v)}' for n, v in baru_per_profil.items())})"
          + (f"; gagal: {', '.join(gagal)}" if gagal else "")
          + f" -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
