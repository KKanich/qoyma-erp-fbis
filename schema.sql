-- Application schema overview. Use Django migrations to initialize the running application.
CREATE TABLE IF NOT EXISTS store_user (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username VARCHAR(150) NOT NULL UNIQUE,
    password VARCHAR(128) NOT NULL,
    role VARCHAR(20) NOT NULL CHECK (role IN ('Admin', 'Manager', 'Cashier', 'Customer'))
);

CREATE TABLE IF NOT EXISTS store_category (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(100) NOT NULL UNIQUE,
    name_ru VARCHAR(100) NOT NULL DEFAULT '',
    name_kk VARCHAR(100) NOT NULL DEFAULT '',
    description TEXT
);

CREATE TABLE IF NOT EXISTS store_supplier (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name VARCHAR(150) NOT NULL,
    phone VARCHAR(30) NOT NULL,
    email VARCHAR(254),
    lead_time_days INTEGER NOT NULL DEFAULT 3 CHECK (lead_time_days >= 1)
);

CREATE TABLE IF NOT EXISTS store_product (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    barcode VARCHAR(13) NOT NULL UNIQUE CHECK (length(barcode) = 13),
    name VARCHAR(200) NOT NULL,
    name_ru VARCHAR(200) NOT NULL DEFAULT '',
    name_kk VARCHAR(200) NOT NULL DEFAULT '',
    category_id INTEGER NOT NULL,
    supplier_id INTEGER,
    unit VARCHAR(3) NOT NULL DEFAULT 'pcs' CHECK (unit IN ('pcs', 'kg', 'L')),
    sale_price DECIMAL(10, 2) NOT NULL CHECK (sale_price > 0),
    quantity DECIMAL(10, 2) NOT NULL CHECK (quantity >= 0 AND (unit <> 'pcs' OR quantity = ROUND(quantity))),
    min_quantity DECIMAL(10, 2) NOT NULL DEFAULT 5.00 CHECK (min_quantity >= 0 AND (unit <> 'pcs' OR min_quantity = ROUND(min_quantity))),
    expiry_date DATE NOT NULL,
    FOREIGN KEY (category_id) REFERENCES store_category(id) ON DELETE RESTRICT,
    FOREIGN KEY (supplier_id) REFERENCES store_supplier(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS store_sale (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cashier_id INTEGER,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    total_amount DECIMAL(12, 2) NOT NULL DEFAULT 0.00,
    payment_method VARCHAR(20) NOT NULL CHECK (payment_method IN ('Cash', 'Kaspi_QR', 'Card', 'Test_Card')),
    FOREIGN KEY (cashier_id) REFERENCES store_user(id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS store_saleitem (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sale_id INTEGER NOT NULL,
    product_id INTEGER NOT NULL,
    quantity DECIMAL(10, 2) NOT NULL CHECK (quantity > 0),
    unit_price DECIMAL(10, 2) NOT NULL CHECK (unit_price > 0),
    subtotal DECIMAL(12, 2) NOT NULL,
    discount DECIMAL(12, 2) NOT NULL DEFAULT 0,
    FOREIGN KEY (sale_id) REFERENCES store_sale(id) ON DELETE CASCADE,
    FOREIGN KEY (product_id) REFERENCES store_product(id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS store_customerprofile (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE REFERENCES store_user(id) ON DELETE CASCADE,
    "group" VARCHAR(10) NOT NULL DEFAULT 'standard' CHECK ("group" IN ('standard', 'regulars'))
);

CREATE TABLE IF NOT EXISTS store_order (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    customer_id INTEGER NOT NULL REFERENCES store_user(id) ON DELETE RESTRICT,
    sale_id INTEGER UNIQUE REFERENCES store_sale(id) ON DELETE RESTRICT,
    status VARCHAR(10) NOT NULL DEFAULT 'placed',
    subtotal DECIMAL(12, 2) NOT NULL,
    discount DECIMAL(12, 2) NOT NULL DEFAULT 0,
    total_amount DECIMAL(12, 2) NOT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    paid_at DATETIME,
    packed_at DATETIME,
    delivered_at DATETIME,
    is_pickup BOOLEAN NOT NULL DEFAULT TRUE,
    collected_at DATETIME,
    CONSTRAINT order_fulfillment_valid CHECK (
        (status = 'collected' AND is_pickup AND sale_id IS NOT NULL AND paid_at IS NOT NULL
         AND packed_at IS NOT NULL AND collected_at IS NOT NULL AND delivered_at IS NULL)
        OR (collected_at IS NULL AND ((status = 'placed' AND sale_id IS NULL AND paid_at IS NULL AND packed_at IS NULL AND delivered_at IS NULL)
        OR (sale_id IS NOT NULL AND paid_at IS NOT NULL AND (
            (status = 'paid' AND packed_at IS NULL AND delivered_at IS NULL)
            OR (status = 'packed' AND packed_at IS NOT NULL AND delivered_at IS NULL)
            OR (status = 'delivered' AND NOT is_pickup AND packed_at IS NOT NULL AND delivered_at IS NOT NULL)
        ))))
    )
);

CREATE INDEX IF NOT EXISTS order_customer ON store_order(customer_id);

CREATE TABLE IF NOT EXISTS store_orderline (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_id INTEGER NOT NULL REFERENCES store_order(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES store_product(id) ON DELETE RESTRICT,
    product_name VARCHAR(200) NOT NULL,
    barcode VARCHAR(13) NOT NULL,
    quantity DECIMAL(10, 2) NOT NULL CHECK (quantity > 0),
    unit_price DECIMAL(10, 2) NOT NULL,
    subtotal DECIMAL(12, 2) NOT NULL,
    discount DECIMAL(12, 2) NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS orderline_order ON store_orderline(order_id);
CREATE INDEX IF NOT EXISTS orderline_product ON store_orderline(product_id);

CREATE TABLE IF NOT EXISTS store_stockreceipt (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    supplier_id INTEGER NOT NULL REFERENCES store_supplier(id) ON DELETE RESTRICT,
    received_by_id INTEGER NOT NULL REFERENCES store_user(id) ON DELETE RESTRICT,
    received_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    total_amount DECIMAL(12, 2) NOT NULL DEFAULT 0,
    posted BOOLEAN NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS store_stockreceiptitem (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    stock_receipt_id INTEGER NOT NULL REFERENCES store_stockreceipt(id) ON DELETE CASCADE,
    product_id INTEGER NOT NULL REFERENCES store_product(id) ON DELETE RESTRICT,
    quantity DECIMAL(10, 2) NOT NULL CHECK (quantity > 0),
    purchase_price DECIMAL(10, 2) NOT NULL CHECK (purchase_price > 0),
    expiry_date DATE
);

CREATE TABLE IF NOT EXISTS store_stockmovement (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recorded_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    actor_id INTEGER NOT NULL REFERENCES store_user(id) ON DELETE RESTRICT,
    product_id INTEGER NOT NULL REFERENCES store_product(id) ON DELETE RESTRICT,
    username VARCHAR(150) NOT NULL,
    barcode VARCHAR(13) NOT NULL,
    product_name VARCHAR(200) NOT NULL,
    before DECIMAL(10, 2) NOT NULL,
    after DECIMAL(10, 2) NOT NULL,
    sale_item_id INTEGER UNIQUE REFERENCES store_saleitem(id) ON DELETE RESTRICT,
    receipt_item_id INTEGER UNIQUE REFERENCES store_stockreceiptitem(id) ON DELETE RESTRICT,
    reason VARCHAR(200) NOT NULL DEFAULT '',
    CONSTRAINT stock_movement_valid CHECK (
        before >= 0 AND after >= 0 AND (
            (sale_item_id IS NOT NULL AND receipt_item_id IS NULL AND after < before AND reason = '')
            OR (receipt_item_id IS NOT NULL AND sale_item_id IS NULL AND after > before AND reason = '')
            OR (sale_item_id IS NULL AND receipt_item_id IS NULL AND after <> before AND reason <> '')
        )
    )
);

CREATE INDEX IF NOT EXISTS stockmovement_product ON store_stockmovement(product_id);
CREATE INDEX IF NOT EXISTS stockmovement_actor ON store_stockmovement(actor_id);

CREATE TABLE IF NOT EXISTS store_receiptscansession (
    id CHAR(32) NOT NULL PRIMARY KEY,
    owner_id INTEGER NOT NULL REFERENCES store_user(id) ON DELETE CASCADE,
    receipt_id INTEGER REFERENCES store_stockreceipt(id) ON DELETE CASCADE,
    purpose VARCHAR(10) NOT NULL DEFAULT 'receipt',
    phone_opened_at DATETIME,
    created_at DATETIME NOT NULL,
    expires_at DATETIME NOT NULL,
    heartbeat_at DATETIME NOT NULL,
    closed BOOLEAN NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS store_receiptscanevent (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id CHAR(32) NOT NULL REFERENCES store_receiptscansession(id) ON DELETE CASCADE,
    request_id CHAR(32) NOT NULL,
    barcode VARCHAR(13) NOT NULL,
    status VARCHAR(12) NOT NULL DEFAULT 'pending',
    message VARCHAR(250) NOT NULL DEFAULT '',
    created_at DATETIME NOT NULL,
    CONSTRAINT unique_receipt_scan_request UNIQUE (session_id, request_id)
);

CREATE INDEX IF NOT EXISTS receiptscansession_owner ON store_receiptscansession(owner_id);
CREATE INDEX IF NOT EXISTS receiptscansession_receipt ON store_receiptscansession(receipt_id);
CREATE INDEX IF NOT EXISTS receiptscanevent_session ON store_receiptscanevent(session_id);

CREATE TABLE IF NOT EXISTS store_stocklocation (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code VARCHAR(30) NOT NULL UNIQUE,
    name VARCHAR(100) NOT NULL
);

CREATE TABLE IF NOT EXISTS store_stocklot (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    product_id INTEGER NOT NULL REFERENCES store_product(id) ON DELETE RESTRICT,
    receipt_line_id INTEGER UNIQUE REFERENCES store_stockreceiptitem(id) ON DELETE RESTRICT,
    expiry_date DATE,
    is_opening BOOLEAN NOT NULL DEFAULT 0,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS store_stockbalance (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lot_id INTEGER NOT NULL REFERENCES store_stocklot(id) ON DELETE RESTRICT,
    location_id INTEGER NOT NULL REFERENCES store_stocklocation(id) ON DELETE RESTRICT,
    on_hand DECIMAL(10, 2) NOT NULL DEFAULT 0,
    reserved DECIMAL(10, 2) NOT NULL DEFAULT 0,
    UNIQUE (lot_id, location_id),
    CHECK (reserved >= 0 AND on_hand >= reserved)
);

CREATE TABLE IF NOT EXISTS store_stockreservation (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    order_line_id INTEGER NOT NULL REFERENCES store_orderline(id) ON DELETE RESTRICT,
    balance_id INTEGER NOT NULL REFERENCES store_stockbalance(id) ON DELETE RESTRICT,
    quantity DECIMAL(10, 2) NOT NULL CHECK (quantity > 0),
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    closed_at DATETIME,
    close_reason VARCHAR(12) NOT NULL DEFAULT '',
    CHECK ((closed_at IS NULL AND close_reason = '')
        OR (closed_at IS NOT NULL AND close_reason IN ('packed', 'replaced')))
);

CREATE UNIQUE INDEX IF NOT EXISTS stock_one_active_reservation_per_balance
ON store_stockreservation(order_line_id, balance_id) WHERE closed_at IS NULL;

CREATE TABLE IF NOT EXISTS store_stockmove (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    lot_id INTEGER NOT NULL REFERENCES store_stocklot(id) ON DELETE RESTRICT,
    from_location_id INTEGER REFERENCES store_stocklocation(id) ON DELETE RESTRICT,
    to_location_id INTEGER REFERENCES store_stocklocation(id) ON DELETE RESTRICT,
    actor_id INTEGER REFERENCES store_user(id) ON DELETE RESTRICT,
    sale_item_id INTEGER REFERENCES store_saleitem(id) ON DELETE RESTRICT,
    order_line_id INTEGER REFERENCES store_orderline(id) ON DELETE RESTRICT,
    kind VARCHAR(12) NOT NULL,
    quantity DECIMAL(10, 2) NOT NULL CHECK (quantity > 0),
    reason VARCHAR(200) NOT NULL DEFAULT '',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CHECK (from_location_id IS NOT NULL OR to_location_id IS NOT NULL),
    CHECK (from_location_id IS NULL OR to_location_id IS NULL OR from_location_id <> to_location_id)
);
