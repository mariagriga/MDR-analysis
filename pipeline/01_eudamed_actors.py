"""
EUDAMED Public API (Production v2.27.0) -> датские производители и их устройства.

Шаблон из официального гайда:
  GET https://api.datalake.sante.service.ec.europa.eu/eudamed/actors
      ?ACT_COUNTRY_ISO2_CODE=DK&ACTOR_TYPE=Manufacturer&format=json&api-version=v1.0
  GET .../eudamed/udi?mf_srn=<SRN>&format=json&api-version=v1.0
  GET .../eudamed/reference?CODE=RISK_CLASS_ID&LANGUAGE=en&format=json&api-version=v1.0
Пагинация: по 100 записей, следующая страница в "nextLink".

Запуск:  pip install -r requirements.txt
         python3 pipeline/01_eudamed_actors.py
Результат: data/snapshot_YYYY-MM-DD/ (raw JSON + CSV).
"""

import json
import time
from datetime import date
from pathlib import Path

import pandas as pd
import requests
from config import DATA

BASE = "https://api.datalake.sante.service.ec.europa.eu/eudamed"
COMMON = {"format": "json", "api-version": "v1.0"}
COUNTRY = "DK"
LANG = "en"
PAUSE = 0.5
REF_CODES = ["RISK_CLASS_ID", "APPLICABLE_LEGISLATION_ID", "PLACED_ON_THE_MARKET_ID"]

OUT = DATA / f"snapshot_{date.today().isoformat()}"
(OUT / "raw").mkdir(parents=True, exist_ok=True)
s = requests.Session()
s.headers.update({"Content-Type": "application/json", "Cache-Control": "no-cache"})


def get_all(path: str, params: dict) -> list[dict]:
    items = []
    url = f"{BASE}/{path}"
    query = {**COMMON, **params}

    while url:
        for attempt in range(3):
            r = s.get(url, params=query, timeout=30)
            if r.status_code == 404:
                return items
            if r.status_code in (429, 500, 502, 503, 504):
                time.sleep(2 * (attempt + 1))
                continue
            break

        r.raise_for_status()
        data = r.json()
        items.extend(data.get("value", []))

        url = data.get("nextLink")
        query = None
        time.sleep(PAUSE)

    return items


def dump(name, obj):
    (OUT / "raw" / f"{name}.json").write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")


def key(v):
    return None if pd.isna(v) else str(int(float(v)))


# 1. Справочники
ref = {}
for code in REF_CODES:
    rows = get_all("reference", {"CODE": code, "LANGUAGE": LANG})
    dump(f"ref_{code}", rows)
    ref[code] = {key(x["ID"]): x["VALUE"] for x in rows}

# 2. Производители с адресом в Дании
actors = get_all("actors", {"ACT_COUNTRY_ISO2_CODE": COUNTRY, "ACTOR_TYPE": "Manufacturer"})
dump("actors", actors)
act = pd.DataFrame(actors)
# страховка: оставляем только DK-производителей, даже если фильтр API сработал шире
act = act[(act["ACT_COUNTRY_ISO2_CODE"].str.upper() == COUNTRY)
          & (act["ACTOR_TYPE"].str.lower() == "manufacturer")].copy()
# CVR из VAT: DK12345678 -> 12345678
act["CVR"] = (act.get("EUROPEAN_VAT_NUMBER", pd.Series(dtype=str))
              .astype(str).str.replace(r"\D", "", regex=True).str[-8:]
              .where(lambda x: x.str.len() == 8))
act.to_csv(OUT / "actors_dk.csv", index=False)
print(f"Производителей DK: {len(act)}, с CVR из VAT: {act['CVR'].notna().sum()}")

# 3. Устройства каждого датского производителя
devices = []
probe = s.get(f"{BASE}/udi", params={**COMMON, "risk_class_id": "-10"}, timeout=15)
if probe.status_code == 404:
    print("Внимание: эндпоинт /eudamed/udi сейчас недоступен на сервере SANTE Data Lake (404). Пропускаем сбор UDI.")
else:
    for i, srn in enumerate(act["ACTOR_ID"].dropna().unique(), 1):
        rows = get_all("udi", {"mf_srn": srn})
        for r_ in rows:
            r_["MF_SRN"] = srn
        devices.extend(rows)
        print(f"[{i}/{len(act)}] {srn}: {len(rows)}")

dump("devices", devices)
dev = pd.DataFrame(devices)

if not dev.empty:
    if "LATEST_VERSION" in dev:  # только актуальные версии записей
        dev = dev[dev["LATEST_VERSION"].fillna(0).astype(float) == 1]
    for code, m in ref.items():
        if code in dev:
            dev[code.replace("_ID", "")] = dev[code].map(key).map(m)
dev.to_csv(OUT / "devices_dk.csv", index=False)

# 4. Сводка по производителю (по Basic UDI-DI = семейство устройств)
if not dev.empty and {"MF_SRN", "BASIC_UDI"}.issubset(dev.columns):
    d = dev.drop_duplicates(["MF_SRN", "BASIC_UDI"])
    impl = d["IMPLANTABLE"].fillna(0).astype(float) == 1 if "IMPLANTABLE" in d else False
    d = d.assign(IMPL=impl)
    summary = d.groupby("MF_SRN").agg(
        basic_udi_total=("BASIC_UDI", "nunique"),
        implantable=("IMPL", "sum"),
    )
    if {"APPLICABLE_LEGISLATION", "RISK_CLASS"}.issubset(d.columns):
        pivot = d.pivot_table(index="MF_SRN", columns=["APPLICABLE_LEGISLATION", "RISK_CLASS"],
                              aggfunc="size", fill_value=0)
        pivot.columns = [" | ".join(map(str, c)) for c in pivot.columns]
        summary = summary.join(pivot)
    summary = act.merge(summary, left_on="ACTOR_ID", right_index=True, how="left")
else:
    summary = act.copy()
    summary["basic_udi_total"] = 0
    summary["implantable"] = 0

summary.to_csv(OUT / "manufacturers_dk_summary.csv", index=False)
print(f"Готово: {OUT.resolve()}")