import type { Schemas } from '@/api/client'

export type Database = Omit<
  Schemas['DatabaseOut'],
  'properties' | 'deleted_properties' | 'source'
> & {
  /** What a synced database follows. */
  source?: Schemas['DatabaseSourceOut'] | null
  properties: Property[]
  deleted_properties: Property[]
}
export type Property = Omit<Schemas['DatabasePropertyOut'], 'on_page' | 'synced'> & {
  /** Filled from the source the database follows, and read-only. */
  synced?: boolean
  /** When the page of a row shows it; automatic when missing. */
  on_page?: Schemas['DatabasePropertyOut']['on_page']
}
export type PropertyType = Schemas['PropertyType']
export type View = Schemas['DatabaseViewOut']
export type Layout = Schemas['DatabaseViewLayout']
export type Row = Schemas['DatabaseRowOut']
export type RowDetail = Schemas['DatabaseRowDetail']
export type RowAgent = Schemas['DatabaseRowAgent']
export type Template = Schemas['DatabaseTemplateOut']
export type QueryResult = Schemas['DatabaseQueryResult']
export type ChartConfig = Required<Schemas['ChartConfig']>
export type ChartResult = Schemas['ChartResult']
export type ChartBucket = Schemas['ChartBucket']
export type ChartBucketKey = Schemas['ChartBucketKey']
export type QueryGroup = Schemas['DatabaseGroup']
export type ImportOutcome = Schemas['DatabaseImportOutcome']
export type Conversion = Schemas['DatabasePropertyConversion']
export type DatabaseUser = Schemas['DatabaseUser']

export const OPTION_COLORS = [
  'default',
  'gray',
  'brown',
  'orange',
  'yellow',
  'green',
  'blue',
  'purple',
  'pink',
  'red',
] as const
export type OptionColor = (typeof OPTION_COLORS)[number]

export const STATUS_GROUPS = ['to_do', 'in_progress', 'complete'] as const
export type StatusGroup = (typeof STATUS_GROUPS)[number]

export interface SelectOption {
  id: string
  name: string
  color: OptionColor
  group?: StatusGroup
}

export const NUMBER_FORMATS = [
  'number',
  'number_with_commas',
  'percent',
  'dollar',
  'euro',
  'pound',
  'yen',
  'franc',
] as const
export type NumberFormat = (typeof NUMBER_FORMATS)[number]

export const ROLLUP_FUNCTIONS = [
  'count',
  'count_values',
  'count_unique',
  'count_empty',
  'count_not_empty',
  'percent_empty',
  'percent_not_empty',
  'sum',
  'average',
  'median',
  'range',
  'min',
  'max',
  'earliest',
  'latest',
  'date_range',
  'count_checked',
  'count_unchecked',
  'percent_checked',
  'percent_unchecked',
  'show_original',
  'show_unique',
] as const
export type RollupFunction = (typeof ROLLUP_FUNCTIONS)[number]

const dateTargets: PropertyType[] = ['date', 'created_time', 'last_edited_time']
const rollupTargets: Partial<Record<RollupFunction, PropertyType[]>> = {
  sum: ['number'],
  average: ['number'],
  median: ['number'],
  range: ['number'],
  min: ['number', ...dateTargets],
  max: ['number', ...dateTargets],
  earliest: dateTargets,
  latest: dateTargets,
  date_range: dateTargets,
  count_checked: ['checkbox'],
  count_unchecked: ['checkbox'],
  percent_checked: ['checkbox'],
  percent_unchecked: ['checkbox'],
}

export function rollupFunctionsFor(type: PropertyType | undefined): readonly RollupFunction[] {
  if (!type) return []
  if (type === 'formula' || type === 'rollup') return ROLLUP_FUNCTIONS
  return ROLLUP_FUNCTIONS.filter((fn) => !rollupTargets[fn] || rollupTargets[fn].includes(type))
}

/** A date cell: a day (`YYYY-MM-DD`) or an instant in UTC, with an optional end of the same kind. */
export interface DateValue {
  start: string
  end: string | null
}

export interface FileValue {
  id: string
  file_name: string
  content_type: string
  size_bytes: number
}

export interface RelationValue {
  id: string
  title: string
  icon: string | null
}

export interface SubpageValue extends RelationValue {
  kind: Schemas['PageKind']
}

