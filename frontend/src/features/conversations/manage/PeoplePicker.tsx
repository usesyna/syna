import { Check } from 'lucide-react'
import { useMemo, useState } from 'react'
import type { KeyboardEvent } from 'react'
import { useTranslation } from 'react-i18next'
import { Avatar } from '@/components/ui/Avatar'
import { SearchField } from '@/components/ui/Input'
import { cn } from '@/lib/cn'
import type { WorkspaceMember } from '../api'
import type { PeopleDirectory } from '../people'
import { PresenceDot } from '../presence/PresenceDot'
import { PersonName } from '@/features/account/status/PersonStatus'

/** Picks people of the workspace by name, with the keyboard or the pointer. */
export function PeoplePicker({
  people,
  selected,
  onToggle,
  exclude = [],
  disabled,
  autoFocus = true,
  label,
}: {
  people: PeopleDirectory
  selected: string[]
  onToggle: (userId: string) => void
  /** Not offered at all, such as people already in the conversation. */
  exclude?: string[]
  /** Offered but not pickable, with the reason. */
  disabled?: (person: WorkspaceMember) => string | null
  autoFocus?: boolean
  label: string
}) {
  const { t } = useTranslation('conversations')
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const shown = useMemo(() => {
    const text = query.trim().toLowerCase()
    return people.people.filter(
      (person) =>
        person.status === 'active' &&
        !exclude.includes(person.user_id) &&
        (!text ||
          person.name.toLowerCase().includes(text) ||
          person.email.toLowerCase().includes(text)),
    )
  }, [people.people, query, exclude])

  function onKeyDown(event: KeyboardEvent) {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const step = event.key === 'ArrowDown' ? 1 : -1
      setActive((current) => Math.max(0, Math.min(shown.length - 1, current + step)))
    } else if (event.key === 'Enter' && shown[active]) {
      event.preventDefault()
      const person = shown[active]
      if (!disabled?.(person)) onToggle(person.user_id)
    }
  }

  return (
    <div className="grid gap-2" onKeyDown={onKeyDown}>
      <SearchField
        autoFocus={autoFocus}
        label={label}
        placeholder={t('picker.placeholder')}
        value={query}
        onValueChange={(value) => {
          setQuery(value)
          setActive(0)
        }}
        aria-controls="people-picker"
        aria-activedescendant={shown[active] ? `person-${shown[active].user_id}` : undefined}
      />
      <ul
        id="people-picker"
        role="listbox"
        aria-multiselectable
        aria-label={label}
        className="max-h-64 overflow-y-auto rounded-md border border-glass-divider p-1"
      >
        {shown.length === 0 ? (
          <li className="px-2 py-3 text-sm text-fg-subtle">{t('picker.nobody')}</li>
        ) : null}
        {shown.map((person, index) => {
          const reason = disabled?.(person) ?? null
          const isSelected = selected.includes(person.user_id)
          return (
            <li
              key={person.user_id}
              id={`person-${person.user_id}`}
              role="option"
              aria-selected={isSelected}
              aria-disabled={reason ? true : undefined}
              onMouseEnter={() => setActive(index)}
              onClick={() => (reason ? null : onToggle(person.user_id))}
              className={cn(
                'flex min-h-10 cursor-pointer items-center gap-2.5 rounded-sm px-2 py-1',
                index === active && 'bg-glass-accent',
                reason && 'cursor-not-allowed text-fg-disabled',
              )}
            >
              <span className="relative">
                <Avatar name={person.name} userId={person.user_id} decorative />
                <PresenceDot
                  presence={people.presence(person.user_id)}
                  paused={Boolean(people.paused(person.user_id))}
                  className="absolute -right-0.5 -bottom-0.5 [--dot-ring:var(--color-raised)]"
                />
              </span>
              <span className="min-w-0 flex-1 leading-snug">
                <PersonName
                  name={
                    person.user_id === people.me
                      ? t('composer.you', { name: person.name })
                      : person.name
                  }
                  status={people.status(person.user_id)}
                  className="flex text-sm font-medium"
                />
                <span className="block truncate text-xs text-fg-subtle">
                  {reason ?? person.email}
                </span>
              </span>
              <span
                aria-hidden
                className={cn(
                  'grid size-4 place-items-center rounded-xs border',
                  isSelected
                    ? 'border-secondary bg-secondary text-on-secondary'
                    : 'border-border-control',
                )}
              >
                {isSelected ? <Check className="size-3 stroke-[2.4]" /> : null}
              </span>
            </li>
          )
        })}
      </ul>
    </div>
  )
}
