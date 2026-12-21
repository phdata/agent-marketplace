-- A small synthetic "legacy" database for the snowflake-iceberg-design tier 1 flow.
-- toolkit_smoke.py builds legacy.db from this script with Python's sqlite3 module at run time,
-- so no binary database is committed. Every row is generated here; none comes from real data.

CREATE TABLE region (
    region_code TEXT PRIMARY KEY,
    region_name VARCHAR(40) NOT NULL
);

CREATE TABLE customer (
    customer_id INTEGER PRIMARY KEY,
    customer_name VARCHAR(100) NOT NULL,
    region_code TEXT NOT NULL REFERENCES region (region_code),
    signup_date DATE NOT NULL
);

CREATE TABLE orders (
    order_id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customer (customer_id),
    order_date DATE NOT NULL,
    shipped_at DATETIME,
    status VARCHAR(12) NOT NULL,
    amount DECIMAL(12, 2) NOT NULL
);

INSERT INTO region VALUES ('NA', 'North America'), ('EU', 'Europe'), ('AP', 'Asia Pacific');

WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 200)
INSERT INTO customer
SELECT i,
       'Customer ' || i,
       CASE i % 3 WHEN 0 THEN 'NA' WHEN 1 THEN 'EU' ELSE 'AP' END,
       DATE('now', '-' || (i * 3) || ' days')
FROM n;

-- 5,000 orders over the three years up to today, every seventh day missing, so the distinct-day
-- count differs from the min/max span. Dates are relative to the run date, so the last 365 days
-- always hold rows for the iceberg_rows_last_365d metric.
WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n WHERE i < 5000)
INSERT INTO orders
SELECT i,
       1 + (i * 7) % 200,
       DATE('now', '-1100 days', '+' || ((i % 1095) / 7 * 7 + (i % 6)) || ' days'),
       CASE WHEN i % 10 = 0 THEN NULL
            ELSE DATETIME('now', 'start of day', '-1100 days', '+' || ((i % 1095) / 7 * 7 + (i % 6) + 2) || ' days',
                          '+' || (i % 24) || ' hours') END,
       CASE i % 4 WHEN 0 THEN 'OPEN' WHEN 1 THEN 'SHIPPED' WHEN 2 THEN 'SHIPPED' ELSE 'RETURNED' END,
       ROUND(10 + (i * 37) % 990 + (i % 100) / 100.0, 2)
FROM n;
