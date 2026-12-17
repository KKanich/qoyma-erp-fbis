# Local ERP development

Use this setup for a staff-only development database with sample sales and your own passwords. For customer pickup orders and simulated payments, use the [Click & Collect launcher](../README.md#run-locally-on-windows).

## Run locally

Start in the repository root. The commands below use `db.sqlite3` unless `QOYMA_DB_PATH` overrides it. Choose a new database for these sample records.

Use Python 3.11 or newer. Create a virtual environment with `python -m venv .venv`, then activate it with `.\.venv\Scripts\Activate.ps1` in PowerShell or `source .venv/bin/activate` on macOS and Linux.

Install the dependencies with `python -m pip install -r requirements.txt`. If `.env` is missing, copy `.env.example` to `.env`. Generate a key with `python -c "import secrets; print(secrets.token_urlsafe(50))"` and set it as `SECRET_KEY` in `.env`.

```sh
python manage.py migrate
python manage.py seed_fbis_demo
python manage.py changepassword admin
python manage.py changepassword manager
python manage.py changepassword cashier
python manage.py runserver --insecure
```

Open [the app](http://127.0.0.1:8000/) and sign in with one of the accounts above. The synthetic demo loads 70 completed trading days ending yesterday into a fresh database. An identical rerun keeps the existing data. To reproduce a specific reporting period, start with a fresh database and use `python manage.py seed_fbis_demo --end-date 2026-12-02`.

## Check sales and inventory

1. Sign in as `cashier` and post a barcode sale. Compare the resulting balance and audit entry as `manager`.
2. Open the [sales dashboard](http://127.0.0.1:8000/report/) as `manager`. Use a 7-day period ending on the last seeded day. The sales cards follow that period, the low-stock card shows current inventory, and exports cover the selected end date.
3. Open [Demand forecast](http://127.0.0.1:8000/report/forecast/) and choose a product such as Rice 1kg. Compare Extra Trees with both baselines using holdout MAE. See [the model guide](demand-forecast.md). The forecast estimates units sold from completed days. A manager decides whether and how much to reorder.

The fixture is in [seed/fbis_sales.csv](../seed/fbis_sales.csv). Open the migrated SQLite database with [the five business queries](business_queries.sql) in a SQLite viewer. The seven-day queries end on the most recent completed trading day. Select that same end date on the dashboard for a comparison.

## Barcode scanners

For a USB or Bluetooth scanner, use keyboard mode with an Enter suffix. Focus the barcode field in checkout or on the Django admin receipt form, then scan a product. You can also type the barcode and press Enter, or use **Scan** at desktop checkout to open the camera.

From **Receive stock**, choose **Open receipt scanner**. To use a phone camera, click **Connect phone**, scan the pairing QR code, and sign in on the phone with the same account. Keep the receipt tab open while scanning. The phone must be able to open the link over trusted HTTPS. If the desktop URL differs from the phone URL, set `SCANNER_PUBLIC_BASE_URL` to the phone's HTTPS origin for this same Qoyma installation.

### Phone camera on a local network

1. Connect the phone and computer to the same network. Find the computer's LAN IPv4 address with `ipconfig` on Windows, Network settings on macOS, or `ip -4 addr` on Linux. Use the address of the connected adapter. Replace `192.168.1.50` below with that address.
2. Run `python manage.py setup_scanner_tls --host 192.168.1.50`. The command uses OpenSSL from `PATH` or a standard Git for Windows installation. You can supply an executable path with `--openssl`.
3. Transfer `.scanner-tls/public/qoyma-local-ca.cer` to the phone. On iPhone, install the downloaded certificate profile and enable full trust for **Qoyma Local Scanner CA** in **Settings → General → About → Certificate Trust Settings**. On Android, install it as a **CA certificate** under **Settings → Security & privacy → Encryption & credentials → Install a certificate**. The menu location varies by device. [Apple certificate trust instructions](https://support.apple.com/en-us/102390)
4. Add the LAN address to `ALLOWED_HOSTS` in `.env`, for example `ALLOWED_HOSTS=127.0.0.1,localhost,192.168.1.50`. Set `SCANNER_PUBLIC_BASE_URL=https://192.168.1.50:8443`.
5. Restart the regular local server for your desktop and run `python manage.py runscanner_tls 192.168.1.50:8443` in a second terminal. Open the receipt on your desktop at `http://127.0.0.1:8000/`. The pairing QR code sends the phone to the HTTPS server. If the phone cannot reach it, check that your firewall allows inbound TCP port 8443 on your private network.

If the LAN IP changes or the server certificate expires, rerun `setup_scanner_tls` with the current LAN IP and restart `runscanner_tls`. The command reuses the existing local CA. Use these commands for local development. For a hosted installation, use its trusted HTTPS certificate.

## Check and test

```sh
python manage.py check
python manage.py test store
```

For the Chromium browser suite, install `requirements-test.txt`, run `python -m playwright install chromium`, then run `python manage.py test qa.test_browser`.

## Database backup and recovery

Run `python manage.py backup_db` to create a verified snapshot in `backup/`. For a recovery drill, run `python manage.py restore_db backup/snapshot.sqlite3 --target backup/recovery-drill.sqlite3` with the name of an existing snapshot. The command restores into a new file that can be inspected separately.

For an offline recovery, stop every process using the database, preserve `db.sqlite3` and any SQLite sidecar files together, and install the verified restore. Check migrations before restarting the app.
