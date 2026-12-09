#!/usr/bin/env python3
"""Pantauan artikel ilmiah per profil — OpenAlex + Crossref + Semantic Scholar.

Pemakaian: python3 pantau.py <kerajaan|teknologi|kesehatan>
Hasil: data/hasil-<profil>-<tanggal-hari-ini>.json + ringkasan di stdout.
Stdlib only.
"""
import json, re, sys, time, urllib.parse, urllib.request
from datetime import date
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
UA = {"User-Agent": "PantauSDI/1.1"}

PROFILES = {
    "kerajaan": {
        "since": "2025-01-01",
        "queries": ["Majapahit", "Sriwijaya kerajaan", "sejarah kerajaan Indonesia",
                    "Hindu-Buddhist kingdoms Java history", "Singhasari Kediri kingdom",
                    "kerajaan Mataram kuno", "ancient kingdoms Indonesia history",
                    "Pajajaran kingdom history"],
        "strong": ["majapahit", "sriwijaya", "srivijaya", "singhasari", "singosari",
                   "kediri kingdom", "kahuripan", "pajajaran", "tarumanagara", "kalingga",
                   "mataram kuno", "ancient mataram", "syailendra", "sailendra",
                   "airlangga", "ken arok", "gajah mada", "hayam wuruk", "brawijaya",
                   "dharmasraya", "kerajaan hindu", "kerajaan budha", "kerajaan buddha",
                   "hindu-buddhist kingdom", "hindu buddhist kingdom", "javanese kingdom",
                   "kerajaan nusantara", "kerajaan melayu", "pagaruyung", "medang kingdom",
                   "kutai martadipura", "sanjaya dynasty", "isyana dynasty"],
        "context": ["indonesia", "jawa", "java", "nusantara", "hindu", "budha",
                    "buddha", "kuno", "ancient", "sumatra", "sumatera"],
        "generic": ["kerajaan", "kingdom"],
        "exclude_title": ["elementary school", "regional general hospital", "rumah sakit",
                          "special economic zone", "kawasan ekonomi khusus", "high school",
                          "vocational", "kindergarten"],
    },
    "teknologi": {
        "since": "2025-10-26",
        "queries": ["artificial intelligence", "kecerdasan buatan", "large language model",
                    "generative AI", "machine learning healthcare education"],
        "strong": ["artificial intelligence", "kecerdasan buatan", "machine learning",
                   "deep learning", "large language model", "generative ai",
                   "neural network", "chatbot", "natural language processing",
                   "computer vision", "transformer model", "llm"],
        "context": ["model", "data", "learning", "ai", "system", "application"],
        "generic": ["artificial intelligence", "machine learning"],
        "exclude_title": [],
    },
    "kesehatan": {
        "since": "2025-10-26",
        "queries": ["public health Indonesia", "kesehatan masyarakat", "stunting Indonesia",
                    "telemedicine", "maternal health Indonesia"],
        "strong": ["public health", "kesehatan masyarakat", "stunting", "telemedicine",
                   "telehealth", "maternal health", "kesehatan ibu", "immunization",
                   "imunisasi", "tuberculosis", "tuberkulosis", "mental health",
                   "kesehatan jiwa", "primary health care", "puskesmas"],
        "context": ["health", "kesehatan", "patient", "pasien", "community", "masyarakat"],
        "generic": ["health", "kesehatan"],
        "exclude_title": [],
    },
}


def fetch(url, timeout=25, retries=2):
    last = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except Exception as e:
            last = e
            if attempt < retries:
                time.sleep(6 * (attempt + 1))
    raise last


def reconstruct(inv):
    if not inv:
        return ""
    words = {}
    for w, poss in inv.items():
        for p in poss:
            words[p] = w
    return " ".join(words[i] for i in sorted(words))


