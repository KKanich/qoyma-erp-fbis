# Qoyma ERP

Qoyma ERP is a Django and SQLite application for grocery-store checkout, supplier receiving, stock control, sales reporting, and staff administration.

## Run locally

Use Python 3.11 or newer. Create a virtual environment with `python -m venv .venv`, then activate it with `.\.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` on macOS and Linux.

Install the dependencies with `python -m pip install -r requirements.txt`. If `.env` is missing, copy `.env.example` to `.env`. Generate a key with `python -c "import secrets; print(secrets.token_urlsafe(50))"` and set it as `SECRET_KEY` in `.env`.

```sh
python manage.py migrate
python manage.py seed_fbis_demo
python manage.py changepassword admin
python manage.py changepassword manager
python manage.py changepassword cashier
python manage.py runserver
```

Open [the app](http://127.0.0.1:8000/) and sign in with one of the accounts above. The synthetic demo loads 70 completed trading days ending yesterday into a fresh database. An identical rerun keeps the existing data. For the report snapshot, start with a fresh database and use `python manage.py seed_fbis_demo --end-date 2026-12-02`.

## FBIS demonstration

1. Sign in as `cashier` and post a barcode sale. Compare the resulting balance and audit entry as `manager`.
2. Open the [sales dashboard](http://127.0.0.1:8000/report/) as `manager`. Use a 7-day period ending on the last seeded day. The sales cards follow that period, the low-stock card shows current inventory, and exports cover the selected end date.
3. Open [Demand forecast](http://127.0.0.1:8000/report/forecast/) and choose a product such as Rice 1kg. Compare the weekday model with the baseline using holdout MAE. The forecast estimates units sold from completed days. A manager decides whether and how much to reorder.

The fixture is in [seed/fbis_sales.csv](seed/fbis_sales.csv). Open the migrated SQLite database with [the five business queries](docs/business_queries.sql) in a SQLite viewer. The seven-day queries end on the most recent completed trading day. Select that same end date on the dashboard for a comparison. The [dashboard screenshot](fbis/evidence/dashboard.png) and [forecast screenshot](fbis/evidence/forecast.png) use the fixed synthetic snapshot.

The [endterm report](fbis/Qoyma_FBiz_Endterm_Report_Weeks_14-15.docx) includes the design and business case. The [seven-minute defense guide](fbis/DEFENSE.md) and [version history](fbis/VERSION_HISTORY.md) accompany the prototype.

## Store workflows

| Role | Workflows |
| --- | --- |
| Cashier | Barcode checkout and the in-app user guide |
| Manager | Checkout, product catalog, supplier receiving, stock adjustments, audit history, and sales reports |
| Admin | Manager workflows, staff accounts, and role assignments |

The in-app guide is available at `/help/`. The Django admin receipt form supports a keyboard barcode scanner and phone pairing. The phone camera uses a trusted HTTPS origin. See the scanner settings in `.env.example`.

## Check and test

```sh
python manage.py check
python manage.py test store
```

For the Chromium browser suite, install `requirements-test.txt`, run `python -m playwright install chromium`, then run `python manage.py test qa.test_browser`.

## Database backup and recovery

Run `python manage.py backup_db` to create a verified snapshot in `backup/`. For a recovery drill, run `python manage.py restore_db backup/snapshot.sqlite3 --target backup/recovery-drill.sqlite3` with the name of an existing snapshot. The command restores into a new file that can be inspected separately.

For an offline recovery, stop every process using the database, preserve `db.sqlite3` and any SQLite sidecar files together, and install the verified restore. Check migrations before restarting the app.
