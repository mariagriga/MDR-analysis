"""
Дообогащение компаний, прошедших фильтр этапа 1 (companies_dk_stage1_passed.csv).

Источники (все открытые, без логина):
  1. apicvr.dk  /{cvr}/direktion-og-ansvarlig  -> руководитель (контакт) + владельцы с CVR
  2. Virk, индекс публикаций (distribution.virk.dk/offentliggoerelser) -> последний годовой
     отчёт: ссылка + XBRL-факты (средняя численность, выручка / валовая прибыль, результат).
     Для дочек датского холдинга берём ещё численность из отчёта мажоритарного владельца
     (часто это консолидированный отчёт группы) -> employees_parent_report.
  3. Сайт компании -> описание (meta description / og:description / title) и ссылка на LinkedIn,
     если она есть на сайте. Сам LinkedIn не скрейпится.

Запуск:  python3 pipeline/04_enrich_extra.py   ->  snapshot_*/companies_dk_extra.csv
Все ответы кэшируются в raw/extra_cache, повторный запуск быстрый.
"""

import gzip
import hashlib
import html
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

import requests
from config import TAG, latest_snapshot

OUT = latest_snapshot()
CACHE = OUT / "raw" / "extra_cache"
CACHE.mkdir(parents=True, exist_ok=True)
ES = "http://distribution.virk.dk/offentliggoerelser/_search"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"}

c = pd.read_csv(OUT / f"companies_dk_stage1_passed{TAG}.csv", dtype={"CVR": str})
print(f"Компаний: {len(c)}")


def cached(key, fn):
    f = CACHE / (hashlib.md5(key.encode()).hexdigest() + ".json")
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    try:
        v = fn()
    except Exception as e:  # сеть / парсинг — пишем пусто, чтобы не падать
        v = {"_error": str(e)[:200]}
    f.write_text(json.dumps(v, ensure_ascii=False), encoding="utf-8")
    return v


# ---------------------------------------------------------------- 1. руководство
def direktion(cvr):
    def f():
        time.sleep(0.3)
        r = requests.get(f"https://apicvr.dk/api/v1/{cvr}/direktion-og-ansvarlig", timeout=30)
        return r.json() if r.ok else None
    return cached(f"dir:{cvr}", f) or {}


# ---------------------------------------------------------------- 2. годовые отчёты
TAGS = ["AverageNumberOfEmployees", "Revenue", "GrossProfitLoss", "ProfitLoss"]


def parse_xbrl(xml, end):
    ctx = {}
    for m in re.finditer(r"<(?:\w+:)?context\b[^>]*\bid=\"([^\"]+)\"(.*?)</(?:\w+:)?context>", xml, re.S):
        body = m.group(2)
        d = re.search(r"<(?:\w+:)?(?:endDate|instant)>([^<]+)<", body)
        ctx[m.group(1)] = (d.group(1).strip() if d else None, "segment" in body or "scenario" in body)
    out = {}
    for t in TAGS:
        for m in re.finditer(rf"<[\w-]+:{t}\b[^>]*contextRef=\"([^\"]+)\"[^>]*>([^<]+)<", xml):
            date, dim = ctx.get(m.group(1), (None, True))
            if date == end and not dim and t not in out:
                try:
                    out[t] = float(m.group(2))
                except ValueError:
                    pass
    return out


def annual_report(cvr):
    def f():
        q = {"query": {"bool": {"must": [{"term": {"cvrNummer": int(cvr)}},
                                         {"term": {"offentliggoerelsestype": "regnskab"}}]}},
             "sort": [{"offentliggoerelsesTidspunkt": {"order": "desc"}}], "size": 1}
        r = requests.post(ES, json=q, timeout=60)
        hits = r.json()["hits"]["hits"]
        if not hits:
            return None
        h = hits[0]["_source"]
        end = h["regnskab"]["regnskabsperiode"]["slutDato"]
        docs = {d["dokumentMimeType"]: d["dokumentUrl"] for d in h["dokumenter"]}
        res = {"period_end": end, "pdf": docs.get("application/pdf"),
               "xhtml": docs.get("application/xhtml+xml"), "xml": docs.get("application/xml")}
        if res["xml"]:
            raw = requests.get(res["xml"], timeout=90).content
            try:
                raw = gzip.decompress(raw)
            except OSError:
                pass
            res.update(parse_xbrl(raw.decode("utf-8", "ignore"), end))
        return res
    return cached(f"ar:{cvr}", f) or {}


# ---------------------------------------------------------------- 3. сайт
def clean_url(u):
    u = str(u or "").strip()
    if not u or u.lower() in ("nan", "none"):
        return None
    return u if u.startswith("http") else "https://" + u.lstrip("/")


