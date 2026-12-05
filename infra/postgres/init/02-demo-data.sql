-- Sample business data for the PostgreSQL integration (idempotent; re-run with `make seed`).
-- Deterministic: same rows on every machine.
CREATE SCHEMA IF NOT EXISTS demo;
SELECT setseed(0.42);

DROP TABLE IF EXISTS demo.order_items, demo.orders, demo.products, demo.customers CASCADE;

CREATE TABLE demo.customers (
    id          SERIAL PRIMARY KEY,
    name        TEXT NOT NULL,
    email       TEXT NOT NULL UNIQUE,
    country     TEXT NOT NULL,
    segment     TEXT NOT NULL CHECK (segment IN ('consumer', 'smb', 'enterprise')),
    signed_up   DATE NOT NULL
);
COMMENT ON TABLE demo.customers IS 'Customers of a fictional online electronics store';

CREATE TABLE demo.products (
    id          SERIAL PRIMARY KEY,
    sku         TEXT NOT NULL UNIQUE,
    name        TEXT NOT NULL,
    category    TEXT NOT NULL,
    unit_price  NUMERIC(10,2) NOT NULL
);

CREATE TABLE demo.orders (
    id          SERIAL PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES demo.customers(id),
    ordered_at  TIMESTAMPTZ NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('paid', 'shipped', 'delivered', 'refunded'))
);
CREATE INDEX ON demo.orders (ordered_at);
CREATE INDEX ON demo.orders (customer_id);

CREATE TABLE demo.order_items (
    order_id    INTEGER NOT NULL REFERENCES demo.orders(id),
    product_id  INTEGER NOT NULL REFERENCES demo.products(id),
    quantity    INTEGER NOT NULL CHECK (quantity > 0),
    unit_price  NUMERIC(10,2) NOT NULL,
    PRIMARY KEY (order_id, product_id)
);

INSERT INTO demo.products (sku, name, category, unit_price) VALUES
  ('LAP-14', 'Aero 14 Laptop', 'laptops', 1199.00),
  ('LAP-16', 'Aero 16 Pro Laptop', 'laptops', 1899.00),
  ('PHN-S', 'Pulse S Phone', 'phones', 699.00),
  ('PHN-X', 'Pulse X Phone', 'phones', 999.00),
  ('TAB-11', 'Slate 11 Tablet', 'tablets', 549.00),
  ('HDP-ANC', 'Quiet ANC Headphones', 'audio', 249.00),
  ('EAR-2', 'Buds 2 Earbuds', 'audio', 129.00),
  ('MON-27', 'Vista 27" 4K Monitor', 'monitors', 429.00),
  ('KBD-M', 'Mech Keyboard', 'accessories', 119.00),
  ('MSE-W', 'Wireless Mouse', 'accessories', 49.00),
  ('CHG-65', '65W USB-C Charger', 'accessories', 39.00),
  ('WCH-3', 'Pulse Watch 3', 'wearables', 329.00);

INSERT INTO demo.customers (name, email, country, segment, signed_up)
SELECT
  initcap(f.n || ' ' || l.n),
  lower(f.n || '.' || l.n || g || '@example.com'),
  (ARRAY['India','United States','Germany','United Kingdom','Japan','Brazil','Canada','Australia'])[1 + floor(random() * 8)],
  (ARRAY['consumer','consumer','consumer','smb','smb','enterprise'])[1 + floor(random() * 6)],
  DATE '2024-01-01' + floor(random() * 1000)::int
FROM generate_series(1, 400) g
CROSS JOIN LATERAL (SELECT (ARRAY['asha','ben','chen','diego','emma','farid','grace','hiro','isla','jonas','kavya','liam','mei','noah','olga','priya'])[1 + floor(random() * 16)] AS n) f
CROSS JOIN LATERAL (SELECT (ARRAY['rao','smith','wang','garcia','muller','khan','sato','silva','brown','novak','iyer','jones'])[1 + floor(random() * 12)] AS n) l;

INSERT INTO demo.orders (customer_id, ordered_at, status)
SELECT
  1 + floor(random() * 400)::int,
  TIMESTAMPTZ '2025-01-01' + random() * (TIMESTAMPTZ '2026-12-01' - TIMESTAMPTZ '2025-01-01'),
  (ARRAY['delivered','delivered','delivered','shipped','paid','refunded'])[1 + floor(random() * 6)]
FROM generate_series(1, 3000);

INSERT INTO demo.order_items (order_id, product_id, quantity, unit_price)
SELECT o.id, p.id, 1 + floor(random() * 3)::int, p.unit_price
FROM demo.orders o
CROSS JOIN LATERAL (
  SELECT id, unit_price FROM demo.products ORDER BY random() + o.id * 0 LIMIT 1 + floor(random() * 3)::int
) p
ON CONFLICT DO NOTHING;

-- Read access for the MCP role: demo schema only.
GRANT USAGE ON SCHEMA demo TO nexus_readonly;
GRANT SELECT ON ALL TABLES IN SCHEMA demo TO nexus_readonly;
ALTER DEFAULT PRIVILEGES IN SCHEMA demo GRANT SELECT ON TABLES TO nexus_readonly;
