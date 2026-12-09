-- Run against the migrated Qoyma SQLite database after loading the FBIS demo.
-- Sales are stored in UTC. For the demo dates, +05:00 maps them to the store's
-- local calendar. Queries 2 and 3 cover seven days ending yesterday in that calendar.
-- Select yesterday and 7 days on the dashboard for the same window.
-- To reproduce the screenshot, seed with --end-date 2026-12-02 and replace
-- date('now', '+05:00', '-1 day') with date('2026-12-02') in queries 2 and 3.

-- 1. How much did the store sell each day, and how large was the average basket?
SELECT date(created_at, '+05:00') AS trading_day,
       COUNT(*) AS receipts,
       ROUND(SUM(total_amount), 2) AS revenue_kzt,
       ROUND(AVG(total_amount), 2) AS average_receipt_kzt
FROM store_sale
GROUP BY trading_day
ORDER BY trading_day DESC;

-- 2. What revenue should the manager reconcile per payment method over seven days?
WITH period(end_day) AS (
    VALUES (date('now', '+05:00', '-1 day'))
), payment_totals AS (
    SELECT s.payment_method, COUNT(*) AS receipts, SUM(s.total_amount) AS revenue
    FROM store_sale AS s CROSS JOIN period
    WHERE date(s.created_at, '+05:00') BETWEEN date(period.end_day, '-6 days') AND period.end_day
    GROUP BY s.payment_method
)
SELECT payment_method, receipts, ROUND(revenue, 2) AS revenue_kzt,
       ROUND(100.0 * revenue / NULLIF((SELECT SUM(revenue) FROM payment_totals), 0), 1) AS revenue_share_percent
FROM payment_totals
ORDER BY revenue DESC, payment_method;

-- 3. Which five products sold the most units during the same seven days?
WITH period(end_day) AS (
    VALUES (date('now', '+05:00', '-1 day'))
)
SELECT p.barcode, p.name, ROUND(SUM(i.quantity), 2) AS units_sold,
       ROUND(SUM(i.subtotal), 2) AS revenue_kzt
FROM store_saleitem AS i
JOIN store_product AS p ON p.id = i.product_id
JOIN store_sale AS s ON s.id = i.sale_id
CROSS JOIN period
WHERE date(s.created_at, '+05:00') BETWEEN date(period.end_day, '-6 days') AND period.end_day
GROUP BY p.id, p.barcode, p.name
ORDER BY units_sold DESC, p.name, p.barcode
LIMIT 5;

-- 4. Which products need replenishment review today, and who supplies them?
SELECT p.barcode, p.name, COALESCE(s.name, 'Unassigned') AS supplier,
       p.quantity AS units_on_hand, p.min_quantity AS minimum_units,
       ROUND(p.min_quantity - p.quantity, 2) AS shortfall_units
FROM store_product AS p LEFT JOIN store_supplier AS s ON s.id = p.supplier_id
WHERE p.quantity <= p.min_quantity
ORDER BY shortfall_units DESC, p.name, p.barcode;

-- 5. How much was received and spent per supplier across posted deliveries?
WITH receipt_units AS (
    SELECT stock_receipt_id, SUM(quantity) AS units
    FROM store_stockreceiptitem
    GROUP BY stock_receipt_id
)
SELECT s.name AS supplier, COUNT(*) AS posted_deliveries,
       ROUND(COALESCE(SUM(i.units), 0), 2) AS units_received,
       ROUND(SUM(r.total_amount), 2) AS purchase_cost_kzt
FROM store_stockreceipt AS r
JOIN store_supplier AS s ON s.id = r.supplier_id
LEFT JOIN receipt_units AS i ON i.stock_receipt_id = r.id
WHERE r.posted = 1
GROUP BY s.id, s.name
ORDER BY purchase_cost_kzt DESC, s.name;
