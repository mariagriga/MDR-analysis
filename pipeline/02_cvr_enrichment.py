"""
Пересборка CVR-обогащения для датских производителей из EUDAMED.

Что исправляет по сравнению с первой версией CVR-обогащения:
  1. У ~30% акторов в поле EUROPEAN_VAT_NUMBER стоит не CVR, а P-номер
     (10 цифр, начинается с "10" — номер производственной единицы).
     Раньше от него отрезались последние 8 цифр -> несуществующий CVR -> пусто
     (так "пропали" Ambu, Novo Nordisk, Oticon, 3Shape, GN Hearing и др.).
     Теперь P-номер переводится в CVR: ищем компанию по названию в apicvr.dk
     и подтверждаем совпадение по списку её P-единиц (p_units).
  2. cvr_status раньше содержал форму компании (ApS/A/S). Теперь:
     company_form = форма, cvr_status = реальный статус (NORMAL / OPHØRT / ...).
  3. Добавлены владельцы (ejere): список, есть ли владелец-компания и иностранный владелец.

Важно про численность: CVR даёт сотрудников ДАТСКОГО юрлица, а не группы.
Coloplast A/S в CVR ~1 500, хотя у группы ~16 000 по миру.

Запуск:  python3 pipeline/02_cvr_enrichment.py
Результат: snapshot_*/companies_dk.csv  (1 строка = 1 SRN, ключ CVR)
"""

import json
import re
import time
from pathlib import Path
from urllib.parse import quote

import pandas as pd

import requests
from config import TAG, latest_snapshot

API = "https://apicvr.dk/api/v1"
PAUSE = 0.4

OUT = latest_snapshot()
CACHE = OUT / "raw" / "apicvr_cache"
CACHE.mkdir(parents=True, exist_ok=True)

act = pd.read_csv(OUT / f"actors_dk{TAG}.csv", dtype=str).drop_duplicates("ACTOR_ID")
s = requests.Session()


def get(path):
    f = CACHE / (re.sub(r"[^\w.-]", "_", path)[:150] + ".json")
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    for attempt in range(4):
        time.sleep(PAUSE)
        try:
            r = s.get(f"{API}/{path}", timeout=30)
        except requests.RequestException:
            time.sleep(5 * (attempt + 1))
            continue
        if r.status_code == 404:
            data = None
        elif r.status_code == 200:
            data = r.json()
        else:
            time.sleep(5 * (attempt + 1))
            continue
        f.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data
    return None


def parse_ids(vat):
    """-> (cvr|None, p_number|None) из поля EUROPEAN_VAT_NUMBER."""
    vat = str(vat or "")
    p = re.search(r"(?<!\d)(10\d{8})(?!\d)", vat)
    cvr = re.search(r"(?<!\d)(\d{8})(?!\d)", re.sub(r"(?<!\d)10\d{8}(?!\d)", " ", vat.replace(" ", "")))
    if not cvr:  # "DK12345678"
        m = re.search(r"DK\s?(\d{8})", vat, re.I)
        cvr = m
    return (cvr.group(1) if cvr else None), (p.group(1) if p else None)


def norm(x):
    x = re.sub(r"\(.*?\)", " ", str(x).lower())
    x = re.sub(r"\b(a/s|aps|i/s|ivs|p/s|k/s|as|a\.s\.)\b", " ", x)
    return re.sub(r"[^a-z0-9æøå]+", " ", x).strip()


def search_candidates(name):
    seen, out = set(), []
    for path in (f"search?name={quote(name)}&limit=10",
                 f"search/fuzzy/{quote(norm(name) or name, safe='')}?limit=10"):
        res = get(path) or []
        if isinstance(res, dict):
            res = res.get("results") or res.get("data") or []
        for c in res:
            v = c.get("vat") or c.get("cvr_number")
            c["vat"] = v
            if v and v not in seen:
                seen.add(v)
                out.append(c)
    return out


def resolve(row):
    cvr, pnr = parse_ids(row.get("EUROPEAN_VAT_NUMBER"))
    if cvr:
        d = get(cvr)
        if d:
            return d, cvr, "vat=cvr"
    zip_ = str(row.get("ACT_ADDR_POSTAL_ZONE") or "").strip()
    cands = search_candidates(row["NAME"])
    if pnr:   # точное подтверждение по P-единице
        for c in cands:
            d = get(str(c["vat"]))
            if d and any(str(u.get("p_number")) == pnr for u in d.get("p_units") or []):
                return d, str(c["vat"]), "p_number"
    for c in cands:  # название + индекс
        if norm(c.get("name")) == norm(row["NAME"]) and str(c.get("zipcode")) == zip_:
            return get(str(c["vat"])), str(c["vat"]), "name+zip"
    for c in cands:
        if str(c.get("zipcode")) == zip_:
            return get(str(c["vat"])), str(c["vat"]), "zip+fuzzy_name (check)"
    if cands:
        c = cands[0]
        return get(str(c["vat"])), str(c["vat"]), "name_only (check)"
    return None, cvr, "not_found"


rows = []
for i, r in act.iterrows():
    d, cvr, how = resolve(r)
    d = d or {}
    owners = d.get("ejere") or []
    rows.append({
        "MF_SRN": r["ACTOR_ID"],
        "role": r.get("ACTOR_TYPE"),
        "eudamed_name": r["NAME"],
        "eudamed_vat_field": r.get("EUROPEAN_VAT_NUMBER"),
        "p_number": parse_ids(r.get("EUROPEAN_VAT_NUMBER"))[1],
        "CVR": cvr,
        "cvr_match": how,
        "cvr_name": d.get("name"),
        "cvr_status": d.get("status"),
        "enddate": d.get("enddate"),
        "bankrupt": d.get("bankrupt"),
        "company_form": d.get("companydesc"),
        "industry_code": d.get("industrycode"),
        "industry_desc": d.get("industrydesc"),
        "employees_dk_entity": d.get("employees"),
        "startdate": d.get("startdate"),
        "address": d.get("address"), "zipcode": d.get("zipcode"), "city": d.get("city"),
        "website_cvr": d.get("website"),
        "website_eudamed": r.get("ACT_WEBSITE"),
        "email": r.get("ACT_EMAIL"),
        "prrc": f"{r.get('PRRC_FIRST_NAME') or ''} {r.get('PRRC_FAMILY_NAME') or ''}".strip(),
        "owners": "; ".join(f"{o.get('name')} ({o.get('type')}, {o.get('country')}, "
                            f"{o.get('ownership_range') or o.get('voting_rights_range') or ''})" for o in owners),
        "owner_is_company": any(o.get("type") != "PERSON" for o in owners),
        "owner_foreign": any((o.get("country") or "DK") != "DK" for o in owners),
        "source_cvr": "apicvr.dk", "source_date": pd.Timestamp.today().date().isoformat(),
    })
    print(f"[{len(rows)}/{len(act)}] {r['NAME'][:40]:40} -> {cvr} {how:24} emp={d.get('employees')}", flush=True)

df = pd.DataFrame(rows)
df.to_csv(OUT / f"companies_dk{TAG}.csv", index=False)
print("\nСовпадения:\n" + df["cvr_match"].value_counts().to_string())
print(f"\nСохранено: {OUT / f"companies_dk{TAG}.csv"}")
