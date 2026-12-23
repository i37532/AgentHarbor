DROP INDEX ix_order_state;
CREATE INDEX ix_order_state ON orders (state, created_at);