export type ComputedValue =
  | {
      type: 'empty' | 'boolean' | 'number' | 'text' | 'date' | 'list'
      value: unknown
      /** Rollups only: related values of the wrong type that were left out. */
      ignored?: number
    }
  | { error: string; code?: 'too_large' | string }

export interface Sort {
  property: string
  direction: 'ascending' | 'descending'
}

export interface FilterLeaf {
  property: string
  operator: string
  value?: unknown
  needs_repair?: boolean
}

export type FilterGroup = { and: FilterNode[] } | { or: FilterNode[] }
export type FilterNode = FilterLeaf | FilterGroup

export type GroupKey = string | null

export const DEFAULT_CHART: ChartConfig = {
  type: 'bar',
  axis: null,
  split: null,
  date_bucket: 'month',
  aggregation: 'count',
  value: null,
  running_total: false,
  comparison_date: null,
  show_values: null,
  show_legend: true,
}

export function showChartValues(config: ChartConfig): boolean {
  return config.show_values ?? (config.type === 'bar' || config.type === 'stacked')
}

export const CHART_DIMENSIONS = new Set<PropertyType>([
  'select',
  'multi_select',
  'status',
  'person',
  'date',
  'relation',
])
export const CHART_MEASURES = new Set<PropertyType>(['number', 'formula', 'rollup'])

export const WRAP_LIMITS = [1, 2, 3, 'all'] as const
export type WrapLimit = (typeof WRAP_LIMITS)[number]

export const WRAPPABLE_TYPES: ReadonlySet<PropertyType> = new Set<PropertyType>([
  'title',
  'text',
  'url',
  'select',
  'multi_select',
  'relation',
  'page',
  'mention',
  'person',
])

export const ROW_OPEN_MODES = ['side', 'center', 'full'] as const
export type RowOpenMode = (typeof ROW_OPEN_MODES)[number]

export const ROW_LIMITS = [10, 25, 50, 100] as const
export type RowLimit = (typeof ROW_LIMITS)[number] | null

export const GROUP_DATES_BY = ['day', 'week', 'month', 'year'] as const
export type GroupDatesBy = (typeof GROUP_DATES_BY)[number]

export interface ColorRule extends FilterLeaf {
  color: OptionColor
  /** The property whose cell takes the color; null for the whole row. */
  target: string | null
}

export interface ViewConfig {
  visible_properties: string[] | null
  property_widths: Record<string, number>
  property_wrap_limits: Partial<Record<string, WrapLimit>>
  filter: FilterNode | null
  sorts: Sort[]
  group_by: string | null
  /** How the dates of the property the rows are grouped by make groups. */
  group_dates_by: GroupDatesBy
  group_order: GroupKey[]
  hidden_groups: GroupKey[]
  hide_empty_groups: boolean
  show_empty_no_value: boolean
  date_property: string | null
  /** The place that puts each row on a map. */
  place_property: string | null
  /** What a gallery card shows: a files property, `PAGE_COVER`, `'body'` or nothing (null). */
  cover: string | null
  card_size: 'small' | 'medium' | 'large'
  wrap_cells: boolean
  row_limit: RowLimit
  row_open: RowOpenMode
  /** A second property that splits a board into lanes. */
  subgroup_by: string | null
  /** The relation to this database that holds the parent of each row, shown as a tree. */
  nest_by: string | null
  /** The table keeps its columns up to this property in sight; null: the title only. */
  frozen: string | null
  /** The first condition a row meets colors it, or the cell of its target. */
  colors: ColorRule[]
  /** `{property id: function}`: the calculations under the columns, in the table and the board. */
  calculations: Record<string, string>
  chart?: ChartConfig | null
  /** The row template New starts from in this view; null: an empty row. */
  default_template: string | null
  /** Until it is unlocked, filters, sorts and groups change only for whoever sets them. */
  locked: boolean
}

/** The `cover` of a gallery that shows the cover of each row's page on its card. */
export const PAGE_COVER = 'page_cover'

