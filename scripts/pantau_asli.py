#!/usr/bin/env python3
"""Pantauan artikel + buku untuk profil asli SDI (data/profil-asli.json).

Pemakaian: python3 pantau_asli.py [id-profil ...]  (tanpa argumen: semua yang pantau=true)
Hasil per profil: data/hasil-asli-<id>-<tanggal-hari-ini>.json

Sumber artikel: OpenAlex, Crossref, Semantic Scholar, DOAJ, PubMed.
Sumber buku: OAPEN (panen OAI bersama), Open Textbook Library (katalog bersama),
Open Library (pencarian per kata kunci). Cabang sumber mengikuti field "bentuk"
profil: "Artikel Jurnal" dan/atau "Buku".
Pemutus arus: sumber yang gagal 3x berturut-turut dilewati di sisa jalan.
PDF hanya diunduh untuk artikel (maks 2/profil); buku tidak pernah diunduh
otomatis — cukup tautannya, sesuai aturan persetujuan user.
"""
import json, re, sys, time
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pantau as P

BASE = Path(__file__).resolve().parent.parent
TANGGAL = date.today().isoformat()

# Email kontak untuk Unpaywall (mereka memintanya untuk statistik API).
# Isi dengan alamat email layanan Anda; bila kosong, parameter email
# tidak dikirim.
EMAIL_UNPAYWALL = ""
gagal = {"openalex": 0, "s2": 0, "doaj": 0, "pubmed": 0, "openlibrary": 0}

NS = {"oai": "http://www.openarchives.org/OAI/2.0/",
      "oai_dc": "http://www.openarchives.org/OAI/2.0/oai_dc/",
      "dc": "http://purl.org/dc/elements/1.1/"}


def ambil(fn, sumber):
    if gagal[sumber] >= 3:
        return None
    try:
        r = fn()
        gagal[sumber] = 0
        return r
    except Exception as e:
        gagal[sumber] += 1
        print(f"  {sumber} gagal: {e}", file=sys.stderr)
        return None


def fetch_text(url, timeout=30, retries=1):
    last = None
    for attempt in range(retries + 1):
        try:
            req = P.urllib.request.Request(url, headers=P.UA)
            with P.urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:
            last = e
            if attempt < retries:
                time.sleep(5)
    raise last


def tahun_dari(teks):
    m = re.search(r"(19|20)\d{2}", teks or "")
    return int(m.group(0)) if m else 0


# ---------------------------------------------------------------- artikel

def dari_openalex(store, prof):
    for q in prof["queries"]:
        url = ("https://api.openalex.org/works?search=" + P.urllib.parse.quote(q)
               + f"&filter=from_publication_date:{prof['since']},type:article"
               + "&per-page=25&select=id,doi,title,authorships,primary_location,"
                 "publication_date,abstract_inverted_index,locations")
        data = ambil(lambda: P.fetch(url, retries=1), "openalex")
        if not data:
            continue
        for w in data.get("results", []):
            pdf = None
            for loc in w.get("locations") or []:
                if loc.get("pdf_url"):
                    pdf = loc["pdf_url"]
                    break
            src = ((w.get("primary_location") or {}).get("source") or {}).get("display_name")
            P.add(store, {"title": w.get("title") or "",
                          "authors": [a["author"]["display_name"] for a in (w.get("authorships") or [])][:6],
                          "venue": src or "", "date": w.get("publication_date") or "",
                          "doi": (w.get("doi") or "").replace("https://doi.org/", ""),
                          "abstract": P.reconstruct(w.get("abstract_inverted_index")),
                          "pdf_url": pdf, "source": "OpenAlex", "jenis": "artikel"})
        time.sleep(0.5)


