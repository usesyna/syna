import { ChevronDown, Trash2, Upload, X } from 'lucide-react'
import { useLayoutEffect, useRef } from 'react'
import type { KeyboardEvent, ReactNode, Ref } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { iconSm } from '@/components/ui/icon'
import { SearchField } from '@/components/ui/Input'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Tooltip } from '@/components/ui/Tooltip'
import type { Schemas } from '@/api/client'
import { cn } from '@/lib/cn'
import { formatNumber } from '@/lib/format'
import type { FilesSummary } from './api'
import { agentName } from './marks'
import { ORIGINS, TYPE_GROUPS } from './filters'
import type { FilesFilters, FilesView } from './filters'

type UploaderFacet = Schemas['UploaderFacet']

const chipClasses = cn(
  'inline-flex h-(--control-sm) shrink-0 cursor-pointer items-center gap-1.5 rounded-sm px-2.5 text-sm whitespace-nowrap text-fg-muted',
  'transition-colors duration-(--duration-fast) ease-out hover:bg-glass-hover hover:text-fg',
  'data-[state=open]:bg-glass-active data-[state=open]:text-fg',
  'focus-visible:shadow-focus focus-visible:outline-none press',
)
const chipOn =
  'bg-secondary-soft font-medium text-secondary-text hover:bg-secondary-soft hover:text-secondary-text'

/** A filter as a light menu: its name, or its value once chosen with a way to clear it. */
function FilterChip({
  label,
  value,
  clearLabel,
  onClear,
  children,
}: {
  label: string
  value: string | undefined
  clearLabel: string
  onClear: () => void
  children: ReactNode
}) {
  return (
    <span className="inline-flex shrink-0 items-center">
      <DropdownMenu>
        <DropdownMenuTrigger
          className={cn(chipClasses, value && cn(chipOn, 'rounded-r-none pr-1.5'))}
        >
          {value ?? label}
          {value ? null : <ChevronDown aria-hidden className={iconSm} />}
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" className="min-w-60">
          {children}
        </DropdownMenuContent>
      </DropdownMenu>
      {value ? (
        <button
          type="button"
          aria-label={clearLabel}
          onClick={onClear}
          className={cn(chipClasses, chipOn, 'rounded-l-none px-1.5 pl-1 opacity-90')}
        >
          <X aria-hidden className={iconSm} />
        </button>
      ) : null}
    </span>
  )
}

interface FilterBarProps {
  filters: FilesFilters
  onChange: (next: FilesFilters) => void
  summary: FilesSummary | undefined
  searchRef: Ref<HTMLInputElement>
  /** Keys of the search field once Escape has cleared it: ↓ and Enter go to the files. */
  onSearchKey?: (event: KeyboardEvent<HTMLInputElement>) => void
  canEdit: boolean
  onUpload: () => void
  /** The bar's height as it wraps, for what sticks below it. */
  onHeight: (height: number) => void
}

/**
 * The glass bar over the ledger, sticky under the top bar: search by name, the
 * filters, the choice of view, the trash and the upload.
 */
