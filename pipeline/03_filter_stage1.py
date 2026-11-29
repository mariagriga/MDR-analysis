"""
Воронка, этап 1: дешёвые фильтры по CVR (статус + размер).

Ориентир по размеру: компания (группа целиком) примерно до 2 000 сотрудников,
то есть в разы меньше Coloplast. CVR даёт только численность датского юрлица,
поэтому:
  * GROUP_TOO_BIG — ручной список групп, которые заведомо > MAX_EMP по миру
    (юрлицо в Дании может быть меньше, но решение принимает большая группа);
  * компании с датским юрлицом >= CHECK_FROM или с владельцем-компанией из-за рубежа
    получают пометку "проверить размер группы" (годовой отчёт / сайт).

Параметры меняются одним числом ниже.
Запуск:  python3 pipeline/03_filter_stage1.py   ->  snapshot_*/companies_dk_stage1.csv
"""

from pathlib import Path
import pandas as pd
from config import TAG, latest_snapshot


MAX_EMP = 3000      # верхняя граница численности (группа), решение 19.11: потолок ~3 000
MIN_EMP = 0         # нижняя граница (датское юрлицо); 0 = не отсекать микрокомпании
CHECK_FROM = 250    # с этого размера датского юрлица проверяем размер группы вручную

# Группы, заведомо крупнее MAX_EMP по миру (дополняйте по мере проверки)
GROUP_TOO_BIG = {
    "24256790": "Novo Nordisk",
    "69749917": "Coloplast",
    "42334219": "Demant (Oticon)",
    "55082715": "GN Group",
    "27509185": "Danaher (Radiometer)",
    "15771100": "WS Audiology",
    "83742313": "Cook Medical",
    "16313440": "Ferring",
    "64153315": "Convatec (Unomedical)",
    "63644919": "Ambu",
    # дочерние компании глобальных групп
    "39582910": "Thermo Fisher (NUNC)",
    "15111283": "Ottobock (Sahva)",
    "15731176": "GE HealthCare (BK Medical)",
    "34094810": "Hollister (Dansac)",
    "55359210": "Tetra Laval",
    "26132649": "Canon (NRT)",
    "25876121": "Canon",
    "25281675": "Atlas Copco (Oxymat)",
    # импортёры / уполномоченные представители — дочки глобальных групп (выгрузка PR/AR/IM, 20.11)
    "70979217": "GE HealthCare",
    "26527791": "GE HealthCare",
    "31088798": "Danaher (Beckman Coulter)",
    "21852902": "Agilent",
    "38251120": "Sysmex",
    "39059126": "Bio-Rad",
    "20940778": "Thermo Fisher",
    "84786217": "Carl Zeiss",
    "43253018": "Philips",
    "88578228": "Siemens Healthineers",
    "30815386": "Huawei",
    "25392620": "Epic Systems",
    "61016317": "Reckitt",
    "13613575": "Specsavers (Louis Nielsen)",
    "33992653": "Specsavers",
    "20678232": "Phoenix Group (Nomeco)",
    "13093032": "Diploma plc (Simonsen & Weel)",
}
DEAD = ("OPLØST", "KONKURS", "TVANGS", "OPHØRT")

OUT = latest_snapshot()
c = pd.read_csv(OUT / f"companies_dk{TAG}.csv", dtype={"CVR": str})

st = c["cvr_status"].fillna("").str.upper()
emp = c["employees_dk_entity"]


def verdict(r, dead, e):
    if r["cvr_match"].startswith("name_only"):
        return "check: CVR match unreliable"
    if dead:
        return "out: dissolved/bankrupt"
    if r["CVR"] in GROUP_TOO_BIG:
        return f"out: group > {MAX_EMP} ({GROUP_TOO_BIG[r['CVR']]})"
    if pd.notna(e) and e > MAX_EMP:
        return f"out: > {MAX_EMP} employees"
    if pd.notna(e) and e < MIN_EMP:
        return f"out: < {MIN_EMP} employees"
    if (pd.notna(e) and e >= CHECK_FROM) or (r["owner_foreign"] and r["owner_is_company"]):
        return "in: check group size"
    if pd.isna(e):
        return "in: headcount unknown"
    return "in"


c["stage1"] = [verdict(r, any(d in s for d in DEAD), e) for (_, r), s, e in zip(c.iterrows(), st, emp)]
c["stage1_params"] = f"MAX_EMP={MAX_EMP}; MIN_EMP={MIN_EMP}; CHECK_FROM={CHECK_FROM}"
c.to_csv(OUT / f"companies_dk_stage1{TAG}.csv", index=False)          # все 413, с причиной в stage1
passed = c[c["stage1"].str.startswith("in")].sort_values("employees_dk_entity", ascending=False)
passed.to_csv(OUT / f"companies_dk_stage1_passed{TAG}.csv", index=False)  # только прошедшие

print(c["stage1"].value_counts().to_string())
print(f"\nПроходят дальше: {c['stage1'].str.startswith('in').sum()} из {len(c)}")
print(f"Сохранено: {OUT / f"companies_dk_stage1{TAG}.csv"}")