def dari_crossref(store, prof):
    for q in prof["queries"]:
        url = ("https://api.crossref.org/works?query.bibliographic=" + P.urllib.parse.quote(q)
               + f"&filter=from-pub-date:{prof['since']},type:journal-article&rows=20"
               + "&select=DOI,title,author,container-title,published,abstract,URL,link")
        try:
            data = P.fetch(url, retries=1)
        except Exception as e:
            print(f"  crossref gagal: {e}", file=sys.stderr)
            continue
        for it in data.get("message", {}).get("items", []):
            dp = (it.get("published") or {}).get("date-parts", [[None]])[0]
            dstr = "-".join(str(x) for x in dp if x is not None)
            ab = re.sub(r"<[^>]+>", " ", it.get("abstract") or "").strip()
            pdf = None
            for lk in it.get("link") or []:
                u = lk.get("URL") or ""
                if lk.get("content-type") == "application/pdf" or u.lower().split("?")[0].endswith(".pdf"):
                    pdf = u
                    break
            P.add(store, {"title": (it.get("title") or [""])[0],
                          "authors": [(a.get("given", "") + " " + a.get("family", "")).strip()
                                      for a in (it.get("author") or [])][:6],
                          "venue": (it.get("container-title") or [""])[0],
                          "date": dstr, "doi": it.get("DOI") or "", "abstract": ab,
                          "pdf_url": pdf, "source": "Crossref", "jenis": "artikel"})
        time.sleep(0.3)


def dari_s2(store, prof):
    for q in prof["queries"]:
        url = ("https://api.semanticscholar.org/graph/v1/paper/search?query="
               + P.urllib.parse.quote(q)
               + "&fields=title,authors,year,venue,externalIds,abstract,openAccessPdf,publicationDate&limit=20")
        data = ambil(lambda: P.fetch(url, retries=1), "s2")
        if not data:
            continue
        for p in data.get("data") or []:
            P.add(store, {"title": p.get("title") or "",
                          "authors": [a.get("name", "") for a in (p.get("authors") or [])][:6],
                          "venue": p.get("venue") or "",
                          "date": p.get("publicationDate") or (str(p["year"]) if p.get("year") else ""),
                          "doi": (p.get("externalIds") or {}).get("DOI") or "",
                          "abstract": p.get("abstract") or "",
                          "pdf_url": (p.get("openAccessPdf") or {}).get("url"),
                          "source": "SemanticScholar", "jenis": "artikel"})
        time.sleep(0.5)


def dari_doaj(store, prof):
    thn_min = int(prof["since"][:4])
    for q in prof["queries"]:
        url = ("https://doaj.org/api/search/articles/"
               + P.urllib.parse.quote(q) + "?pageSize=25")
        data = ambil(lambda: P.fetch(url, retries=1), "doaj")
        if not data:
            continue
        for r in data.get("results", []):
            b = r.get("bibjson") or {}
            yr = b.get("year")
            if not yr or int(yr) < thn_min:
                continue
            doi = ""
            for ident in b.get("identifier") or []:
                if ident.get("type") == "doi":
                    doi = ident.get("id") or ""
                    break
            pdf = None
            for lnk in b.get("link") or []:
                u = lnk.get("url") or ""
                if u.lower().split("?")[0].endswith(".pdf"):
                    pdf = u
                    break
            P.add(store, {"title": b.get("title") or "",
                          "authors": [a.get("name", "") for a in (b.get("author") or [])][:6],
                          "venue": (b.get("journal") or {}).get("title") or "",
                          "date": str(yr), "doi": doi,
                          "abstract": re.sub(r"<[^>]+>", " ", b.get("abstract") or "").strip(),
                          "pdf_url": pdf, "source": "DOAJ", "jenis": "artikel"})
        time.sleep(0.3)


def dari_pubmed(store, prof):
    since = prof["since"].replace("-", "/")
    for q in prof["queries"]:
        url = ("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?db=pubmed&term="
               + P.urllib.parse.quote(q)
               + f"&retmode=json&retmax=15&datetype=pdat&mindate={since}&maxdate=3000/01/01&sort=date")
        data = ambil(lambda: P.fetch(url, retries=1), "pubmed")
        if not data:
            continue
        ids = (data.get("esearchresult") or {}).get("idlist") or []
        if not ids:
            continue
        try:
            xml = fetch_text("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
                             "?db=pubmed&rettype=abstract&retmode=xml&id=" + ",".join(ids))
            root = ET.fromstring(xml)
        except Exception as e:
            print(f"  pubmed efetch gagal: {e}", file=sys.stderr)
            continue
        for art in root.iter("PubmedArticle"):
            def teks(path, el=art):
                n = el.find(path)
                return "".join(n.itertext()).strip() if n is not None else ""
            title = teks(".//ArticleTitle")
            if not title:
                continue
            ab = " ".join("".join(n.itertext()).strip()
                          for n in art.findall(".//AbstractText"))
            authors = []
            for au in art.findall(".//AuthorList/Author")[:6]:
                nm = (teks("LastName", au) + " " + (teks("ForeName", au) or teks("Initials", au))).strip()
                if nm:
                    authors.append(nm)
            doi = ""
            for el in art.findall(".//ELocationID"):
                if el.get("EIdType") == "doi":
                    doi = (el.text or "").strip()
                    break
            pdf = None
            for el in art.findall(".//ArticleId"):
                if el.get("IdType") == "pmc" and (el.text or "").strip():
                    pdf = ("https://pmc.ncbi.nlm.nih.gov/articles/"
                           + el.text.strip() + "/")
                    break
            tgl = teks(".//ArticleDate/Year")
            if tgl:
                bln = teks(".//ArticleDate/Month") or "01"
                dstr = f"{tgl}-{bln.zfill(2)}"
            else:
                dstr = teks(".//PubDate/Year")
            P.add(store, {"title": title, "authors": authors,
                          "venue": teks(".//Journal/Title"), "date": dstr,
                          "doi": doi, "abstract": ab, "pdf_url": pdf,
                          "source": "PubMed", "jenis": "artikel"})
        time.sleep(0.4)

