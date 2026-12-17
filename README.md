# Qoyma ERP final exam — Click & Collect

Qoyma connects in-store pickup orders, checkout, inventory, fulfillment, CRM, and management reporting in one Django app and SQLite database. Customers collect orders at the Bereke Market counter. Alan supermarket is the business case. Bereke is the synthetic one-store demo.

## Open the demo

From the unpacked folder, use Python 3.11+ and Windows PowerShell.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\final_exam\Start-Demo.ps1
```

The launcher migrates and seeds `click-collect-demo.sqlite3` and starts the demo on port **8788**. Use separate browser profiles or sign out between roles. All three demo accounts use `Bereke-Shop-2026`.

| Role | Username | Open |
| --- | --- | --- |
| Customer | `aruzhan.sapar` | [Shop](http://localhost:8788/shop/) |
| Cashier | `cashier` | [Pickups](http://localhost:8788/shop/fulfillment/) |
| Manager | `manager` | [Dashboard](http://localhost:8788/report/) |

For a clean rehearsal, stop the server and rerun `.\final_exam\Start-Demo.ps1 -DatabaseName rehearsal.sqlite3` with a new SQLite filename. For a phone on the same private network, add `-Address 192.168.1.20`, replacing the address with your computer’s private IPv4, and open `http://192.168.1.20:8788/shop/` on the phone. A phone-sized desktop window also works. Standard browser checkout needs no camera. Camera scanning has an optional [HTTPS setup](docs/mobile-scanning.md).

## Rehearse the order and stock decisions

1. As the manager, open [Stock locations](http://localhost:8788/inventory/locations/?q=4870000000203). Record **Rice 1kg** on-hand and available totals across both locations. On a fresh demo they match, with zero reserved. On the [Products page](http://localhost:8788/products/?q=4870000000203), confirm that available stock starts one unit above its minimum. The opening count can vary by date.
2. As the customer, search for **Rice 1kg** and add one unit. Select **Place order**, then **Approve test payment**. The Regulars discount applies automatically and the test total is **655.50 ₸**. Note the order number. Refresh the manager’s stock view to see the same **on-hand** count, **1 reserved**, and **available stock at the minimum**. [Current low stock](http://localhost:8788/report/) now includes Rice.
3. As the cashier, open the matching order, read the batch and location in **Reserved stock to pick**, then select **Ready for pickup**. On-hand stock falls by one and the reservation returns to zero. Available stock stays at the minimum. Refresh the customer order and check **Ready for pickup**. Match the name and order number at the counter, hand over the bag, select **Confirm collection** and refresh the customer screen to see **Collected**.
4. As the manager, open [Replenishment](http://localhost:8788/inventory/replenishment/#batch-expiry). Under **Batch expiry forecast**, find the **Water 1.5L** batch due tomorrow and read **Projected units left at expiry**. Open that batch through its product link. In its **Backroom** row, enter **1** and select **Move to sales floor**. Filter **All locations** to see the same batch in both locations and confirm that total availability is unchanged.

5. As the manager, check **Customers** for the shopper’s group and order history. On **Daily report**, check the four sales indicators and the new low-stock alert. Use **Replenishment** to review Rice’s reorder quantity and follow its link to compare forecast errors.

Register sales use the earliest unexpired, unreserved sales-floor batches. **Alerts** shows managers which items need a backroom transfer. Pickup orders can reserve stock in either location. Sealed packages require whole pieces. Loose goods use kg or L in increments of 0.01. The register and pickup orders share stock and sales.

Test payment is simulated. The [stock guide](docs/stock-locations.md) explains the reservation and expiry rules.

## Machine learning

Open **Daily report → Demand forecast**. A product-specific Extra Trees regressor learns from completed sales and predicts daily demand for ordering and batch expiry. Expand the 14-day test table to compare it with two benchmarks. The [model guide](docs/demand-forecast.md) explains the 16 inputs, training, accuracy and limitations.

For a command-line comparison after starting the demo, use a second PowerShell window in the unpacked folder, pointing to the same demo database.

```powershell
$env:SECRET_KEY = & .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(50))"
$env:QOYMA_DB_PATH = 'click-collect-demo.sqlite3'
.\.venv\Scripts\python.exe manage.py evaluate_demand --validation
.\.venv\Scripts\python.exe manage.py evaluate_demand
```

## Tests and presentation

```powershell
$env:SECRET_KEY = & .\.venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(50))"
.\.venv\Scripts\python.exe manage.py test store
.\.venv\Scripts\python.exe -m pip install -r requirements-test.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe manage.py test qa
```

- [Three-slide presentation](final_exam/Qoyma_Final_Exam.pptx)
- [Ten-minute defense guide](final_exam/DEFENSE.md)
- [Team contribution sheet](final_exam/TEAM_CONTRIBUTIONS.pdf)
