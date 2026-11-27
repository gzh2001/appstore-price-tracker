/**
 * 与后端接口的响应模型一一对应（backend/src/appstore_tracker/api/schemas.py）。
 *
 * 约定：标识、金额、汇率都是字符串；缺失或不可计算的值是 null，不是 0；时间是 ISO 8601 的 UTC。
 */

export type TaskStatusCode =
  | 'QUEUED'
  | 'RUNNING'
  | 'SUCCEEDED'
  | 'PARTIAL_SUCCESS'
  | 'FAILED'
  | 'CANCELLED'
  | 'INTERRUPTED'

export type TaskStage = 'FETCHING' | 'MATCHING' | 'CONVERTING'

export type RegionStatusCode =
  | 'PENDING'
  | 'FETCHING'
  | 'RETRY_WAIT'
  | 'SUCCESS'
  | 'PARTIAL_PARSE'
  | 'NO_IAP'
  | 'NOT_LISTED'
  | 'UNAVAILABLE'
  | 'AVAILABILITY_UNKNOWN'
  | 'REGION_MISMATCH'
  | 'RATE_LIMITED'
  | 'ACCESS_DENIED'
  | 'PARSE_ERROR'
  | 'NETWORK_ERROR'
  | 'CANCELLED'

export type PriceStatusCode =
  | 'VALID'
  | 'APP_UNAVAILABLE'
  | 'NO_IAP'
  | 'PRODUCT_UNAVAILABLE'
  | 'PRODUCT_NOT_LISTED'
  | 'UNKNOWN'
  | 'UNMATCHED'
  | 'PARSE_ERROR'
  | 'FX_UNAVAILABLE'
  | 'FETCH_FAILED'
  | 'CANCELLED'
  | 'PENDING'

export type MatchMethod = 'APPLE_ID' | 'MANUAL_GROUP' | 'NORMALIZED_NAME'

// ---------------------------------------------------------------- 错误与基础信息

export interface ErrorBody {
  code: string
  message: string
  request_id: string
  retryable: boolean
}

export interface StorefrontView {
  country_code: string
  name_zh: string
  name_en: string
  default_currency: string
  currency_codes: string[]
  locale: string
  enabled: boolean
  verified_at: string | null
  group: string
}

export interface StorefrontList {
  items: StorefrontView[]
  enabled_count: number
}

export interface CurrencyList {
  default: string
  currencies: string[]
}

export interface RateView {
  currency: string
  rate: string | null
  rate_date: string | null
  stale: boolean
  missing_reason: string | null
}

export interface ExchangeRatesView {
  provider: string
  base: string
  fetched_at: string
  stale: boolean
  mixed_rate_dates: boolean
  error: string | null
  rates: RateView[]
}

// ---------------------------------------------------------------- 任务

export interface CreateTaskRequest {
  app: string
  region_mode: 'selected' | 'all'
  regions: string[]
  target_currency: string
  force_refresh?: boolean
  idempotency_key?: string
}

export interface TaskCreated {
  task_id: string
  app_id: string
  status: TaskStatusCode
  total_regions: number
  target_currency: string
}

export interface Progress {
  total: number
  completed: number
  success: number
  failed: number
  no_iap: number
  unavailable: number
  availability_unknown: number
  not_listed: number
  partial_parse: number
  cancelled: number
  pending: number
  fetching: number
  retry_wait: number
  percent: number
}

export interface TaskView {
  task_id: string
  app_id: string
  parent_task_id: string | null
  status: TaskStatusCode
  stage: TaskStage | null
  result_status: string | null
  result_available: boolean
  requested_regions: string[]
  total_regions: number
  target_currency: string
  force_refresh: boolean
  queue_position: number | null
  retry_after_seconds: number | null
  created_at: string
  started_at: string | null
  finished_at: string | null
  progress: Progress
}

export interface TaskPage {
  items: TaskView[]
  total: number
  page: number
  page_size: number
}

export interface RegionView {
  country_code: string
  status: RegionStatusCode
  availability_reason: string | null
  evidence_type: string | null
  retryable: boolean
  http_status: number | null
  source_url: string | null
  final_url: string | null
  checked_at: string | null
  cache_hit: boolean
  attempts: number
  error_code: string | null
  next_retry_at: string | null
  cache_expires_at: string | null
}