def meta(page, *names):
    for n in names:
        m = re.search(rf"<meta[^>]+(?:name|property)=[\"']{n}[\"'][^>]*content=[\"']([^\"']+)", page, re.I) \
            or re.search(rf"<meta[^>]+content=[\"']([^\"']+)[\"'][^>]*(?:name|property)=[\"']{n}[\"']", page, re.I)
        if m:
            return html.unescape(m.group(1)).strip()
    return None


def website(url):
    def f():
        r = requests.get(url, headers=UA, timeout=20, allow_redirects=True)
        page = r.text[:400_000]
        title = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
        li = re.findall(r"https?://(?:[a-z]{2,3}\.)?linkedin\.com/(?:company|school|showcase)/[A-Za-z0-9_%\-.]+", page)
        return {"final_url": r.url, "status": r.status_code,
                "description": meta(page, "description", "og:description"),
                "title": html.unescape(re.sub(r"\s+", " ", title.group(1))).strip() if title else None,
                "linkedin": li[0].rstrip("/") if li else None}
    return cached(f"web:{url}", f) or {}


# ---------------------------------------------------------------- запуск
cvrs = c["CVR"].dropna().unique().tolist()
print("[1/3] Руководство (CVR)...")
dirs = {cvr: direktion(cvr) for cvr in cvrs}

print("[2/3] Годовые отчёты (Virk)...")
with ThreadPoolExecutor(6) as ex:
    reps = dict(zip(cvrs, ex.map(annual_report, cvrs)))

# мажоритарный владелец (>50%)
def majority_owner(owners):
    best = None
    for o in owners or []:
        p = o.get("ownership_percent") or 0
        if p > 0.5 and (best is None or p > (best.get("ownership_percent") or 0)):
            best = o
    return best

parents = {}
for cvr in cvrs:
    mo = majority_owner(dirs[cvr].get("ejere"))
    if mo and mo.get("cvr"):
        parents[cvr] = str(mo["cvr"])
with ThreadPoolExecutor(6) as ex:
    preps = dict(zip(set(parents.values()), ex.map(annual_report, set(parents.values()))))

print("[3/3] Сайты...")
c["website"] = [clean_url(a) or clean_url(b) for a, b in zip(c["website_eudamed"], c["website_cvr"])]
urls = c["website"].dropna().unique().tolist()
with ThreadPoolExecutor(10) as ex:
    webs = dict(zip(urls, ex.map(website, urls)))

rows = []
for _, r in c.iterrows():
    cvr = r["CVR"]
    d = dirs.get(cvr, {})
    boss = (d.get("direktion") or [{}])[0]
    mo = majority_owner(d.get("ejere"))
    rep = reps.get(cvr) or {}
    prep = preps.get(parents.get(cvr), {}) or {}
    w = webs.get(r["website"], {}) if r["website"] else {}
    rows.append({
        "CVR": cvr,
        "ceo_name": boss.get("name"), "ceo_role": boss.get("role"),
        "majority_owner": mo.get("name") if mo else None,
        "majority_owner_type": mo.get("type") if mo else None,
        "majority_owner_country": mo.get("country") if mo else None,
        "majority_owner_cvr": mo.get("cvr") if mo else None,
        "ar_period_end": rep.get("period_end"),
        "ar_employees": rep.get("AverageNumberOfEmployees"),
        "ar_revenue_dkk": rep.get("Revenue"),
        "ar_gross_profit_dkk": rep.get("GrossProfitLoss"),
        "ar_profit_dkk": rep.get("ProfitLoss"),
        "ar_link": rep.get("pdf") or rep.get("xhtml"),
        "parent_ar_employees": prep.get("AverageNumberOfEmployees"),
        "parent_ar_revenue_dkk": prep.get("Revenue"),
        "web_description": w.get("description") or w.get("title"),
        "web_final_url": w.get("final_url"),
        "linkedin_company": w.get("linkedin"),
    })

x = c.merge(pd.DataFrame(rows).drop_duplicates("CVR"), on="CVR", how="left")
x.to_csv(OUT / f"companies_dk_extra{TAG}.csv", index=False)
print(f"\nГотово: {OUT / f"companies_dk_extra{TAG}.csv"}")
for col in ["ceo_name", "ar_period_end", "ar_employees", "ar_revenue_dkk", "ar_gross_profit_dkk",
            "parent_ar_employees", "web_description", "linkedin_company"]:
    print(f"  {col:22} заполнено {x[col].notna().sum()}/{len(x)}")
