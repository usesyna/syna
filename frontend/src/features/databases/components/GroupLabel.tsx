import type { TFunction } from 'i18next'
import { FileText } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { Avatar } from '@/components/ui/Avatar'
import { useDatabaseContext } from '../context'
import type { Property, QueryGroup } from '../model/types'
import { optionById } from '../model/values'
import { OptionPill } from './look'

export function GroupLabel({ prop, group }: { prop: Property; group: QueryGroup }) {
  const { t } = useTranslation('databases')
  const { cells } = useDatabaseContext()
  const { key, relation } = group
  const name = groupName(prop, group, cells.userName, t)
  if (key === null) {
    return <span className="text-fg-muted">{name}</span>
  }
  if (prop.type === 'person') {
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
  if (!option) return <span className="text-fg-muted">{name}</span>
  return <OptionPill option={option} status={prop.type === 'status'} />
}

/** The plain name of a group, for announcements and labels. */
export function groupName(
  prop: Property,
  { key, relation }: QueryGroup,
  userName: (id: string) => string | undefined,
  t: TFunction<'databases'>,
): string {
  if (key === null) {
    return t(prop.type === 'relation' ? 'group.noRelatedRows' : 'group.none', {
      name: prop.name,
    })
  }
  if (prop.type === 'person') return userName(key) ?? t('cell.someone')
  if (prop.type === 'relation') return relation?.title || t('untitled')
  return optionById(prop, key)?.name ?? t('group.unknown')
}
