import { ChevronDown, X } from 'lucide-react'
import type { RefObject } from 'react'
import { useTranslation } from 'react-i18next'
import { useLevels, useProjects } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { Chip } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { iconXs } from '@/components/ui/icon'
import { SearchField } from '@/components/ui/Input'
import { useCurrentWorkspace, useIsPersonal } from '@/features/shell/WorkspaceContext'
import { SOURCE_FILTERS } from './describe'
import { KIND_FILTERS, hasFilters } from './filters'
import type { MemoryFilters } from './filters'
import { useSourceName } from './marks'

export interface FilterOption {
  value: string
  label: string
  /** How many results have it, among the ones the person can see. */
  count?: number
}

const ALL = '__all'

/** A chip that shows the chosen value, or the name of the filter while none is chosen. */
export function FilterMenu({
  label,
  value,
  options,
  onChange,
}: {
  label: string
  value: string | undefined
  options: FilterOption[]
  onChange: (value: string | undefined) => void
}) {
  const { t } = useTranslation('memories')
  const chosen = options.find((option) => option.value === value)
  const trigger = (
    <DropdownMenuTrigger asChild>
      <Chip
        pressed={Boolean(chosen)}
        aria-label={chosen ? `${label}: ${chosen.label}` : label}
        className={chosen ? 'rounded-r-none pr-1.5' : undefined}
      >
        {chosen ? (
          <>
            <span className="font-medium opacity-75">{label}</span>
            {chosen.label}
          </>
        ) : (
          <>
            {label}
            <ChevronDown aria-hidden className={`${iconXs} -mr-0.5 opacity-70`} />
          </>
        )}
      </Chip>
    </DropdownMenuTrigger>
  )
  return (
    <DropdownMenu>
      {chosen ? (
        <span className="inline-flex">
          {trigger}
          <button
            type="button"
            aria-label={t('filters.remove', { name: label })}
            onClick={() => onChange(undefined)}
            className="grid h-(--control-sm) w-6 cursor-pointer place-items-center rounded-r-sm bg-secondary-soft text-secondary-text shadow-[inset_0_0_0_1px_color-mix(in_srgb,var(--color-secondary-text)_28%,transparent)] transition-colors duration-(--duration-fast) ease-out hover:bg-secondary hover:text-on-secondary"
          >
            <X aria-hidden className={iconXs} />
          </button>
        </span>
      ) : (
        trigger
      )}
      <DropdownMenuContent align="start" className="max-h-80 overflow-y-auto">
        <DropdownMenuRadioGroup
          value={value ?? ALL}
          onValueChange={(next) => onChange(next === ALL ? undefined : next)}
        >
          <DropdownMenuRadioItem value={ALL}>{t('filters.any')}</DropdownMenuRadioItem>
          {options.map((option) => (
            <DropdownMenuRadioItem key={option.value} value={option.value}>
              {option.count === undefined ? (
                option.label
              ) : (
                <span className="flex items-baseline gap-4">
                  <span className="min-w-0 flex-1 truncate">{option.label}</span>
                  <span className="text-xs text-fg-subtle tabular-nums">{option.count}</span>
                </span>
              )}
            </DropdownMenuRadioItem>
          ))}
        </DropdownMenuRadioGroup>
      </DropdownMenuContent>
    </DropdownMenu>
  )
}

interface FilterBarProps {
  filters: MemoryFilters
  onChange: (filters: MemoryFilters) => void
  /** The list is fixed to one project (a project's tab): no project filter. */
  fixedProject?: boolean
}

/** The text filter: beside the page title on wide screens, above the chips on a phone. */
export function FilterSearch({
  filters,
  onChange,
  searchRef,
  className,
}: FilterBarProps & { searchRef?: RefObject<HTMLInputElement | null>; className?: string }) {
  const { t } = useTranslation('memories')
  return (
    <SearchField
      ref={searchRef}
      shortcut="/"
      label={t('filters.text')}
      placeholder={t('filters.textPlaceholder')}
      value={filters.q ?? ''}
      onValueChange={(q) => onChange({ ...filters, q: q || undefined })}
      className={className}
    />
  )
}

export function FilterBar({ filters, onChange, fixedProject = false }: FilterBarProps) {
  const { t } = useTranslation('memories')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const isPersonal = useIsPersonal()
  const projects = useProjects(workspace.id).data ?? []
  const levels = useLevels(workspace.id).data ?? []
  const sourceName = useSourceName()
  const set = (change: Partial<MemoryFilters>) => onChange({ ...filters, ...change })

  return (
    <div className="flex flex-wrap items-center gap-2">
      <div
        role="group"
        aria-label={t('filters.label')}
        className="flex flex-wrap gap-1.5 max-sm:-mx-4 max-sm:w-[calc(100%+2rem)] max-sm:flex-nowrap max-sm:overflow-x-auto max-sm:px-4 max-sm:py-0.5 max-sm:[scrollbar-width:none] max-sm:*:shrink-0"
      >
        {projects.length > 1 && !fixedProject ? (
          <FilterMenu
            label={t('filters.project')}
            value={filters.project}
            options={projects.map((project) => ({ value: project.slug, label: project.name }))}
            onChange={(project) => set({ project })}
          />
        ) : null}
        <FilterMenu
          label={t('filters.kind')}
          value={filters.kind}
          options={KIND_FILTERS.map((kind) => ({ value: kind, label: t(`kinds.${kind}`) }))}
          onChange={(kind) => set({ kind: kind as MemoryFilters['kind'] })}
        />
        <FilterMenu
          label={t('filters.source')}
          value={filters.source}
          options={SOURCE_FILTERS.map((source) => ({ value: source, label: sourceName(source) }))}
          onChange={(source) => set({ source })}
        />
        {isPersonal ? null : (
          <FilterMenu
            label={t('filters.level')}
            value={filters.level === undefined ? undefined : String(filters.level)}
            options={levels.map((level) => ({
              value: String(level.rank),
              label: levelName(level, tCommon),
            }))}
            onChange={(level) => set({ level: level === undefined ? undefined : Number(level) })}
          />
        )}
        <FilterMenu
          label={t('filters.verified')}
          value={filters.verified === undefined ? undefined : filters.verified ? 'yes' : 'no'}
          options={[
            { value: 'yes', label: t('filters.verifiedYes') },
            { value: 'no', label: t('filters.verifiedNo') },
          ]}
          onChange={(verified) =>
            set({ verified: verified === undefined ? undefined : verified === 'yes' })
          }
        />
        <Chip
          pressed={Boolean(filters.mine)}
          onClick={() => set({ mine: !filters.mine || undefined })}
        >
          {t('filters.mine')}
        </Chip>
      </div>
      {hasFilters(filters) ? (
        <Button variant="ghost" size="xs" onClick={() => onChange({})}>
          {t('filters.clear')}
        </Button>
      ) : null}
    </div>
  )
}