def score(title, abstract, prof):
    t, a = (title or "").lower(), (abstract or "").lower()
    s = 0
    for term in prof["strong"]:
        if term in t:
            s += 5
        elif term in a:
            s += 2
    for g in prof["generic"]:
        if g in t and any(c in t for c in prof["context"]):
            s += 3
        if g in a and sum(1 for c in prof["context"] if c in a) >= 2:
            s += 1
    return s


def kata_cocok(title, abstract, prof):
    """Kata kunci profil yang benar-benar nyambung dengan item ini.

    Cermin persis logika score(): strong di judul/abstrak; generic hanya
    dihitung bila disertai context (di judul, atau >=2 di abstrak). Hasilnya
    untuk DITAMPILKAN ke peninjau — bukan penghitung skor.
    """
    t, a = (title or "").lower(), (abstract or "").lower()
    kuat, umum = [], []
    for term in prof["strong"]:
        if term in t:
            kuat.append(term + " (di judul)")
        elif term in a:
            kuat.append(term + " (di abstrak)")
    konteks_judul = [c for c in prof["context"] if c in t]
    konteks_abstrak = [c for c in prof["context"] if c in a]
    for g in prof["generic"]:
        if g in t and konteks_judul:
            umum.append(g + " (di judul)")
        elif g in a and len(konteks_abstrak) >= 2:
            umum.append(g + " (di abstrak)")
    konteks = []
    if umum:
        konteks = konteks_judul + [c for c in konteks_abstrak
                                   if c not in konteks_judul]
    return {"kuat": kuat, "umum": umum, "konteks": konteks}


def sudut(title, abstract):
    t = ((title or "") + " " + (abstract or "")).lower()
    if any(k in t for k in ["pembelajaran", "learning model", "students", "siswa",
                            "teaching", "mooc", "curriculum", "sekolah", "classroom"]):
        return "pendidikan"
    if "museum" in t:
        return "museum"
    return "inti"


def add(store, item):
    key = (item.get("doi") or item["title"]).lower().strip()
    if key in store:
        old = store[key]
        if not old.get("pdf_url") and item.get("pdf_url"):
            old["pdf_url"] = item["pdf_url"]
        if len(item.get("abstract", "")) > len(old.get("abstract", "")):
            old["abstract"] = item["abstract"]
        return
    store[key] = item


def from_openalex(store, prof):
    for q in prof["queries"]:
        url = ("https://api.openalex.org/works?search=" + urllib.parse.quote(q)
               + f"&filter=from_publication_date:{prof['since']},type:article"
               + "&per-page=25&select=id,doi,title,authorships,primary_location,"
                 "publication_date,abstract_inverted_index,locations")
        try:
            data = fetch(url, retries=1)
        except Exception as e:
            print(f"OpenAlex gagal '{q}': {e}", file=sys.stderr)
            continue
        for w in data.get("results", []):
            pdf = None
            for loc in w.get("locations") or []:
                if loc.get("pdf_url"):
                    pdf = loc["pdf_url"]
                    break
            src = ((w.get("primary_location") or {}).get("source") or {}).get("display_name")
            add(store, {"title": w.get("title") or "",
                        "authors": [a["author"]["display_name"] for a in (w.get("authorships") or [])][:6],
                        "venue": src or "", "date": w.get("publication_date") or "",
                        "doi": (w.get("doi") or "").replace("https://doi.org/", ""),
                        "abstract": reconstruct(w.get("abstract_inverted_index")),
                        "pdf_url": pdf, "source": "OpenAlex"})
        time.sleep(0.6)


