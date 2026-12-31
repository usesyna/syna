import { Command } from 'cmdk'
import { ChevronDown } from 'lucide-react'
import { useId, useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { Workspace } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { SearchField, Select } from '@/components/ui/Input'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/Popover'
import { useMembers } from '@/features/people/api'
import type { Member } from '@/features/people/api'
import { useDebouncedValue } from '@/features/search/api'
import { formatNumber } from '@/lib/format'
import { usePeople } from './api'
import type { Analysis, PeopleFilter, Person } from './api'
import { headingClasses } from './model'

const FILTERS: PeopleFilter[] = ['without_account', 'matched', 'by_hand', 'inactive']
/** Of the members, how many are offered at once: the rest is found by name. */
const OFFERED = 50

/** Who each person of the backup is here. Nobody is invited: the others stay as a name. */
export function People({
  importId,
  product,
  counts,
  workspace,
  onChoose,
}: {
  importId: string
  product: 'confluence' | 'jira'
  counts: NonNullable<Analysis['people_counts']>
  workspace: Workspace
  onChoose: (people: Record<string, string | null>) => void
}) {
  const { t, i18n } = useTranslation('atlassianImport')
  const id = useId()
  const members = useMembers(workspace.id)
  const [query, setQuery] = useState('')
  const [only, setOnly] = useState<PeopleFilter>()
  const people = usePeople(importId, useDebouncedValue(query.trim(), 250), only)
  const candidates = useMemo(
    () =>
      (members.data ?? [])
        .filter((member) => member.status === 'active' && member.role !== 'guest')
        .sort((a, b) => a.name.localeCompare(b.name)),
    [members.data],
  )
  const shown = people.data?.pages.flatMap((page) => page.items) ?? []
  const total = people.data?.pages[0]?.total ?? 0
  const number = (value: number) => formatNumber(value, i18n.language)
  if (!counts.total) return null
  return (
    <section aria-labelledby={id} className="grid gap-3">
      <div className="grid gap-1">
        <h2 id={id} className={headingClasses}>
          {t('people.title')}
        </h2>
        <p className="max-w-(--measure) text-sm text-fg-muted">
          {t('people.matched', {
            count: counts.matched,
            formatted: number(counts.matched),
            total: number(counts.total),
          })}{' '}
          {counts.without_account
            ? t('people.without', {
                count: counts.without_account,
                formatted: number(counts.without_account),
              })
            : null}{' '}
          {t(`people.help.${product}`)}
        </p>
      </div>
      <div className="flex flex-wrap gap-2">
        <SearchField
          label={t('people.find')}
          placeholder={t('people.find')}
          value={query}
          onValueChange={setQuery}
          className="w-full sm:w-72"
        />
        <Select
          aria-label={t('people.show')}
          value={only ?? ''}
          onChange={(event) => setOnly((event.target.value || undefined) as PeopleFilter)}
          className="w-full sm:w-64"
        >
          <option value="">{t('people.filters.all', { formatted: number(counts.total) })}</option>
          {FILTERS.map((filter) => (
            <option key={filter} value={filter}>
              {t(`people.filters.${filter}`, { formatted: number(counts[filter]) })}
            </option>
          ))}
        </Select>
      </div>
      {people.isError ? (
        <LoadError
          error={people.error}
          onRetry={() => void people.refetch()}
          className="p-0 sm:p-0"
        />
      ) : people.isPending ? (
        <ListLoading />
      ) : (
        <>
          <p role="status" className={total ? 'sr-only' : 'text-sm text-fg-muted'}>
            {total ? t('people.found', { count: total }) : t('people.nobody')}
          </p>
          {shown.length ? (
            <ul className="divide-y divide-border border-y border-border">
              {shown.map((person) => (
                <PersonRow
                  key={person.id}
                  person={person}
                  candidates={candidates}
                  onChoose={(userId) => onChoose({ [person.id]: userId })}
                />
              ))}
            </ul>
          ) : null}
          {people.hasNextPage ? (
            <div>
              <Button
                size="sm"
                loading={people.isFetchingNextPage}
                onClick={() => void people.fetchNextPage()}
              >
                {t('more')}
              </Button>
            </div>
          ) : null}
        </>
      )}
    </section>
  )
}

function PersonRow({
  person,
  candidates,
  onChoose,
}: {
  person: Person
  candidates: Member[]
  onChoose: (userId: string | null) => void
}) {
  const { t } = useTranslation('atlassianImport')
  // Shown as chosen at once; what the server answers then takes its place.
  const [chosen, setChosen] = useState<{ from: string | null; to: string | null }>()
  const userId = chosen && chosen.from === person.user_id ? chosen.to : person.user_id
  const member = candidates.find((one) => one.user_id === userId)
  const status = !person.active
    ? 'inactive'
    : userId === null
      ? person.email
        ? 'waiting'
        : 'noAddress'
      : userId === person.user_id && person.matched_by === 'address'
        ? 'address'
        : 'hand'
  return (
    <li className="grid gap-2 py-2.5 sm:grid-cols-[minmax(0,1fr)_17rem] sm:items-center sm:gap-4">
      <span className="grid min-w-0 gap-0.5 leading-snug">
        <span className="font-medium wrap-anywhere">{person.name || person.username}</span>
        <span className="text-sm wrap-anywhere text-fg-muted">
          {[person.email, t(`people.status.${status}`)].filter(Boolean).join(' · ')}
        </span>
      </span>
      <MemberPick
        label={t('people.who', { name: person.name || person.username })}
        value={userId ? (member?.name ?? t('people.member')) : null}
        candidates={candidates}
        onChoose={(to) => {
          setChosen({ from: person.user_id, to })
          onChoose(to)
        }}
      />
    </li>
  )
}

const itemClasses =
  'flex min-h-(--row-height) cursor-pointer items-center rounded-xs px-2 py-1 text-sm select-none data-[selected=true]:bg-muted'

/** A member, found by name or address: a list of all of them would be too long in every row. */
function MemberPick({
  label,
  value,
  candidates,
  onChoose,
}: {
  label: string
  /** The name of who is chosen. */
  value: string | null
  candidates: Member[]
  onChoose: (userId: string | null) => void
}) {
  const { t } = useTranslation('atlassianImport')
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const words = query.trim().toLocaleLowerCase()
  const found = candidates.filter((member) =>
    `${member.name} ${member.email}`.toLocaleLowerCase().includes(words),
  )
  const pick = (userId: string | null) => {
    setOpen(false)
    setQuery('')
    onChoose(userId)
  }
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button
          aria-label={`${label}: ${value ?? t('people.nameOnly')}`}
          className="w-full justify-between font-normal"
        >
          <span className={value ? 'truncate' : 'truncate text-fg-muted'}>
            {value ?? t('people.nameOnly')}
          </span>
          <ChevronDown aria-hidden className="size-3.5 shrink-0 text-fg-subtle" />
        </Button>
      </PopoverTrigger>
      <PopoverContent className="p-0" align="end">
        <Command label={label} loop shouldFilter={false}>
          <Command.Input
            autoFocus
            value={query}
            onValueChange={setQuery}
            placeholder={t('people.findMember')}
            className="h-10 w-full border-b border-border bg-transparent px-3 text-sm caret-accent outline-none placeholder:text-fg-subtle"
          />
          <Command.List className="max-h-72 overflow-y-auto p-1">
            {value && !words ? (
              <Command.Item value="name-only" onSelect={() => pick(null)} className={itemClasses}>
                {t('people.nameOnly')}
              </Command.Item>
            ) : null}
            {found.slice(0, OFFERED).map((member) => (
              <Command.Item
                key={member.user_id}
                value={member.user_id}
                onSelect={() => pick(member.user_id)}
                className={itemClasses}
              >
                <span className="grid min-w-0 leading-snug">
                  <span className="truncate font-medium">{member.name}</span>
                  <span className="truncate text-xs text-fg-subtle">{member.email}</span>
                </span>
              </Command.Item>
            ))}
            {found.length ? null : (
              <p className="px-2 py-3 text-xs text-fg-subtle">{t('people.nobody')}</p>
            )}
          </Command.List>
          {found.length > OFFERED ? (
            <p className="border-t border-border px-3 py-2 text-xs text-fg-subtle">
              {t('people.typeMore', { count: found.length - OFFERED })}
            </p>
          ) : null}
        </Command>
      </PopoverContent>
    </Popover>
  )
}