export function FilterBar({
  filters,
  onChange,
  summary,
  searchRef,
  onSearchKey,
  canEdit,
  onUpload,
  onHeight,
}: FilterBarProps) {
  const { t, i18n } = useTranslation('files')
  const bar = useRef<HTMLDivElement>(null)
  const report = useRef(onHeight)
  useLayoutEffect(() => {
    report.current = onHeight
  })
  useLayoutEffect(() => {
    const element = bar.current
    if (!element) return
    const observer = new ResizeObserver(() => report.current(element.offsetHeight))
    observer.observe(element)
    report.current(element.offsetHeight)
    return () => observer.disconnect()
  }, [])
  const searching = filters.q.trim().length > 0
  const view: FilesView = searching ? 'all' : filters.view
  const count = (value: number | undefined) =>
    value === undefined ? undefined : formatNumber(value, i18n.language)
  const typeCount = new Map(summary?.types.map((item) => [item.type_group, item.count]))
  const originCount = new Map(summary?.origins.map((item) => [item.origin, item.count]))
  const uploaders = summary?.uploaders ?? []
  const facetName = (uploader: UploaderFacet | undefined, long: boolean) =>
    uploader?.kind === 'agent'
      ? agentName({ client_name: uploader.name, owner_name: uploader.owner_name }, long, t)
      : (uploader?.name ?? t('library.someone'))
  const set = (change: Partial<FilesFilters>) => onChange({ ...filters, ...change })
  const byLabel = !filters.by
    ? undefined
    : filters.by === 'agents' || filters.by === 'people'
      ? t(`library.bar.${filters.by}`)
      : facetName(
          uploaders.find((item) => item.key === filters.by),
          false,
        )

  return (
    <div
      ref={bar}
      className={cn(
        'glass-bar sticky top-(--topbar-height) z-(--z-bar) flex flex-wrap items-center gap-1.5 border-y border-border px-4 py-2.5 sm:px-8',
      )}
    >
      <SearchField
        ref={searchRef}
        value={filters.q}
        onValueChange={(q) => set({ q })}
        onKeyDown={(event) => {
          if (event.key === 'Escape' && filters.q) {
            event.preventDefault()
            set({ q: '' })
          } else {
            onSearchKey?.(event)
          }
        }}
        label={t('library.bar.search')}
        placeholder={t('library.bar.search')}
        shortcut="/"
        autoComplete="off"
        className="mr-1 w-75 shrink-0 max-[820px]:w-full max-[820px]:shrink"
      />
      <div className="flex min-w-0 items-center gap-1 max-[820px]:-mx-1 max-[820px]:w-[calc(100%+0.5rem)] max-[820px]:overflow-x-auto max-[820px]:px-1 max-[820px]:[scrollbar-width:none]">
        <FilterChip
          label={t('library.bar.type')}
          value={filters.type ? t(`library.types.${filters.type}`) : undefined}
          clearLabel={t('library.bar.clear', { name: t('library.bar.type') })}
          onClear={() => set({ type: undefined })}
        >
          <DropdownMenuLabel>{t('library.bar.type')}</DropdownMenuLabel>
          <DropdownMenuRadioGroup
            value={filters.type ?? ''}
            onValueChange={(value) => set({ type: TYPE_GROUPS.find((item) => item === value) })}
          >
            {TYPE_GROUPS.map((type) => (
              <DropdownMenuRadioItem key={type} value={type}>
                <span className="flex-1">{t(`library.types.${type}`)}</span>
                <span className="text-xs text-fg-subtle tabular-nums">
                  {count(typeCount.get(type) ?? 0)}
                </span>
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
        </FilterChip>
        <FilterChip
          label={t('library.bar.by')}
          value={byLabel}
          clearLabel={t('library.bar.clear', { name: t('library.bar.by') })}
          onClear={() => set({ by: undefined })}
        >
          <DropdownMenuLabel>{t('library.bar.by')}</DropdownMenuLabel>
          <DropdownMenuRadioGroup
            value={filters.by ?? ''}
            onValueChange={(value) => set({ by: value || undefined })}
          >
            <DropdownMenuRadioItem value="people">{t('library.bar.people')}</DropdownMenuRadioItem>
            <DropdownMenuRadioItem value="agents">{t('library.bar.agents')}</DropdownMenuRadioItem>
            {uploaders.length ? <DropdownMenuSeparator /> : null}
            {uploaders.map((uploader) => (
              <DropdownMenuRadioItem key={uploader.key} value={uploader.key}>
                <span className="min-w-0 flex-1 truncate">{facetName(uploader, true)}</span>
                <span className="text-xs text-fg-subtle tabular-nums">{count(uploader.count)}</span>
              </DropdownMenuRadioItem>
            ))}
          </DropdownMenuRadioGroup>
        </FilterChip>
        <FilterChip
          label={t('library.bar.origin')}
          value={filters.origin ? t(`library.origins.${filters.origin}`) : undefined}
          clearLabel={t('library.bar.clear', { name: t('library.bar.origin') })}
          onClear={() => set({ origin: undefined })}
        >
          <DropdownMenuLabel>{t('library.bar.origin')}</DropdownMenuLabel>
          <DropdownMenuRadioGroup
            value={filters.origin ?? ''}
            onValueChange={(value) => set({ origin: ORIGINS.find((item) => item === value) })}
          >
            {ORIGINS.map((origin, index) => (
              <span key={origin} className="contents">
                {index === 3 ? <DropdownMenuSeparator /> : null}
                <DropdownMenuRadioItem value={origin}>
                  <span className="flex-1">{t(`library.origins.${origin}`)}</span>
                  {origin === 'noimport' ? null : (
                    <span className="text-xs text-fg-subtle tabular-nums">
                      {count(originCount.get(origin) ?? 0)}
                    </span>
                  )}
                </DropdownMenuRadioItem>
              </span>
            ))}
          </DropdownMenuRadioGroup>
        </FilterChip>
      </div>
      <span className="flex-1 max-[820px]:hidden" />
      <SegmentedControl<FilesView>
        label={t('library.bar.view')}
        value={view}
        onValueChange={(next) => set({ view: next, q: next === 'batches' ? '' : filters.q })}
        options={[
          { value: 'batches', label: t('library.bar.byUpload') },
          { value: 'all', label: t('library.bar.allFiles') },
        ]}
      />
      {canEdit ? (
        <>
          <Tooltip content={t('library.bar.trashHint')}>
            <Button
              variant="ghost"
              size="sm"
              aria-pressed={filters.trash}
              onClick={() => set({ trash: !filters.trash, lens: undefined })}
              className="max-[820px]:ml-auto"
            >
              <Trash2 aria-hidden />
              {t('library.bar.trash')}
            </Button>
          </Tooltip>
          <Button variant="primary" size="sm" onClick={onUpload}>
            <Upload aria-hidden />
            {t('library.bar.upload')}
          </Button>
        </>
      ) : null}
    </div>
  )
}
