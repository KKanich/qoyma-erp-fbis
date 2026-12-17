# Stock locations and batches

Use the manager or admin account to open **Stock locations** at [the demo route](http://localhost:8788/inventory/locations/). Search by product name or barcode, filter by location, and open a batch row to transfer or count its stock.

- New supplier receipts create distinct batches in **Backroom**. Each batch keeps the expiry on its own receipt line. Move unreserved units to **Sales floor** without changing the product total.
- Desktop and mobile checkout use **Sales floor** only. The register deducts unreserved units from the earliest expiry first (FEFO), including stock dated today. A shortfall rejects the whole sale. Transfer stock and retry the same cart.
- **Alerts → Restock from backroom** lists products whose available floor balance is at or below the product minimum and whose backroom has usable units. The manager badge refreshes every minute while visible and when returning to the tab. Open **Choose batch**, move the physical goods, enter the quantity and select **Move to sales floor**. The list clears that product once the floor rises above the minimum or the usable backroom stock runs out.
- **Low stock** and supplier reorder suggestions use the available total in both locations. A transfer changes the location balances and leaves the store total unchanged.
- Existing reservations remain protected in the inventory ledger. In-store sales consume stock immediately.
- Low-stock alerts, forecasts, and reorder suggestions use unexpired, unreserved units. Stock locations also shows physical stock. Batches with no expiry stay visible in physical counts and have zero sellable units.
- Migration carries the existing SKU quantity into a Sales floor opening batch and carries over its recorded date as provisional. It restores reservations for existing Paid orders so their book stock stays the same. Check opening quantities, locations, and dates against a physical inventory before operational use.

Open **Replenishment → Batch expiry forecast** as a manager to see which batches may still have stock left at expiry. The forecast looks through the next seven days, uses Extra Trees to predict daily sales from completed trading days, and accounts for sales already recorded today. It assumes that staff move earlier-expiring backroom batches onto the floor in time to meet demand. A batch needs at least 42 completed days of product sales history to receive an estimate.

To try the forecast, find a product with a result on **Demand forecast**. Receive a batch of that product with an expiry of today or tomorrow and more units than the forecast expects to sell before expiry. Reopen **Replenishment** and follow the product link to review the batch in **Stock locations**.

For the phone camera, follow the [Android and iPhone scanning tutorial](mobile-scanning.md).

## Check a transfer and a sale

Use the [Windows launcher](../README.md#run-locally-on-windows) with a fresh database. For phone scanning, use `.\Start-Demo.ps1 -DatabaseName stock-demo.sqlite3` so both servers open the same database.

1. As `manager`, note the on-hand and available totals for a product with unreserved backroom stock. Transfer one unit to the sales floor. The location balances change and both totals stay the same.
2. As `cashier`, sell one pack of **Rice 1kg** at the register. Use a fresh sample database where the rice starts one unit above its minimum.
3. As `manager`, check that the physical count and available balance for rice both fell by one. The daily report should flag rice as low stock.

## Click & Collect

An unpaid order holds no stock. Approval of the simulated payment posts one sale and reserves sellable batches in expiry order across both locations. The reservation reduces available and book stock. Register sales use only unreserved floor stock. Transfers leave reserved quantities behind.

Staff check each batch and location before marking it ready. If an allocation expires, review the refreshed list before packing. Packing removes the reserved physical stock and closes the reservations. Match the name and order number at the store counter before confirming collection. Collection records the timestamp without another stock or sales change. Earlier delivery orders remain read-only.