# ---------------------------------------------------------------- buku

_OAPEN = None
_OTL = None


def panen_oapen():
    """Panen OAI-PMH OAPEN untuk deposit 40 hari terakhir (sekali per jalan,
    dipakai bersama semua profil). Maks 30 halaman x 100 rekaman."""
    global _OAPEN
    if _OAPEN is not None:
        return _OAPEN
    _OAPEN = []
    dari = (date.today() - timedelta(days=40)).isoformat()
    url = ("https://library.oapen.org/oai/request?verb=ListRecords"
           f"&metadataPrefix=oai_dc&from={dari}")
    for _ in range(30):
        try:
            xml = fetch_text(url, timeout=40)
            root = ET.fromstring(xml)
        except Exception as e:
            print(f"  oapen panen gagal: {e}", file=sys.stderr)
            break
        for rec in root.findall(".//oai:record", NS):
            hdr = rec.find("oai:header", NS)
            if hdr is not None and hdr.get("status") == "deleted":
                continue
            dc = rec.find(".//oai_dc:dc", NS)
            if dc is None:
                continue

            def ambil_dc(tag, el=dc):
                return [(n.text or "").strip() for n in el.findall(f"dc:{tag}", NS)]
            titles = ambil_dc("title")
            if not titles:
                continue
            title = titles[0]
            types = " ".join(ambil_dc("type")).lower()
            if title.lower().startswith("chapter ") or "chapter" in types:
                continue
            doi, pdf = "", None
            for ident in ambil_dc("identifier"):
                if "doi.org/10." in ident or ident.startswith("10."):
                    doi = ident.split("doi.org/")[-1]
                if ident.lower().split("?")[0].endswith(".pdf"):
                    pdf = ident
            dates = ambil_dc("date")
            yr = tahun_dari(dates[0]) if dates else 0
            _OAPEN.append({"title": title,
                           "authors": ambil_dc("creator")[:6],
                           "venue": (ambil_dc("publisher") or [""])[0],
                           "date": str(yr) if yr else "",
                           "doi": doi,
                           "abstract": (ambil_dc("description") or [""])[0],
                           "pdf_url": pdf, "source": "OAPEN", "jenis": "buku",
                           "_extra": " ".join(ambil_dc("subject"))})
        tok = root.find(".//oai:resumptionToken", NS)
        if tok is None or not (tok.text or "").strip():
            break
        url = ("https://library.oapen.org/oai/request?verb=ListRecords"
               "&resumptionToken=" + P.urllib.parse.quote(tok.text.strip()))
        time.sleep(0.3)
    print(f"[oapen] panen: {len(_OAPEN)} buku dari deposit 40 hari terakhir")
    return _OAPEN


