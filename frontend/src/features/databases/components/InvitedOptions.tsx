import { useTranslation } from 'react-i18next'
import { useDatabaseContext } from '../context'

/** People invited, in a list to choose from: those who can be chosen, and any already held. */
export function InvitedOptions({ held }: { held: unknown }) {
  const { t } = useTranslation('people')
  const { invitedPeople = [], cells } = useDatabaseContext()
  const ids = new Set(invitedPeople.map((person) => person.id))
  for (const id of Array.isArray(held) ? held : [held]) {
    if (typeof id === 'string' && cells.invited?.(id)) ids.add(id)
  }
  if (!ids.size) return null
  return (
    <optgroup label={t('invited.group')}>
      {[...ids].map((id) => (
        <option key={id} value={id}>
          {cells.userName(id) ?? t('invited.name')}
        </option>
      ))}
    </optgroup>
  )
}
