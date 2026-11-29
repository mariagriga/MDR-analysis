"""
Поиск нотифицированного органа (NB) для компаний вкладки Green (IIa-III).

Для каждой компании: главная страница сайта -> ссылки на quality / certificates /
downloads / regulatory / IFU -> HTML-страницы и PDF (декларации, сертификаты, IFU).
В тексте ищем номер NB рядом со знаком CE ("CE 0123") или словами notified body,
а также названия органов. Номер переводим в название по справочнику NB ниже.

Вход:  snapshot_*/nb_input.csv (CVR, url)
Выход: snapshot_*/nb_scan.jsonl  (кандидаты + ссылка-источник)
Кэш:   snapshot_*/raw/nb_cache
"""

import hashlib
import html
import io
import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin, urlparse

import pandas as pd
import requests
from pypdf import PdfReader
from config import latest_snapshot

OUT = latest_snapshot()
CACHE = OUT / "raw" / "nb_cache"
CACHE.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"}

NB = {
    "0044": "TÜV NORD CERT", "0050": "NSAI", "0051": "IMQ", "0086": "BSI UK (legacy)",
    "0123": "TÜV SÜD Product Service", "0124": "DEKRA Certification GmbH",
    "0197": "TÜV Rheinland LGA", "0297": "DQS Medizinprodukte", "0344": "DEKRA Certification B.V.",
    "0408": "TÜV Austria", "0459": "GMED", "0476": "Kiwa Cermet Italia", "0482": "MEDCERT",
    "0483": "mdc medical device certification", "0543": "DELTA / Presafe (legacy)",
    "0598": "SGS Fimko", "1434": "PCBC", "1639": "SGS Belgium", "1912": "DARE!! Services",
    "2460": "DNV Product Assurance", "2797": "BSI Group The Netherlands",
    "2862": "Intertek Medical Notified Body",
}
NAMES = r"TÜV\s?SÜD|TUV\s?SUD|TÜV\s?Rheinland|TÜV\s?NORD|BSI|DEKRA|DNV|GMED|SGS|Intertek|NSAI|MEDCERT|DQS|Presafe|Kiwa|IMQ"
RX_CE = re.compile(r"\bCE\s?[-–]?\s?(\d{4})\b")
RX_NBNUM = re.compile(r"(?:notified body|bemyndiget organ|NB)\D{0,40}?(\d{4})\b", re.I)
RX_NAME = re.compile(r"(?:notified body|bemyndiget organ|certified by|certificate issued by|"
                     r"MDR certificat\w*|IVDR certificat\w*|CE certificat\w*)[^.]{0,120}?(" + NAMES + ")", re.I)
LINK_KW = re.compile(r"quality|kvalitet|certif|download|regulator|complian|declaration|"
                     r"conformity|ifu|instruction|manual|labell?ing|mdr|ivdr|ce-?mark|documents|resources", re.I)
PDF_KW = re.compile(r"declar|doc\b|conformity|certif|iso|ifu|instruction|manual|label|ce[-_]", re.I)


def get(url, timeout=25):
    f = CACHE / (hashlib.md5(url.encode()).hexdigest() + ".json")
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    try:
        r = requests.get(url, headers=UA, timeout=timeout, stream=True)
        ct = r.headers.get("content-type", "")
        raw = r.raw.read(15_000_000, decode_content=True)
        if "pdf" in ct or url.lower().endswith(".pdf"):
            try:
                rd = PdfReader(io.BytesIO(raw))
                txt = " ".join((p.extract_text() or "") for p in rd.pages[:40])
            except Exception as e:
                txt = ""
            v = {"url": r.url, "pdf": True, "text": txt[:400_000], "html": ""}
        else:
            page = raw.decode(r.encoding or "utf-8", errors="ignore")[:1_500_000]
            v = {"url": r.url, "pdf": False, "html": page, "text": text_of(page)}
    except Exception as e:
        v = {"url": url, "error": str(e)[:200], "text": "", "html": ""}
    f.write_text(json.dumps(v, ensure_ascii=False), encoding="utf-8")
    return v


def text_of(page):
    page = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", page)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page))).strip()


def links(doc):
    base, host = doc["url"], urlparse(doc["url"]).netloc.replace("www.", "")
    pages, pdfs = [], []
    for href, label in re.findall(r"<a[^>]+href=[\"']([^\"'#]+)[\"'][^>]*>(.*?)</a>", doc.get("html", ""), re.I | re.S):
        u = urljoin(base, href.strip())
        label = text_of(label)
        if not u.startswith("http"):
            continue
        if u.lower().split("?")[0].endswith(".pdf"):
            if PDF_KW.search(u + " " + label) and u not in pdfs:
                pdfs.append(u)
        elif host in urlparse(u).netloc and LINK_KW.search(u + " " + label) and u not in pages:
            pages.append(u)
    return pages, pdfs


def hits(text, src):
    out = []
    for m in RX_CE.finditer(text):
        if m.group(1) in NB:
            out.append((m.group(1), src, text[max(0, m.start() - 60): m.end() + 60]))
    for m in RX_NBNUM.finditer(text):
        if m.group(1) in NB:
            out.append((m.group(1), src, text[max(0, m.start() - 40): m.end() + 60]))
    for m in RX_NAME.finditer(text):
        out.append((m.group(1).upper().replace("TUV", "TÜV").replace("SUD", "SÜD"), src,
                    text[max(0, m.start() - 20): m.end() + 40]))
    return out


def scan(row):
    cvr, url = row["CVR"], row["url"]
    home = get(url)
    found = hits(home.get("text", ""), home["url"])
    pages, pdfs = links(home)
    for p in pages[:12]:
        d = get(p)
        found += hits(d.get("text", ""), d["url"])
        _, more = links(d)
        pdfs += [x for x in more if x not in pdfs]
    for p in pdfs[:10]:
        d = get(p, timeout=40)
        found += hits(d.get("text", ""), d["url"])
    cnt = Counter(f[0] for f in found)
    best = cnt.most_common(3)
    return {
        "CVR": cvr, "url": url, "error": home.get("error"),
        "pages": len(pages[:12]), "pdfs": len(pdfs[:10]),
        "candidates": [{"nb": k, "name": NB.get(k, k), "hits": n,
                        "src": next(f[1] for f in found if f[0] == k),
                        "ctx": next(f[2] for f in found if f[0] == k)} for k, n in best],
    }


if __name__ == "__main__":
    inp = pd.read_csv(OUT / "nb_input.csv", dtype=str)
    with ThreadPoolExecutor(8) as ex:
        res = list(ex.map(scan, inp.to_dict("records")))
    with open(OUT / "nb_scan.jsonl", "w", encoding="utf-8") as fh:
        for r in res:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print("found NB for", sum(1 for r in res if r["candidates"]), "of", len(res))