def katalog_otl():
    """Katalog Open Textbook Library: cache lokal digabung dari halaman-halaman
    terakhir (buku terbaru). Cache disimpan di data/katalog-otl.json."""
    global _OTL
    if _OTL is not None:
        return _OTL
    berkas = BASE / "data" / "katalog-otl.json"
    cache = {}
    if berkas.exists():
        try:
            cache = {b["id"]: b for b in json.loads(berkas.read_text())}
        except Exception:
            cache = {}
    try:
        # API ini janggal: halaman di atas ~150 kosong walau total_pages=205,
        # dan urutannya bukan terbaru-dulu. Jadi katalog dibangun bertahap:
        # tiap jalan mengambil jendela 15 halaman yang bergeser menurut hari,
        # digabung ke cache. Dalam ±10 hari seluruh katalog tercakup.
        yday = date.today().timetuple().tm_yday
        mulai = (yday * 15) % 150 + 1
        halaman = []
        for i in range(15):
            p = ((mulai + i - 1) % 150) + 1
            halaman.append(P.fetch(
                f"https://open.umn.edu/opentextbooks/textbooks.json?page={p}", retries=1))
            time.sleep(0.2)
        for d in halaman:
            for b in d.get("data") or []:
                def nama_list(v):
                    out = []
                    for x in v or []:
                        out.append(x.get("name", "") if isinstance(x, dict) else str(x))
                    return [x for x in out if x]
                penulis = nama_list(b.get("contributors"))
                subjek = nama_list(b.get("subjects"))
                pdf = None
                m = re.search(r"https?://[^\s\"']+\.pdf", json.dumps(b.get("formats") or ""))
                if m:
                    pdf = m.group(0)
                cache[b["id"]] = {"id": b["id"],
                                  "title": b.get("title") or "",
                                  "authors": penulis[:6],
                                  "venue": ", ".join(nama_list(b.get("publishers"))),
                                  "date": str(b.get("copyright_year") or ""),
                                  "doi": "",
                                  "abstract": re.sub(r"<[^>]+>", " ",
                                                     b.get("description") or "").strip(),
                                  "pdf_url": pdf, "source": "OpenTextbookLibrary",
                                  "jenis": "buku", "_extra": " ".join(subjek)}
        berkas.parent.mkdir(parents=True, exist_ok=True)
        berkas.write_text(json.dumps(list(cache.values()), ensure_ascii=False))
    except Exception as e:
        print(f"  otl gagal (pakai cache lama): {e}", file=sys.stderr)
    _OTL = list(cache.values())
    print(f"[otl] katalog terpakai: {len(_OTL)} buku")
    return _OTL


def dari_oapen(store, prof):
    thn_min = int(prof["since"][:4])
    for b in panen_oapen():
        if tahun_dari(b["date"]) >= thn_min:
            P.add(store, dict(b))


def dari_otl(store, prof):
    thn_min = int(prof["since"][:4])
    for b in katalog_otl():
        if tahun_dari(b["date"]) >= thn_min:
            bb = dict(b)
            bb.pop("id", None)
            P.add(store, bb)


def dari_openlibrary(store, prof):
    thn_min = int(prof["since"][:4])
    for q in prof["queries"]:
        url = ("https://openlibrary.org/search.json?q=" + P.urllib.parse.quote(q)
               + "&limit=20&fields=key,title,author_name,first_publish_year,"
                 "publish_year,publisher,subject")
        data = ambil(lambda: P.fetch(url, retries=1), "openlibrary")
        if not data:
            continue
        for d in data.get("docs") or []:
            yrs = d.get("publish_year") or []
            yr = max(yrs) if yrs else (d.get("first_publish_year") or 0)
            if not yr or yr < thn_min:
                continue
            P.add(store, {"title": d.get("title") or "",
                          "authors": (d.get("author_name") or [])[:6],
                          "venue": (d.get("publisher") or [""])[0],
                          "date": str(yr), "doi": "", "abstract": "",
                          "pdf_url": None, "source": "OpenLibrary", "jenis": "buku",
                          "_extra": " ".join(d.get("subject") or [])})
        time.sleep(0.4)


# ---------------------------------------------------------------- jalan

def perkaya_pdf(items):
    """Isi pdf_url yang masih kosong lewat Unpaywall (khusus item ber-DOI).

    Unpaywall mencatat lokasi akses-terbuka resmi tiap DOI; yang dipakai
    hanya url_for_pdf-nya. Item berbayar / tanpa salinan terbuka dibiarkan
    kosong — memang hanya metadata + DOI yang bisa diberikan untuk itu.
    """
    for it in items:
        if it.get("pdf_url") or not it.get("doi"):
            continue
        url_unpaywall = ("https://api.unpaywall.org/v2/"
                         + P.urllib.parse.quote(it["doi"]))
        if EMAIL_UNPAYWALL:
            url_unpaywall += "?email=" + P.urllib.parse.quote(EMAIL_UNPAYWALL)
        try:
            d = P.fetch(url_unpaywall, retries=1)
        except Exception:
            continue
        if not d or not d.get("is_oa"):
            continue
        loc = d.get("best_oa_location") or {}
        if loc.get("url_for_pdf"):
            it["pdf_url"] = loc["url_for_pdf"]
        else:
            for loc in d.get("oa_locations") or []:
                if loc.get("url_for_pdf"):
                    it["pdf_url"] = loc["url_for_pdf"]
                    break
        time.sleep(0.15)


