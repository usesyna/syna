import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import type { Workspace } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { SearchField, Select } from '@/components/ui/Input'
import { useGroups } from '@/features/people/groups'
import type { PeopleGroup } from '@/features/people/groups'
import { formatNumber } from '@/lib/format'
import type { Analysis, Choices } from './api'
import { headingClasses, SEARCHED } from './model'

const PAGE = 50
type SourceGroup = Analysis['groups'][number]

/** The groups the backup names without saying who is in them: which group of here each one is.
 * One with the same name is only pointed at, never chosen: its people may be others. */
export function Groups({
  groups,
  workspace,
  onChoose,
}: {
  groups: SourceGroup[]
  workspace: Workspace
  onChoose: (groups: NonNullable<Choices['groups']>) => void
}) {
  const { t } = useTranslation('atlassianImport')
  const id = useId()
  const here = useGroups(workspace.id)
  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(PAGE)
  const words = query.trim().toLocaleLowerCase()
  const found = groups.filter((group) => group.name.toLocaleLowerCase().includes(words))
  return (
    <section aria-labelledby={id} className="grid gap-3">
      <div className="grid gap-1">
        <h2 id={id} className={headingClasses}>
          {t('groups.title')}
        </h2>
        <p className="max-w-(--measure) text-sm text-fg-muted">
          {t('groups.help')} {here.data?.length === 0 ? t('groups.none') : null}
        </p>
      </div>
      {groups.length > SEARCHED ? (
        <SearchField
          label={t('groups.find')}
          placeholder={t('groups.find')}
          value={query}
          onValueChange={(value) => {
            setQuery(value)
            setLimit(PAGE)
          }}
          className="w-full sm:w-72"
        />
      ) : null}
      {found.length ? (
        <ul className="divide-y divide-border border-y border-border">
          {found.slice(0, limit).map((group) => (
            <GroupRow
              key={group.name}
              group={group}
              here={here.data ?? []}
              onChoose={(groupId) => onChoose({ [group.name]: groupId })}
            />
          ))}
        </ul>
      ) : (
        <p role="status" className="text-sm text-fg-muted">
          {t('groups.nothing')}
        </p>
      )}
      {found.length > limit ? (
        <div>
          <Button size="sm" onClick={() => setLimit(limit + PAGE)}>
            {t('review.places.more', { count: Math.min(PAGE, found.length - limit) })}
          </Button>
        </div>
      ) : null}
    </section>
  )
}

function GroupRow({
  group,
  here,
  onChoose,
}: {
  group: SourceGroup
  here: PeopleGroup[]
  onChoose: (groupId: string | null) => void
}) {
  const { t, i18n } = useTranslation('atlassianImport')
  const chosen = here.find((one) => one.id === group.group_id)
  return (
    <li className="grid gap-2 py-3 sm:grid-cols-[minmax(0,1fr)_17rem] sm:gap-4">
      <div className="grid min-w-0 content-start gap-0.5 leading-snug">
        <span className="font-medium wrap-anywhere">{group.name}</span>
        <span className="text-sm text-fg-muted">
          {chosen
            ? t('groups.reads', {
                count: chosen.people.length,
                formatted: formatNumber(chosen.people.length, i18n.language),
              })
            : group.suggested
              ? t('groups.suggested', { name: group.suggested.name })
              : t('groups.nobody')}
        </span>
      </div>
      <Select
        aria-label={t('groups.which', { name: group.name })}
        value={group.group_id ?? ''}
        onChange={(event) => onChoose(event.target.value || null)}
      >
        <option value="">{t('groups.unmatched')}</option>
        {here.map((one) => (
          <option key={one.id} value={one.id}>
            {one.name}
          </option>
        ))}
      </Select>
    </li>
  )
}
