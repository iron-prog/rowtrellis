# Synthetic example data

- `supplier-inventory.csv`: four data rows, one blank line, one ignored column, and two conversion findings on source row 5. The negative stock is syntactically a valid integer; business rules in Phase 3 will determine whether it is acceptable.
- `inventory-mapping.json`: explicit mapping from the supplier's column names to canonical identifiers and types.

Run the demo in the root README to stage these synthetic records. Never commit customer inputs.
