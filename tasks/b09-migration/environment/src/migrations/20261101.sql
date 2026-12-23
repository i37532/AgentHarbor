CREATE TABLE orders (id INT, state TEXT, created_at TEXT);
CREATE INDEX ix_order_state ON orders (state);
