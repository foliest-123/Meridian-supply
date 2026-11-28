# Meridian Supply Co. synthetic seed data

All records are fictional and generated for the Desk agent challenges.

## Files
- `catalog.csv`: 200 catalog products. SKU values run from 0200 through 0399.
- `orders.db`: SQLite database with one `orders` table and 500 orders (`MS-10422` through `MS-10921`). `line_items` is JSON text containing SKU, product name, quantity, and the order-time unit price.
- `pricing_mismatches.csv`: the 10 intentionally planted catalog/order price mismatches. Keep this file for Challenge 12.
- `policies/`: 12 Markdown policy documents. Includes two tables.
- `emails/`: 30 synthetic customer email examples.

## Intentional policy conflict
- `policies/returns.md`: 30-day standard return window, effective 2025-01-01.
- `policies/returns-2026-update.md`: 45-day standard return window, effective 2026-07-01. The newer document explicitly supersedes the older window from that date onward.
Use effective dates when answering policy questions. The documents are intentionally different so Desk must resolve policy by date rather than treating both rules as simultaneously current.

## Intentional pricing mismatches
Exactly 10 orders have one line whose `unit_price` differs from the matching `catalog.csv` `unit_price`. The full list is in `pricing_mismatches.csv`. Order totals are calculated using the order-time line prices, not the current catalog prices.

## SQLite schema
`orders(id, customer, line_items, status, order_date, ship_date, delivery_date, carrier, total, currency)`

All timestamps are ISO date strings. Currency is USD.
