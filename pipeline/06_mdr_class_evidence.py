"""
Сбор улик для оценки класса риска MDR (зелёный / жёлтый / красный).

Для каждой компании из master_dk.csv:
  * главная страница сайта (+ до 2 страниц product/produkter/solutions) -> чистый текст
  * годовой отчёт (xhtml с Virk) -> раздел "hovedaktivitet"/описание деятельности
Ищем ключевые слова (class IIa/IIb/III, implant, sterile, notified body, CE, software ...)
и сохраняем короткие фрагменты вокруг них.

Запуск:  python3 pipeline/06_mdr_class_evidence.py  ->  snapshot_*/mdr_evidence.jsonl
Кэш: raw/evidence_cache
"""

import hashlib
import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin, urlparse

import pandas as pd

import requests
from config import TAG, latest_snapshot

OUT = latest_snapshot()
CACHE = OUT / "raw" / "evidence_cache"
CACHE.mkdir(parents=True, exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"}

KW = (r"class\s?(?:I{1,3}[ab]?|1|2a|2b|3)\b|klasse\s?(?:I{1,3}[ab]?|1|2a|2b|3)\b|implant\w*|steril\w*|"
      r"notified body|bemyndiget organ|tüv|bsi\b|dekra|dnv|sgs|intertek|presafe|kiwa|"
      r"iso\s?13485|mdr\b|2017/745|ivdr|2017/746|ce[- ]mark\w*|ce[- ]certif\w*|medical device\w*|"
      r"medicinsk udstyr|software as a medical|samd|diagnos\w*|catheter|kateter|surgical|kirurgi\w*|"
      r"wound|sår\w*|ortho\w*|ortop\w*|dental|hearing|høre\w*|wheelchair|kørestol\w*|"
      r"hospital|patient\w*|monitor\w*|infusion|ventilat\w*|stent|ostomy|stomi|incontinen\w*|"
      r"inkontinens|hjælpemid\w*|rehab\w*|lift\w*|seng\w*|bed\b|ivd|in vitro|reagent|laborator\w*")


def cached(key, fn):
    f = CACHE / (hashlib.md5(key.encode()).hexdigest() + ".json")
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    try:
        v = fn()
    except Exception as e:
        v = {"_error": str(e)[:200]}
    f.write_text(json.dumps(v, ensure_ascii=False), encoding="utf-8")
    return v


def text_of(page):
    page = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", page)
    t = html.unescape(re.sub(r"<[^>]+>", " ", page))
    return re.sub(r"\s+", " ", t).strip()


def snippets(t, n=14, w=90):
    out, seen = [], set()
    for m in re.finditer(KW, t, re.I):
        k = m.group(0).lower()[:10]
        if k in seen:
            continue
        seen.add(k)
        s = t[max(0, m.start() - w): m.end() + w]
        out.append(s)
        if len(out) >= n:
            break
    return out


def site(url):
    def f():
        r = requests.get(url, headers=UA, timeout=20)
        page = r.text[:600_000]
        home = text_of(page)
        host = urlparse(r.url).netloc
        links = re.findall(r"href=[\"']([^\"'#]+)", page)
        sub = []
        for l in links:
            u = urljoin(r.url, l)
            if urlparse(u).netloc == host and re.search(r"product|produkt|solution|losning|løsning|"
                                                         r"devices|sortiment|about|om-os", u, re.I):
                if u not in sub and u.rstrip("/") != r.url.rstrip("/"):
                    sub.append(u)
        extra = ""
        for u in sub[:2]:
            try:
                extra += " " + text_of(requests.get(u, headers=UA, timeout=15).text[:400_000])
            except Exception:
                pass
        return {"home": home[:1500], "snips": snippets(home + " " + extra), "sub": sub[:2]}
    return cached(f"site:{url}", f)


def report(url):
    def f():
        t = text_of(requests.get(url, headers=UA, timeout=60).text)
        m = re.search(r"(hovedaktivitet|væsentligste aktiviteter|selskabets aktivitet|principal activit|"
                      r"primary activit|virksomhedens aktiviteter)", t, re.I)
        act = t[m.start(): m.start() + 700] if m else None
        return {"activity": act, "snips": snippets(t, n=10)}
    return cached(f"ar:{url}", f)


m = pd.read_csv(OUT / f"master_dk{TAG}.csv", dtype=str)
urls = m["Website"].dropna().unique().tolist()
ars = m["Annual report"].dropna().unique().tolist()
with ThreadPoolExecutor(10) as ex:
    S = dict(zip(urls, ex.map(site, urls)))
with ThreadPoolExecutor(6) as ex:
    A = dict(zip(ars, ex.map(report, [u for u in ars if u.endswith(".xhtml")] and ars)))

with open(OUT / f"mdr_evidence{TAG}.jsonl", "w", encoding="utf-8") as fh:
    for _, r in m.iterrows():
        s = S.get(r["Website"], {}) if isinstance(r["Website"], str) else {}
        a = A.get(r["Annual report"], {}) if isinstance(r["Annual report"], str) else {}
        fh.write(json.dumps({
            "CVR": r["CVR"], "Company": r["Company"], "Industry": r["Industry"],
            "Description": r["Description"], "Website": r["Website"],
            "EmpCVR": r["Employees (CVR)"],
            "site_home": (s.get("home") or "")[:700], "site_snips": s.get("snips"),
            "site_error": s.get("_error"),
            "ar_activity": a.get("activity"), "ar_snips": a.get("snips"),
        }, ensure_ascii=False) + "\n")
print("ok", len(m))