def saring(store, prof, maks):
    lolos = []
    for it in store.values():
        if any(x in it["title"].lower() for x in prof.get("exclude_title", [])):
            continue
        teks_skor = (it.get("abstract", "") + " " + it.pop("_extra", "")).strip()
        it["skor"] = P.score(it["title"], teks_skor, prof)
        it["sudut"] = P.sudut(it["title"], teks_skor)
        it["kunci_cocok"] = P.kata_cocok(it["title"], teks_skor, prof)
        if it["skor"] >= 4 and it["title"]:
            lolos.append(it)
    lolos.sort(key=lambda x: x.get("date", ""), reverse=True)
    return lolos[:maks]


def cari_profil():
    """Cari berkas profil: profil-asli.json (data/ atau root), lalu contoh-profil.json."""
    for kandidat in (BASE / "data" / "profil-asli.json",
                     BASE / "profil-asli.json",
                     BASE / "contoh-profil.json"):
        if kandidat.exists():
            return kandidat
    return BASE / "data" / "profil-asli.json"  # tak ada: galat baca yang jelas


def jalankan(prof):
    bentuk = prof.get("bentuk") or []
    hasil = []
    if "Artikel Jurnal" in bentuk:
        store = {}
        dari_openalex(store, prof)
        dari_crossref(store, prof)
        dari_s2(store, prof)
        dari_doaj(store, prof)
        dari_pubmed(store, prof)
        arts = saring(store, prof, 8)
        perkaya_pdf(arts)
        n_pdf = 0
        for it in arts:
            it["pdf_file"] = None
            if it.get("pdf_url") and n_pdf < 2:
                slug = re.sub(r"[^A-Za-z0-9]+", "-", (it.get("doi") or it["title"])[:50]).strip("-")
                (BASE / "pdf").mkdir(parents=True, exist_ok=True)
                dest = BASE / "pdf" / (prof["id"] + "-" + slug + ".pdf")
                try:
                    req = P.urllib.request.Request(it["pdf_url"], headers=P.UA)
                    with P.urllib.request.urlopen(req, timeout=40) as r:
                        blob = r.read(30_000_000)
                    if blob[:4] == b"%PDF":
                        dest.write_bytes(blob)
                        it["pdf_file"] = str(dest)
                        it["pdf_kb"] = len(blob) // 1024
                        n_pdf += 1
                except Exception as e:
                    print(f"  unduh gagal: {e}", file=sys.stderr)
        hasil += arts
        print(f"[{prof['id']}] artikel lolos {len(arts)}; pdf {n_pdf}")
    if "Buku" in bentuk:
        store = {}
        dari_oapen(store, prof)
        dari_otl(store, prof)
        dari_openlibrary(store, prof)
        books = saring(store, prof, 5)
        perkaya_pdf(books)
        for it in books:
            it["pdf_file"] = None
        hasil += books
        print(f"[{prof['id']}] buku lolos {len(books)}")
    out = BASE / "data" / f"hasil-asli-{prof['id']}-{TANGGAL}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(hasil, ensure_ascii=False, indent=1))
    for i, it in enumerate(hasil, 1):
        print(f"  {i}. ({it['skor']}) [{it.get('jenis')}] {it['title'][:90]} | "
              f"{it.get('venue', '')[:35]} | {it.get('date', '')} | {it.get('source')}")


def main():
    data = json.loads(cari_profil().read_text())
    ingin = sys.argv[1:]
    for prof in data["profil"]:
        if not prof.get("pantau"):
            continue
        if ingin and prof["id"] not in ingin:
            continue
        print(f"== {prof['nama']} ({prof['subjek']})")
        jalankan(prof)


if __name__ == "__main__":
    main()
