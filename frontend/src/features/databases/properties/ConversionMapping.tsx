import { Check, ChevronDown } from 'lucide-react'
import { DropdownMenu as MenuPrimitive } from 'radix-ui'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  menuItemClasses,
} from '@/components/ui/DropdownMenu'
import { InvitedTag } from '@/features/people/invited'
import type { InvitedPerson } from '@/features/people/invited'
import { useDatabaseContext } from '../context'
import { optionsOf } from '../model/types'
import type { Property, PropertyType } from '../model/types'

type Destination = { id: string; name: string; email?: string; invited?: InvitedPerson }

function MappingRow({
  source,
  destinations,
  selected,
  multiple,
  disabled,
  onChange,
}: {
  source: string
  destinations: Destination[]
  selected: string[] | undefined
  multiple: boolean
  disabled: boolean
  onChange: (values: string[] | undefined) => void
}) {
  const { t } = useTranslation('databases')
  const [open, setOpen] = useState(false)
  const selection = selected?.length
    ? selected
        .flatMap((id) => {
          const destination = destinations.find((item) => item.id === id)
          return destination ? [destination.name] : []
        })
        .join(', ') || t('property.choose')
    : t(selected ? 'convert.clearValue' : 'convert.automatic')

  return (
    <li className="grid grid-cols-2 items-center gap-3">
      <span className="min-w-0 wrap-anywhere text-sm text-fg">{source}</span>
      <DropdownMenu modal={false} open={open} onOpenChange={setOpen}>
        <DropdownMenuTrigger asChild>
          <Button
            size="sm"
            disabled={disabled}
            aria-label={t('convert.mapOption', { name: source, selection })}
            className="min-w-0 justify-between"
          >
            <span className="truncate">{selection}</span>
            <ChevronDown aria-hidden className="shrink-0" />
          </Button>
        </DropdownMenuTrigger>
        <DropdownMenuContent
          align="end"
          className="max-h-(--radix-dropdown-menu-content-available-height) max-w-(--radix-dropdown-menu-content-available-width) overflow-y-auto"
        >
          <DropdownMenuItem onSelect={() => onChange(undefined)}>
            {t('convert.automatic')}
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => onChange([])}>
            {t('convert.clearValue')}
          </DropdownMenuItem>
          {open && destinations.length > 0 ? (
            <>
              <DropdownMenuSeparator />
              {destinations.map(({ id, name, email, invited }) => (
                <MenuPrimitive.CheckboxItem
                  key={id}
                  className={menuItemClasses}
                  textValue={name}
                  checked={selected?.includes(id) ?? false}
                  onSelect={(event) => {
                    if (multiple) event.preventDefault()
                  }}
                  onCheckedChange={(checked) =>
                    onChange(
                      checked
                        ? [...(multiple ? (selected ?? []) : []), id]
                        : selected?.filter((value) => value !== id),
                    )
                  }
                >
                  <span className="min-w-0 flex-1 truncate">
                    {invited ? <InvitedTag person={invited} name={name} /> : name}
                    {email ? <span className="block text-xs text-fg-subtle">{email}</span> : null}
                  </span>
                  <MenuPrimitive.ItemIndicator>
                    <Check aria-hidden className="size-4" />
                  </MenuPrimitive.ItemIndicator>
                </MenuPrimitive.CheckboxItem>
              ))}
            </>
          ) : null}
        </DropdownMenuContent>
      </DropdownMenu>
    </li>
  )
}

export function ConversionMapping({
  prop,
  type,
  mapping,
  disabled,
  onChange,
}: {
  prop: Property
  type: PropertyType
  mapping: Record<string, string[]>
  disabled: boolean
  onChange: (mapping: Record<string, string[]>) => void
}) {
  const { t } = useTranslation('databases')
  const { workspace, members, me, invitedPeople = [] } = useDatabaseContext()
  const sources = optionsOf(prop)
  const people: Destination[] = members
    .filter(
      (member) => member.status === 'active' && member.account_active && member.role !== 'guest',
    )
    .map((member) => ({ id: member.user_id, name: member.name, email: member.email }))
  for (const person of invitedPeople) {
    people.push({ id: person.id, name: person.email ?? '', invited: person })
  }
  const destinations = type !== 'person' ? sources : workspace.kind === 'personal' ? [me] : people

  if (sources.length === 0) return null

  return (
    <fieldset className="min-w-0 space-y-2">
      <legend className="text-sm font-semibold text-fg">{t('convert.mapping')}</legend>
      <ul className="grid gap-1.5">
        {sources.map(({ id, name }) => (
          <MappingRow
            key={id}
            source={name}
            destinations={destinations}
            selected={mapping[id]}
            multiple={type === 'person' || type === 'multi_select'}
            disabled={disabled}
            onChange={(values) => {
              const next = { ...mapping }
              if (values === undefined) delete next[id]
              else next[id] = values
              onChange(next)
            }}
          />
        ))}
      </ul>
    </fieldset>
  )
}
