# Government Statistics Vintage Tracker

**Capturing the numbers before they silently change.**

A fully automated system that takes daily snapshots of 35 US federal data series and logs when agencies silently revise historical figures.

📊 **[View Live Dashboard →](https://abhisek077.github.io/govt-stats-tracker/)**

---

## Why This Exists

Government agencies routinely revise published statistics — unemployment rates, poverty figures, mortality counts, pollution data — without changelog or notification. These "silent revisions" shift federal funding allocations, change policy conclusions, and alter historical narratives.

The Philadelphia Fed's real-time dataset and the St. Louis Fed's [ALFRED](https://alfred.stlouisfed.org/) keep old versions of many economic series, including some state series such as GDP. This project adds a daily record of public health, environment, housing and school-district data, next to state and metro economic series.

This project fills that gap with a $0-cost automated system that runs daily on GitHub Actions.

---

## What's Tracked

35 data series across 6 federal agencies. "5 states" means California, Florida, Illinois, New York and Texas.

| Agency | Series | Feeds | What is collected |
|--------|--------|-------|-------------------|
| **BLS** | State unemployment rate (LAUS) | 5 | 5 states, monthly, seasonally adjusted |
| **BLS** | State nonfarm payroll (CES) | 5 | 5 states, monthly, seasonally adjusted |
| **BLS** | Metro CPI | 4 | Chicago, Los Angeles, New York and Washington, not seasonally adjusted |
| **BEA** | State real GDP | 5 | 5 states, quarterly, all industries together |
| **BEA** | State personal income | 5 | 5 states, yearly total |
| **Census** | ACS poverty | 1 | All states, 2023 |
| **Census** | ACS median household income | 1 | All states, 2023 |
| **Census** | SAIPE poverty rates | 1 | All states, 2023 |
| **Census** | SAIPE school-district child poverty | 1 | Unified districts in 5 states, 2023 |
| **CDC** | Provisional drug overdose deaths | 1 | All states, 5,000 rows from the two most recent years |
| **CDC** | COVID-19, flu and pneumonia deaths | 1 | The full table: all states, by week, month, year and total |
| **CDC** | BRFSS behavioral risk estimates | 1 | All states, results for all adults, 2021 onward (not the splits by age, sex, race, income and education) |
| **EPA** | AQS PM2.5 annual summary | 1 | California monitors, 2023 |
| **EPA** | TRI facilities | 1 | About 100 California facilities: names and contacts, not release amounts |
| **HUD** | Fair Market Rents | 1 | California counties and metro areas |
| **HUD** | Fair Market Rents state list | 1 | State names and codes, no rents |

---

## Data Rescue

`scripts/rescue_food_insecurity.py` is a one-time script to download the **CPS Food Security Supplement** from the Census API. In September 2025 USDA ended the household food security report built on it. The script has not been run here yet, so this repo does not hold that data.

---

## How It Works

```
Daily, scheduled for 07:00 UTC (GitHub often starts it hours later)
    ↓
Poll all 35 series via their public JSON APIs
    ↓
Reject errors, empty replies and partial replies
    ↓
Compare each response against the last good vintage, record by record
    ↓
If a published number changed → log to revision_log.csv
If anything changed → log to change_log.csv with its kind
    ↓
Save new vintage snapshot (data/vintages/{series}/{date}.json)
    ↓
Regenerate public dashboard (docs/index.html)
    ↓
Commit everything back to repo
```

Every vintage is preserved forever in git history.

---

## Setup (Fork This)

### 1. Fork the repo

### 2. Get free API keys

| Key | Where | Required? |
|-----|-------|-----------|
| `BLS_API_KEY` | [bls.gov/developers](https://www.bls.gov/developers/home.htm) | Optional (increases rate limit from 25→500/day) |
| `BEA_API_KEY` | [apps.bea.gov/API/signup](https://apps.bea.gov/API/signup/) | Required for BEA series |
| `CENSUS_API_KEY` | [api.census.gov](https://api.census.gov/data/key_signup.html) | Required for Census series |
| `EPA_AQS_EMAIL` | [aqs.epa.gov](https://aqs.epa.gov/aqsweb/documents/data_api.html) | Required for EPA AQS |
| `EPA_AQS_KEY` | Same as above | Required for EPA AQS |
| `HUD_API_TOKEN` | [huduser.gov](https://www.huduser.gov/portal/dataset/fmr-api.html) | Required for HUD series |

### 3. Add keys as GitHub Secrets
`Settings → Secrets and variables → Actions → New repository secret`

### 4. Enable GitHub Pages
`Settings → Pages → Source: Deploy from branch → main /docs`

### 5. Run it once manually
`Actions → Daily Stats Tracker → Run workflow`

---

## Repository Structure

```
├── .github/workflows/
│   └── daily_track.yml          # Automated daily schedule
├── scripts/
│   ├── tracker.py               # Core: fetch, diff, log
│   ├── generate_dashboard.py    # Builds public HTML dashboard
│   ├── recount.py               # Rebuilds both logs from saved vintages
│   └── rescue_food_insecurity.py # One-time data rescue (not run yet)
├── tests/                       # python -m unittest discover tests
├── data/
│   ├── vintages/                # Every snapshot, organized by series/date
│   │   ├── bls_laus_LASST060000000000003/
│   │   │   ├── 2026-05-08.json
│   │   │   ├── 2026-05-09.json
│   │   │   └── ...
│   │   └── ...
│   ├── revision_log.csv         # Published numbers that were changed
│   ├── change_log.csv           # Every change, including new months and labels
│   ├── meta.json                # Run counts, start date
│   └── latest_summary.json      # Most recent poll results
└── docs/
    └── index.html               # Public dashboard (GitHub Pages)
```

---

## Correction, 24 December 2026

Until this date the log claimed 201 revisions. A recount from the saved vintages found **76**. The other 125 were new months being added (69), notes, labels or contact details changing (42), empty or partial replies and the recovery after them (12), and yearly rollovers of the data window (2). The old comparison matched records by their position in the list, so one new month looked like dozens of changes. Both logs have been rebuilt with `scripts/recount.py`; the original log is in git history.

The 10 BEA files saved on 8 May 2026 held an error message, not data, and have been removed. State GDP, personal income and EPA air-quality data were first collected on 24 December 2026, so there are no earlier vintages of those 11 series. Feeds that return no data are now listed on the dashboard with the reason.

Until this date the CDC COVID-19, flu and pneumonia feed read only the first 2,000 rows of its table: weekly figures for the United States and five states (Alabama, Alaska, Arizona, Arkansas and California). It now reads the whole table. Revisions to the other rows before then were not captured.

Until 25 December 2026 the BRFSS feed read only the first 5,000 rows it was sent, at times covering just Wisconsin and Wyoming. It now reads the results for all adults in every state. On the same date the comparison stopped counting a number resent with rounding noise (68.9 as 68.89999999999999) as changed. This lowered the counts inside four entries; the total of 76 did not change.

This README also listed series that were never collected (QCEW, county population estimates, homeless counts, and industry or county detail). Those have been removed.

---

## Methodology

- **Polling frequency:** Daily for every series
- **Comparison method:** SHA-256 hash of canonicalized JSON for fast unchanged detection; changed data is matched record by record (same place, same period, same measure). A change counts as a revision only if a number already published for a record is different
- **Vintage preservation:** Every snapshot is saved as a dated JSON file. Git history provides an additional layer of provenance
- **Changes to the method:** Changes to what is polled or how it is compared are documented in commit messages, and corrections are listed above

---

## Citation

If you use this data in research, journalism, or policy work, please cite:

> Gupta, A. (2026). Government Statistics Vintage Tracker (v1.0.0) [Dataset].
> Zenodo. https://doi.org/10.5281/zenodo.20091343

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.20091343.svg)](https://doi.org/10.5281/zenodo.20091343)

## License

Code: MIT. Data: Public domain (all source data is US government work).

---

*This project is not affiliated with any federal agency. All data is fetched from publicly available government APIs.*
