"""
Сборка мастер-таблицы для Google Sheets из companies_dk_extra.csv.

Здесь же второй проход фильтра по численности (потолок ~3 000 по группе):
дочки гигантов, которые видны только через мажоритарного владельца
(Demant, WS Audiology, Koch/Phillips-Medisize), исключаются.

Запуск:  python3 pipeline/05_build_master.py  ->  snapshot_*/master_dk.csv
"""

import re
from pathlib import Path

import pandas as pd
from config import TAG, latest_snapshot


OUT = latest_snapshot()
x = pd.read_csv(OUT / f"companies_dk_extra{TAG}.csv", dtype={"CVR": str, "majority_owner_cvr": str})

GIANT_OWNERS = r"Demant|WS Audiology|Phillips-Medisize Holdings"
INVESTOR = r"invest|capital|venture|fund|fond|partners|bidco|holdco|equity|k/s|growth|eifo|vækstfonden|eksport- og investering"

if TAG != "_large":  # блок крупных групп (решение 24.11) собирается без этого фильтра
    x = x[~x["majority_owner"].fillna("").str.contains(GIANT_OWNERS, case=False)].copy()


def region(z):
    try:
        z = int(float(z))
    except (TypeError, ValueError):
        return None
    if z < 3800:
        return "Hovedstaden"
    if z < 5000:
        return "Sjælland"
    if z < 6900 or 7000 <= z < 7300:
        return "Syddanmark"
    if 7700 <= z < 7800 or z >= 9000:
        return "Nordjylland"
    return "Midtjylland"


def ownership(r):
    t, ctry = r["majority_owner_type"], r["majority_owner_country"]
    if pd.notna(r["majority_owner"]) and t != "PERSON":
        if ctry and ctry != "DK":
            return "Foreign group subsidiary"
        return "DK parent / holding"
    return "Founder / private"


def m(v):
    return round(v / 1e6, 1) if pd.notna(v) and v != 0 else None


x["ownership_type"] = x.apply(ownership, axis=1)
x["investor_signal"] = x["owners"].fillna("").str.contains(INVESTOR, case=False).map({True: "yes", False: ""})
x["decision_center"] = x["ownership_type"].map({"Foreign group subsidiary": "Abroad (check)"}).fillna("Denmark")
x["owner_label"] = x.apply(lambda r: r["majority_owner"] if pd.notna(r["majority_owner"])
                           else (r["owners"].split(" (")[0] + " …" if isinstance(r["owners"], str) and r["owners"] else None), axis=1)
x["flags"] = x["stage1"].str.replace(r"^in:?\s*", "", regex=True)
x["contact_role"] = x["ceo_role"].replace({"ADM. DIR.": "CEO (adm. dir.)", "DIREKTØR": "Director (direktør)"})

JUNK = r"^(Checking your browser|Just a moment|404|Page not found|Access denied|Attention Required|403 Forbidden|WelcomePage|https?://)"
desc = x["web_description"].fillna("").str.replace(r"\s+", " ", regex=True).str.strip()
x["web_description"] = desc.where(~desc.str.contains(JUNK, case=False) & (desc.str.len() >= 25))

master = pd.DataFrame({
    "CVR": x["CVR"],
    "Company": x["cvr_name"].fillna(x["eudamed_name"]),
    "Description": x["web_description"],
    "Website": x["web_final_url"].fillna(x["website"]),
    "LinkedIn (company)": x["linkedin_company"],
    "City": x["city"],
    "Region": x["zipcode"].map(region),
    "Employees (CVR)": x["employees_dk_entity"],
    "Employees (annual report)": x["ar_employees"],
    "Report year": x["ar_period_end"].str[:4],
    "Revenue, DKK m": x["ar_revenue_dkk"].map(m),
    "Gross profit, DKK m": x["ar_gross_profit_dkk"].map(m),
    "Annual report": x["ar_link"],
    "Industry": x["industry_desc"],
    "Owner": x["owner_label"],
    "Ownership type": x["ownership_type"],
    "Owner country": x["majority_owner_country"],
    "Investor signal": x["investor_signal"],
    "Decision center": x["decision_center"],
    "Contact person": x["ceo_name"],
    "Contact role": x["contact_role"],
    "Contact LinkedIn": None,
    "Company email": x["email"],
    "PRRC": x["prrc"],
    "EUDAMED SRN": x["MF_SRN"],
    "Devices": None,
    "MDR status / deadline group": None,
    "Notified body": None,
    "Competitor / tools": None,
    "RA case (a/b/c)": None,
    "Flags": x["flags"],
    "Notes": None,
    "_role": x["role"] if "role" in x else "Manufacturer",
})
master = master.drop_duplicates(["CVR", "_role", "EUDAMED SRN"])
srns = master.groupby(["CVR", "_role"])["EUDAMED SRN"].agg(lambda v: ", ".join(sorted(set(v))))
master = master.drop_duplicates(["CVR", "_role"]).copy()
master["EUDAMED SRN"] = [srns[(c, r)] for c, r in zip(master["CVR"], master["_role"])]
master = master.sort_values(["Employees (CVR)"], ascending=False, na_position="last")
master.to_csv(OUT / f"master_dk{TAG}.csv", index=False)
print(f"Строк: {len(master)}  ->  {OUT / f"master_dk{TAG}.csv"}")
print(master["Ownership type"].value_counts().to_string())
