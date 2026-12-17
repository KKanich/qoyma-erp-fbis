# Qoyma ERP

Qoyma is a Django and SQLite application for a grocery store. Customers order online and collect purchases at the counter. Cashiers handle pickups and in-store sales. Managers track inventory, customer history, replenishment and sales forecasts.

## Run locally on Windows

Install Python 3.11 or later. Open PowerShell in the folder containing `manage.py` and run these commands.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\Start-Demo.ps1
```

The [launcher](Start-Demo.ps1) creates or reuses `click-collect-demo.sqlite3`, runs migrations and starts Django on port **8788**. The sample store, Bereke Market, uses synthetic sales and simulated payments. Keep these shared credentials on a local test machine.

On a fresh database, all three accounts use the password `Bereke-Shop-2026`. Use separate browser profiles to switch between roles or sign out before changing accounts.

| Role | Username | Start here |
| --- | --- | --- |
| Customer | `aruzhan.sapar` | [Shop](http://localhost:8788/shop/) |
| Cashier | `cashier` | [Pickup orders](http://localhost:8788/shop/fulfillment/) |
| Manager | `manager` | [Daily report](http://localhost:8788/report/) |

Stop the server with **Ctrl+C**. Run `.\Start-Demo.ps1` again to keep the same data. To start fresh, choose an unused filename, for example `.\Start-Demo.ps1 -DatabaseName fresh-store.sqlite3`.

See [local development](docs/local-development.md) for manual setup, staff accounts, backups and recovery.

For a phone on the same private network, run `.\Start-Demo.ps1 -Address 192.168.1.20` and open `http://192.168.1.20:8788/shop/` on the phone. Replace the example address in both places with your computer’s private IPv4 address.

For a phone camera, follow the [HTTPS scanner setup](docs/mobile-scanning.md). The scanner uses `stock-demo.sqlite3`. Start the desktop app with `.\Start-Demo.ps1 -DatabaseName stock-demo.sqlite3` to share inventory with the scanner.

## How pickup orders affect stock

On a fresh database, search for **Rice 1kg** in [Stock locations](http://localhost:8788/inventory/locations/?q=4870000000203). Available stock starts one unit above the minimum. Follow one order to see when each count changes.

| Step | Action | Inventory effect |
| --- | --- | --- |
| Place an order | As the customer, add one pack and select **Place order**. | An unpaid order holds no stock. |
| Pay | Select **Approve test payment** and note the order number. | The sale is recorded. One pack is reserved. Physical stock stays the same and available stock falls to the minimum. |
| Prepare | As the cashier, check **Reserved stock to pick**, pick the indicated batch and select **Ready for pickup**. | Physical stock falls by one. The reservation clears and available stock stays the same. |
| Hand over | Match the customer and order number, then select **Confirm collection**. | The order becomes **Collected**. Stock and sales stay unchanged. |

Managers can review the order in **Customers** and the low-stock alert on the [daily report](http://localhost:8788/report/). The sample customer belongs to the Regulars group, which receives a 5% discount on new pickup orders.

## Checkout and replenishment

- **In-store sales** use unreserved sales-floor batches in first-expired, first-out (FEFO) order. Pickup orders can reserve stock in either location.
- **Quantities** are whole pieces for sealed packages. Loose goods use kilograms or liters in steps of 0.01.
- **Restocking** moves goods from the backroom to the sales floor. Open **Alerts → Restock from backroom**, choose a batch and transfer one unit. The store total stays the same.
- **Purchasing** uses available stock across both locations. Open [Replenishment](http://localhost:8788/inventory/replenishment/) to review reorder suggestions and batches at risk of expiring.

The [stock guide](docs/stock-locations.md) explains how reservations, transfers and expiry dates affect availability.

## Demand forecasting

Open **Daily report → Demand forecast** as a manager. Qoyma trains an Extra Trees regression model for each product with at least 42 days of sales history. It uses weekday, recent sales and changes in demand to predict the next 14 days. Expand the comparison table to see how the model performed against two simpler methods on held-out sales.

The [forecast guide](docs/demand-forecast.md) explains the 16 inputs, training, accuracy and limitations. To reproduce the comparison, open a second PowerShell window in the project folder. Set the database name to match the one you started.

```powershell
$env:SECRET_KEY = & .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(50))"
$env:QOYMA_DB_PATH = 'click-collect-demo.sqlite3'
.\.venv\Scripts\python.exe manage.py evaluate_demand --validation
.\.venv\Scripts\python.exe manage.py evaluate_demand
```

## Tests

Run the Django tests first. The browser tests also require Playwright and Chromium.

```powershell
$env:SECRET_KEY = & .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(50))"
.\.venv\Scripts\python.exe manage.py test store
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe manage.py test qa
```