export const DEFAULT_CONFIG: ViewConfig = {
  visible_properties: null,
  property_widths: {},
  property_wrap_limits: {},
  filter: null,
  sorts: [],
  group_by: null,
  group_dates_by: 'month',
  group_order: [],
  hidden_groups: [],
  hide_empty_groups: false,
  show_empty_no_value: false,
  date_property: null,
  place_property: null,
  cover: null,
  card_size: 'medium',
  wrap_cells: false,
  row_limit: 25,
  row_open: 'center',
  subgroup_by: null,
  nest_by: null,
  frozen: null,
  colors: [],
  calculations: {},
  default_template: null,
  locked: false,
}

/** The configuration of a view with every key present. */
export function viewConfig(view: View | undefined): ViewConfig {
  return { ...DEFAULT_CONFIG, ...((view?.config ?? {}) as Partial<ViewConfig>) }
}

/** Supported columns inherit the view's wrap setting until given an explicit limit. */
export function columnWrapLimit(config: ViewConfig, prop: Property): WrapLimit | undefined {
  if (!WRAPPABLE_TYPES.has(prop.type)) return undefined
  return config.property_wrap_limits[prop.id] ?? (config.wrap_cells ? 'all' : 1)
}

/** Types whose value people write; the others are computed or kept by the server. */
export const EDITABLE_TYPES: ReadonlySet<PropertyType> = new Set<PropertyType>([
  'title',
  'text',
  'number',
  'select',
  'multi_select',
  'status',
  'date',
  'checkbox',
  'url',
  'email',
  'phone',
  'place',
  'person',
  'files',
  'relation',
  'page',
  'mention',
])

/** Cells that show other things by name and are written as ids. */
export const REFERENCE_TYPES: ReadonlySet<PropertyType> = new Set<PropertyType>([
  'relation',
  'page',
  'mention',
  'files',
])

export const OPTION_TYPES: ReadonlySet<PropertyType> = new Set<PropertyType>([
  'select',
  'multi_select',
  'status',
])

export const GROUPABLE_TYPES: ReadonlySet<PropertyType> = new Set<PropertyType>([
  'select',
  'multi_select',
  'status',
  'person',
  'relation',
  'checkbox',
  'number',
  'text',
  'date',
  'created_time',
  'last_edited_time',
])

/** Whether a property can hold the parent of a row: a relation of the database to itself whose
 * other side lists the sub-items. That side is the answer. */
export function subItemsOf(prop: Property | undefined, properties: Property[]): Property | null {
  if (prop?.type !== 'relation' || !prop.config.two_way) return null
  return properties.find((item) => item.id === prop.config.related_property_id) ?? null
}

/** What a cell of mentions names. The id is written back: of a page, a row or a database, `@` and
 * the id of a person, or a day. */
export interface MentionValue {
  id: string
  kind: 'person' | 'date' | 'doc' | 'row' | 'database' | 'html' | 'whiteboard'
  title: string
  icon: string | null
}

/** A pull request that names a row, as its cell shows it. */
export interface PullRequestValue {
  id: string
  title: string
  number: number | null
  repository: string | null
  state: 'open' | 'draft' | 'merged' | 'closed'
  url: string | null
}

export const DATE_TYPES: ReadonlySet<PropertyType> = new Set<PropertyType>([
  'date',
  'created_time',
  'last_edited_time',
])

export const NOT_SORTABLE: ReadonlySet<PropertyType> = new Set<PropertyType>([
  'relation',
  'page',
  'mention',
  'files',
  'button',
  'pull_requests',
])

/** The order the type picker lists them in. */
export const PICKABLE_TYPES: PropertyType[] = [
  'text',
  'number',
  'select',
  'multi_select',
  'status',
  'date',
  'person',
  'checkbox',
  'button',
  'url',
  'email',
  'phone',
  'place',
  'files',
  'relation',
  'page',
  'mention',
  'sub_pages',
  'rollup',
  'formula',
  'created_time',
  'created_by',
  'last_edited_time',
  'last_edited_by',
  'unique_id',
  'pull_requests',
]

/** Whether people write its values: not those computed, nor those filled from a source. */
export function isEditable(prop: Pick<Property, 'type'> & { synced?: boolean }): boolean {
  return !prop.synced && EDITABLE_TYPES.has(prop.type)
}

export function optionsOf(prop: Pick<Property, 'config'> | undefined): SelectOption[] {
  const options = (prop?.config as { options?: SelectOption[] } | undefined)?.options
  return Array.isArray(options) ? options : []
}
