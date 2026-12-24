export type Role = 'admin' | 'contributor' | 'reviewer' | 'viewer';
export type Permission = 'manage' | 'write' | 'review' | 'audit';
export const permissions: Record<Permission, readonly Role[]> = {
  manage: ['admin'], write: ['admin', 'contributor'],
  review: ['admin', 'reviewer'], audit: ['admin', 'reviewer'],
};
export const can = (role: Role, permission: Permission) => permissions[permission].includes(role);
export type Account = { account_id: string; username: string; display_name: string };
export type Session = { access_token: string; expires_at: string; account_id: string; username: string };
export type Workspace = { workspace_id: string; name: string; slug: string; role: Role };
export type Member = Account & { role: Role; active: boolean };
export type Supplier = { supplier_id: string; name: string; created_at: string };
export type Dataset = { dataset_id: string; supplier_id: string; name: string; slug: string; created_at: string };
export type Feed = 'full' | 'delta';
export type Status = 'received' | 'validating' | 'blocked' | 'review' | 'ready' | 'accepted' | 'rejected' | 'failed';
export type Outcome = 'pass' | 'review' | 'block';
export type Submission = {
  submission_id: string; dataset_id: string; original_name: string; sha256: string;
  byte_size: number; feed_mode: Feed; status: Status; latest_validation_run_id: string | null;
  created_at: string;
};
export type Overview = {
  suppliers: number; datasets: number; snapshots: number; submissions: number;
  submission_counts: Partial<Record<Status, number>>;
  recent: (Submission & { dataset_name: string })[];
};
export type Page<T> = { items: T[]; next_offset: number | null };
export type ContractVersion = { contract_id: string; version: number; created_at: string };
export type ContractDetail = ContractVersion & { dataset_id: string; rules: unknown };
export type Kind = 'string' | 'integer' | 'decimal' | 'date' | 'boolean';
export const kinds: Kind[] = ['string', 'integer', 'decimal', 'date', 'boolean'];
export type MappingColumn = { source: string; target: string; kind: Kind; nullable: boolean };
export type Mapping = { columns: MappingColumn[]; sheet?: string | null };
export type Preview = {
  format: 'csv' | 'xlsx'; sheets: string[]; sheet: string | null;
  headers: string[]; rows: number | null; blank_rows: number | null;
};
export type Normalization = {
  submission_id: string; dataset_id: string; sha256: string; feed_mode: Feed; format: string;
  sheet: string | null; rows: number; blank_rows: number; invalid_rows: number;
  issue_count: number; unmapped_headers: string[]; next_offset: number | null;
  findings: { source_row: number; fields: { field: string; code: string }[] }[];
  normalized_rows?: { source_row: number; data: Record<string, unknown>; findings: unknown[] }[];
};
export type ValidationRun = {
  validation_run_id: string; contract_version_id: string; status: string; outcome: Outcome | null;
  row_count: number; created_at: string;
};
export type SeverityCounts = { error: number; warning: number; info: number };
export type Finding = { severity: string; code: string; source_row: number | null;
  field: string | null; message: string; rule_id?: string | null; conversion_code?: string | null };
export type Validation = {
  validation_run_id: string; dataset_id: string; submission_id: string; contract_id: string;
  contract_version: number; contract_sha256: string; engine_version: string; status: string;
  outcome: Outcome; rows: number; counts: SeverityCounts; issue_count: number;
  stored_issue_count: number; omitted_issue_count: number; findings: Finding[]; next_offset: number | null;
};
export type Baseline = 'initial' | 'accepted' | 'preview';
export type ComparisonItem = {
  comparison_id: string; baseline_kind: Baseline; baseline_snapshot_id: string | null;
  reference_comparison_id: string | null; projection_outcome: Outcome; created_at: string;
};
export type ChangeCounts = { added: number; modified: number; removed: number; unchanged: number; carried: number };
export type Change = { record_key: string; kind: 'added' | 'modified' | 'removed'; changed_fields: string[];
  before_source_row: number | null; after_source_row: number | null;
  before_data?: Record<string, unknown> | null; after_data?: Record<string, unknown> | null };
export type Comparison = {
  comparison_id: string; dataset_id: string; submission_id: string; validation_run_id: string;
  contract_version_id: string; baseline_snapshot_id: string | null; head_snapshot_id: string | null;
  reference_comparison_id: string | null; baseline_kind: Baseline; feed_mode: Feed;
  baseline_rows: number; incoming_rows: number; projected_rows: number; counts: ChangeCounts;
  field_change_counts: Record<string, number>; change_count: number; stored_change_count: number;
  omitted_change_count: number; changes: Change[]; next_offset: number | null;
  projection: { outcome: Outcome; counts: SeverityCounts; omitted_issue_count: number; findings: Finding[] };
};
export type QueueItem = {
  submission_id: string; status: Status; validation_run_id: string | null; validation_outcome: Outcome | null;
  comparison_id: string | null; baseline_kind: Baseline | null; projection_outcome: Outcome | null;
};
export type Queue = { dataset_id: string; pending: QueueItem[]; next_offset: number | null };
export type SnapshotItem = {
  snapshot_id: string; version: number | null; parent_snapshot_id: string | null;
  comparison_id: string | null; row_count: number | null; state_sha256: string | null; created_at: string; legacy: boolean;
};
export type History = { dataset_id: string; head_snapshot_id: string | null; snapshots: SnapshotItem[]; next_offset: number | null };
export type Snapshot = SnapshotItem & {
  dataset_id: string; validation_run_id: string; submission_id: string; decision_id: string; contract_id: string;
  contract_sha256: string | null; records?: { record_key: string; source_submission_id: string; source_row: number; data: Record<string, unknown> }[];
  next_after_key?: string | null;
};
export type DecisionItem = { decision_id: string; decision: 'approved' | 'rejected'; actor: string;
  comparison_id: string | null; validation_run_id: string; created_at: string };
export type Decision = DecisionItem & { dataset_id: string; submission_id: string; note: string | null; snapshot_id: string | null;
  snapshot_version: number | null; warnings_acknowledged: boolean; validation_outcome: Outcome; projection_outcome: Outcome | null };
export type Audit = { event_id: string; actor: string; action: string; entity_type: string; entity_id: string | null;
  details: Record<string, unknown>; created_at: string };
export type Tab = 'submissions' | 'contracts' | 'review' | 'snapshots' | 'decisions';
export type Route =
  | { page: 'overview' | 'suppliers' | 'review' | 'snapshots' | 'members' | 'audit' | 'account' | 'jobs' }
  | { page: 'onboarding'; datasetId?: string }
  | { page: 'datasets'; supplierId?: string }
  | { page: 'dataset'; datasetId: string; tab: Tab }
  | { page: 'submission'; datasetId: string; submissionId: string };
export type Navigate = (route: Route) => void;