export interface RegionList {
  task_id: string
  items: RegionView[]
}

// ---------------------------------------------------------------- 比价结果

export interface ProductRef {
  id: string
  key: string
  name: string
  match_method: MatchMethod
}

export interface ProductMember {
  country_code: string
  local_name: string
  raw_price: string
}

export interface ProductView extends ProductRef {
  members: ProductMember[]
  comparable_regions: number
}

export interface ProductsView {
  task_id: string
  result_version: string
  target_currency: string
  mapping_version: number
  products: ProductView[]
}

export interface Scope {
  requested_regions: number
  comparable_regions: number
  app_unavailable_regions: number
  no_iap_regions: number
  product_unavailable_regions: number
  product_not_listed_regions: number
  unknown_regions: number
  unmatched_regions: number
  parse_error_regions: number
  fx_unavailable_regions: number
  failed_regions: number
  cancelled_regions: number
  pending_regions: number
}

export interface ExchangeView {
  provider: string
  batch_id: string | null
  target_currency: string
  stale: boolean
  mixed_rate_dates: boolean
  fetched_at: string
  error: string | null
}

export interface Summary {
  min_price: string | null
  min_regions: string[]
  max_price: string | null
  max_regions: string[]
  spread: string | null
  baseline_region: string | null
  baseline_price: string | null
  baseline_note: string | null
}

export interface ComparisonItem {
  country_code: string
  region_status: RegionStatusCode
  price_status: PriceStatusCode
  local_name: string | null
  raw_price: string | null
  amount: string | null
  currency: string | null
  converted_price: string | null
  fx_rate: string | null
  fx_rate_direction: string | null
  fx_date: string | null
  above_min_percent: string | null
  saving_vs_baseline_percent: string | null
  baseline_difference: string | null
  match_method: MatchMethod | null
  is_lowest: boolean
  source_url: string | null
  collected_at: string | null
  notes: string[]
}

export interface ComparisonView {
  task_id: string
  result_version: string
  product: ProductRef
  target_currency: string
  scope: Scope
  exchange: ExchangeView
  summary: Summary
  items: ComparisonItem[]
  pagination: { page: number; page_size: number; total: number }
}

export interface MatrixCell {
  price_status: PriceStatusCode
  local_name: string | null
  raw_price: string | null
  amount: string | null
  currency: string | null
  converted_price: string | null
  is_lowest: boolean
}

export interface MatrixRow {
  country_code: string
  region_status: RegionStatusCode
  availability_reason: string | null
  cells: MatrixCell[]
}

export interface MatrixView {
  task_id: string
  result_version: string
  target_currency: string
  price: 'local' | 'converted'
  columns: ProductRef[]
  rows: MatrixRow[]
}

export interface UnmatchedItemView {
  snapshot_id: string
  country_code: string
  local_name: string
  raw_price: string
  amount: string | null
  currency: string | null
  collected_at: string
  reason: string
  candidates: ProductRef[]
  source_url: string | null
}

export interface UnmatchedView {
  task_id: string
  result_version: string
  items: UnmatchedItemView[]
}

export interface ConversionRequest {
  target_currency: string
  refresh_rates?: boolean
}

export interface VersionView {
  task_id: string
  result_version: string
  target_currency: string
  mapping_version: number
  exchange: ExchangeView
}

export interface AppView {
  app_id: string
  name: string | null
  bundle_id: string | null
  icon_url: string | null
  last_queried_at: string | null
  regions_with_pages: string[]
  product_count: number
}

// ---------------------------------------------------------------- 人工分组

export interface MappingMember {
  region: string
  name: string
}

export interface MappingGroupRequest {
  members: MappingMember[]
  label?: string | null
  target?: string | null
}

export interface MappingsRequest {
  groups: MappingGroupRequest[]
}

export interface MappingGroup {
  group_id: string
  label: string | null
  target: string | null
  product_key: string
  members: MappingMember[]
}

export interface MappingsView {
  app_id: string
  version: number
  groups: MappingGroup[]
}

export type SortField = 'converted_price' | 'above_min_percent' | 'country_code' | 'collected_at'
export type SortOrder = 'asc' | 'desc'
export type ExportFormat = 'json' | 'csv'
