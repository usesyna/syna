import type { TFunction } from 'i18next'
import { FileText } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Avatar } from '@/components/ui/Avatar'
import { InvitedTag } from '@/features/people/invited'
import { useDatabaseContext } from '../context'
import { dateGroupName } from '../model/groups'
import { DATE_TYPES } from '../model/types'
import type { GroupDatesBy, Property, PropertyType, QueryGroup } from '../model/types'
import { formatNumber, optionById } from '../model/values'
import type { CellContext } from '../model/values'
import { useViewControls } from '../viewContext'
import { OptionPill } from './look'

const VALUE_GROUPS: ReadonlySet<PropertyType> = new Set<PropertyType>([
  ...DATE_TYPES,
  'checkbox',
  'number',
  'text',
])

export function GroupLabel({ prop, group }: { prop: Property; group: QueryGroup }) {
  const { t } = useTranslation('databases')
  const { config } = useViewControls()
  const { cells } = useDatabaseContext()
  const { key, relation } = group
  const name = groupName(prop, group, cells, t, config.group_dates_by)
  if (key === null) {
    return <span className="text-fg-muted">{name}</span>
  }
  if (prop.type === 'person') {
    const waiting = cells.invited?.(key)
    if (waiting) return <InvitedTag person={waiting} name={name} />
    return (
      <span className="inline-flex items-center gap-1.5">
        <Avatar name={name} userId={key} size="xs" decorative />
        {name}
      </span>
    )
  }
  if (prop.type === 'relation') {
    return (
      <span className="inline-flex min-w-0 items-center gap-1.5">
        {relation?.icon ? (
          <span aria-hidden className="shrink-0 text-xs">
            {relation.icon}
          </span>
        ) : (
          <FileText aria-hidden className="size-3.5 shrink-0 text-fg-subtle" />
        )}
        <span className="truncate">{name}</span>
      </span>
    )
  }
  const option = optionById(prop, key)
  if (VALUE_GROUPS.has(prop.type)) return <span className="truncate">{name}</span>
  if (!option) return <span className="text-fg-muted">{name}</span>
  return <OptionPill option={option} status={prop.type === 'status'} />
}

/** The plain name of a group, for announcements and labels. */
export function groupName(
  prop: Property,
  { key, relation }: QueryGroup,
  { userName, locale }: CellContext,
  t: TFunction<'databases'>,
  datesBy: GroupDatesBy,
): string {
  if (key === null) {
    return t(prop.type === 'relation' ? 'group.noRelatedRows' : 'group.none', {
      name: prop.name,
    })
  }
  if (prop.type === 'person') return userName(key) ?? t('cell.someone')
  if (prop.type === 'relation') return relation?.title || t('untitled')
  if (DATE_TYPES.has(prop.type)) return dateGroupName(key, datesBy, locale)
  if (prop.type === 'checkbox') return t(key === 'true' ? 'group.checked' : 'group.unchecked')
  if (prop.type === 'number') return formatNumber(Number(key), prop.config, locale)
  if (prop.type === 'text') return key
  return optionById(prop, key)?.name ?? t('group.unknown')
}
