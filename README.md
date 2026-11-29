# Relay DK MDR lead research

A lead database of Danish medical-device manufacturers for Relay, an AI tool for MDR / IVDR regulatory documentation.

The pipeline does four things:
1. Pulls Danish actors from EUDAMED.
2. Links them to the Danish company register (CVR) and filters them by status and size.
3. Enriches each company with annual-report data, owners, the managing director and its website.
4. Builds the master table, which is then uploaded to Google Sheets.

Device classes, notified bodies and the other qualitative columns are reviewed by hand in the sheet. The automated steps only collect the evidence for them.

## Structure

```
pipeline/
  config.py                 shared paths (data/ folder, newest snapshot, MDR_TAG)
  01_eudamed_actors.py      EUDAMED Data API -> Danish manufacturers (+ reference lists)
  02_cvr_enrichment.py      EUDAMED actor -> CVR (fixes P-numbers in the VAT field), status, owners
  03_filter_stage1.py       funnel stage 1: active companies, size cap (~3,000 by group)
  04_enrich_extra.py        managing director, owners, latest annual report (Virk XBRL), website, LinkedIn
  05_build_master.py        master table for Google Sheets (second size filter, cleanup)
  06_mdr_class_evidence.py  website / annual-report snippets used to estimate the MDR risk class
  07_nb_scan.py             searches company sites and PDFs for notified-body numbers
data/                       snapshots, raw API caches and outputs. Not in git (contains personal data)
```

## Setup

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

## Run

Every step reads and writes the newest `data/snapshot_YYYY-MM-DD/` folder. Responses are cached in `raw/`, so re-runs are fast.

```bash
python3 pipeline/01_eudamed_actors.py      # creates data/snapshot_<today>/
python3 pipeline/02_cvr_enrichment.py
python3 pipeline/03_filter_stage1.py
python3 pipeline/04_enrich_extra.py
python3 pipeline/05_build_master.py        # -> master_dk.csv, upload to the sheet
```

Optional evidence steps:
- `06_mdr_class_evidence.py`: run after step 05.
- `07_nb_scan.py`: needs `nb_input.csv` with the columns `CVR,url`.

Environment variables:

| Variable | Meaning |
|---|---|
| `MDR_TAG=_roles` | Same chain for PR / AR / IM actors (`actors_dk_roles.csv` → `master_dk_roles.csv`) |
| `MDR_TAG=_large` | Large groups block (`master_dk_large.csv`) |
| `MDR_SNAPSHOT=snapshot_2026-11-16` | Work on a specific snapshot instead of the newest one |

## Known limits

- **EUDAMED devices and certificates.** The official Data API publishes only `/actors` and `/reference`. `/udi` returns 404, and the public portal answers scripts with 429. Devices and notified bodies were therefore filled in by hand for the shortlist. Step 01 retries `/udi` on every run.
- **P-numbers in the VAT field.** The EUDAMED VAT field often holds a 10-digit P-number (a production unit) instead of a CVR. Step 02 resolves it through apicvr.dk `p_units`.
- **Headcount.** CVR headcount covers only the Danish legal entity, not the group. Rows flagged `check group size` need a manual check.
- **Decimals turned into dates.** Uploading a CSV through Google Drive turns decimals such as `1.6` into dates. Rewrite numeric columns as numbers after an upload.

## Data sources

All are public and used without login:
- EUDAMED Data API;
- apicvr.dk (CVR);
- Virk publication index (annual reports);
- company websites.

LinkedIn is not scraped.
