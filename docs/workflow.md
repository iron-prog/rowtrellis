# Dataset review workflow

![Supplier submission review and promotion](images/architecture/workflow.svg)

1. An administrator publishes an immutable version of a dataset contract.
2. A contributor uploads a bounded spreadsheet and maps source columns to
   canonical fields. Normalization preserves source-row coordinates and issues.
3. Validation records exact issue counts and bounded evidence. Blocking issues
   prevent comparison/approval; a corrected file can be uploaded as a new
   submission. A reviewer can reject with a reason.
4. Comparison uses the accepted head (or an explicitly identified preview).
   Full feeds propose replacement; delta feeds upsert and carry omitted keys.
   The entire projected dataset is validated again, including cross-row rules.
   Preview evidence is not promotable as an accepted-head decision.
5. A reviewer inspects both reports. Warnings require acknowledgement and a note.
   Approval rechecks the latest validation, selected contract, baseline and
   evidence digests; a stale decision requires refreshed/recomputed evidence.
6. A successful acceptance commits a decision, immutable application-level
   snapshot, source links, new dataset head and audit event together. A rejection
   records a reason without changing the accepted head.
7. Authorized users may inspect accepted history and export its rows. Scheduled
   jobs can prepare validation/comparison evidence but never auto-approve.

For the precise allowed states and failure responses see
[validation](validation.md), [comparison](comparison.md), [approval](approval.md)
and [processing](processing.md).
