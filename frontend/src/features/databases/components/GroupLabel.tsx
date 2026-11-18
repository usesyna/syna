import { useTranslation } from 'react-i18next'
import { Avatar } from '@/components/ui/Avatar'
import { useDatabaseContext } from '../context'
import type { GroupKey, Property } from '../model/types'
import { optionById } from '../model/values'
import { OptionPill } from './look'

/** The name of a group: an option in its colour, a person, or "No <property>". */
export function GroupLabel({ prop, groupKey }: { prop: Property; groupKey: GroupKey }) {
  const { t } = useTranslation('databases')
  const { cells } = useDatabaseContext()
  if (groupKey === null) {
    return <span className="text-fg-muted">{t('group.none', { name: prop.name })}</span>
  }
  if (prop.type === 'person') {
    const name = cells.userName(groupKey) ?? t('cell.someone')
    return (
      <span className="inline-flex items-center gap-1.5">
        <Avatar name={name} userId={groupKey} size="xs" decorative />
        {name}
      </span>
    )
  }
  const option = optionById(prop, groupKey)
  if (!option) return <span className="text-fg-muted">{t('group.unknown')}</span>
  return <OptionPill option={option} status={prop.type === 'status'} />
}

/** The plain name of a group, for announcements and labels. */
export function groupName(
  prop: Property,
  groupKey: GroupKey,
  userName: (id: string) => string | undefined,
  t: (key: string, options?: Record<string, unknown>) => string,
): string {
  if (groupKey === null) return t('group.none', { name: prop.name })
  if (prop.type === 'person') return userName(groupKey) ?? t('cell.someone')
  return optionById(prop, groupKey)?.name ?? t('group.unknown')
}
