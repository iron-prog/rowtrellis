# Synthetic example data

- `supplier-inventory.csv`: four data rows, one blank line, one ignored column, and two conversion findings on source row 5. The negative stock is syntactically a valid integer; the Phase 3 example contract rejects it as a business-rule violation.
- `inventory-mapping.json`: explicit mapping from the supplier's column names to canonical identifiers and types.

- `inventory-contract.json`: immutable versioned contract; validates SKU length, nonnegative price/stock and high-stock review threshold. The example produces three errors (two conversion failures and one negative-stock rule failure).

Run the demo in the root README to stage these synthetic records. Never commit customer inputs.

## Historical comparison examples

- `inventory-baseline.csv`: 3 valid records, initial proposal.
- `inventory-next-full.csv`: 1 added, 1 modified (price and stock), 1 removed,
  1 unchanged (decimal formatting is not a change), projected 3 records.
- `inventory-next-delta.csv`: same update and addition, 2 historical rows carried,
  no removals, projected 4 records.

Compare both next files against the **same** baseline comparison ID using
`--reference-id` to demonstrate full/delta semantics without approving data.