def from_crossref(store, prof):
    for q in prof["queries"]:
        url = ("https://api.crossref.org/works?query.bibliographic=" + urllib.parse.quote(q)
               + f"&filter=from-pub-date:{prof['since']},type:journal-article&rows=20"
               + "&select=DOI,title,author,container-title,published,abstract,URL")
        try:
            data = fetch(url, retries=1)
        except Exception as e:
            print(f"Crossref gagal '{q}': {e}", file=sys.stderr)
            continue
        for it in data.get("message", {}).get("items", []):
            dp = (it.get("published") or {}).get("date-parts", [[None]])[0]
            date = "-".join(str(x) for x in dp if x is not None)
            ab = re.sub(r"<[^>]+>", " ", it.get("abstract") or "").strip()
            add(store, {"title": (it.get("title") or [""])[0],
                        "authors": [(a.get("given", "") + " " + a.get("family", "")).strip()
                                    for a in (it.get("author") or [])][:6],
                        "venue": (it.get("container-title") or [""])[0],
                        "date": date, "doi": it.get("DOI") or "", "abstract": ab,
                        "pdf_url": None, "source": "Crossref"})
        time.sleep(0.4)


def from_s2(store, prof):
    for q in prof["queries"]:
        url = ("https://api.semanticscholar.org/graph/v1/paper/search?query="
               + urllib.parse.quote(q)
               + "&fields=title,authors,year,venue,externalIds,abstract,openAccessPdf,publicationDate&limit=20")
        try:
            data = fetch(url, retries=1)
        except Exception as e:
            print(f"S2 gagal '{q}': {e}", file=sys.stderr)
            continue
        for p in data.get("data") or []:
            add(store, {"title": p.get("title") or "",
                        "authors": [a.get("name", "") for a in (p.get("authors") or [])][:6],
                        "venue": p.get("venue") or "",
                        "date": p.get("publicationDate") or (str(p["year"]) if p.get("year") else ""),
                        "doi": (p.get("externalIds") or {}).get("DOI") or "",
                        "abstract": p.get("abstract") or "",
                        "pdf_url": (p.get("openAccessPdf") or {}).get("url"),
                        "source": "SemanticScholar"})
        time.sleep(0.8)


def main():
    name = sys.argv[1]
    prof = PROFILES[name]
    store = {}
    from_openalex(store, prof)
    from_crossref(store, prof)
    from_s2(store, prof)
    cands = []
    for it in store.values():
        if any(x in it["title"].lower() for x in prof["exclude_title"]):
            continue
        it["skor"] = score(it["title"], it.get("abstract", ""), prof)
        it["sudut"] = sudut(it["title"], it.get("abstract", ""))
        if it["skor"] >= 4 and it["title"]:
            cands.append(it)
    cands.sort(key=lambda x: x.get("date", ""), reverse=True)
    cands = cands[:12]

    n_pdf = 0
    for it in cands:
        it["pdf_file"] = None
        if it.get("pdf_url") and n_pdf < 4:
            slug = re.sub(r"[^A-Za-z0-9]+", "-", (it.get("doi") or it["title"])[:60]).strip("-")
            (BASE / "pdf").mkdir(parents=True, exist_ok=True)
            dest = BASE / "pdf" / (name + "-" + slug + ".pdf")
            try:
                req = urllib.request.Request(it["pdf_url"], headers=UA)
                with urllib.request.urlopen(req, timeout=45) as r:
                    blob = r.read(30_000_000)
                if blob[:4] == b"%PDF":
                    dest.write_bytes(blob)
                    it["pdf_file"] = str(dest)
                    it["pdf_kb"] = len(blob) // 1024
                    n_pdf += 1
            except Exception as e:
                print(f"Unduh gagal {it['pdf_url']}: {e}", file=sys.stderr)

    out = BASE / "data" / f"hasil-{name}-{date.today().isoformat()}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(cands, ensure_ascii=False, indent=1))
    print(f"[{name}] unik: {len(store)}; lolos: {len(cands)}; pdf turun: {n_pdf}")
    for i, it in enumerate(cands, 1):
        print(f"{i}. [{it.get('date','?')}] ({it['sudut']}) {it['title']} | {it.get('venue','')} | "
              f"doi:{it.get('doi','')} | skor {it['skor']} | PDF: {it.get('pdf_file') or '-'}")


if __name__ == "__main__":
    main()
