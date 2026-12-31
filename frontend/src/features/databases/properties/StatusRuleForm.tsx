import { X } from 'lucide-react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { IconButton } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { useGroups } from '@/features/people/groups'
import { OptionPill } from '../components/look'
import { useDatabaseContext } from '../context'
import { holderText, namesHidden, NO_STATUS, whoText } from '../model/statusRules'
import type { RuleHolder, RuleNames, RuleWrite, StatusRule } from '../model/statusRules'
import { optionsOf } from '../model/types'
import type { Property, PropertyType } from '../model/types'

const TYPED = ['text', 'number', 'url', 'email', 'phone']
/** What a rule can ask to be filled in, and what it can write by itself. */
const REQUIRED: ReadonlySet<PropertyType> = new Set<PropertyType>([
  'title',
  'text',
  'number',
  'select',
  'multi_select',
  'status',
  'date',
  'checkbox',
  'url',
  'email',
  'phone',
  'place',
  'person',
  'files',
  'relation',
  'page',
  'mention',
])
const WRITTEN: ReadonlySet<PropertyType> = new Set<PropertyType>([
  'text',
  'number',
  'select',
  'multi_select',
  'date',
  'checkbox',
  'url',
  'email',
  'phone',
  'place',
  'person',
])

interface Choice {
  value: string
  label: string
  /** The heading it stands under in the list to add from. */
  group?: string
}

/** What was chosen, each with its own button to take it out, and a list to add from. */
function Chosen({
  label,
  empty,
  items,
  choices,
  add,
  onAdd,
  onRemove,
}: {
  label: string
  /** What it means when nothing is chosen. */
  empty: string
  items: { key: string; name: string; look?: ReactNode }[]
  choices: Choice[]
  add: string
  onAdd: (value: string) => void
  onRemove: (index: number) => void
}) {
  const { t } = useTranslation('databases')
  const groups = [...new Set(choices.map((choice) => choice.group))]
  const option = ({ value, label }: Choice) => (
    <option key={value} value={value}>
      {label}
    </option>
  )
  return (
    <fieldset className="grid min-w-0 gap-1.5">
      <legend className="mb-1.5 text-sm font-semibold text-fg">{label}</legend>
      {items.length ? (
        <ul className="flex flex-wrap gap-1.5">
          {items.map(({ key, name, look }, index) => (
            <li
              key={key}
              className="flex max-w-full min-w-0 items-center gap-1 rounded-sm border border-border bg-raised py-0.5 pr-0.5 pl-2 text-sm text-fg"
            >
              {look ?? <span className="min-w-0 wrap-anywhere">{name}</span>}
              <IconButton
                size="xs"
                label={t('moves.edit.takeOut', { name })}
                tooltip={false}
                icon={<X aria-hidden className="size-3" />}
                onClick={() => onRemove(index)}
              />
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-fg-muted">{empty}</p>
      )}
      {choices.length ? (
        <Select
          aria-label={`${label}: ${add}`}
          value=""
          onChange={(event) => {
            if (event.target.value) onAdd(event.target.value)
          }}
          className="max-w-72 [&_select]:h-(--control-sm) [&_select]:text-sm"
        >
          <option value="">{add}</option>
          {groups.map((group) => {
            const own = choices.filter((choice) => choice.group === group).map(option)
            return group ? (
              <optgroup key={group} label={group}>
                {own}
              </optgroup>
            ) : (
              own
            )
          })}
        </Select>
      ) : null}
    </fieldset>
  )
}

/** One move: its name, where it starts and leads, and what it asks for. */
export function StatusRuleForm({
  prop,
  rule,
  names,
  onChange,
}: {
  prop: Property
  rule: StatusRule
  names: RuleNames
  onChange: (patch: Partial<StatusRule>) => void
}) {
  const { t } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const options = optionsOf(prop)
  const properties = database.properties.filter((item) => item.id !== prop.id)
  const typed = properties.filter((item) =>
    ['select', 'multi_select', 'status'].includes(item.type),
  )
  const about = typed.find((item) => item.id === rule.when?.property_id)
  // Somebody the person does not know of: who and what the move writes stay as they are.
  const hidden = namesHidden(rule)
  const drop = <V,>(list: V[], index: number) => list.filter((_, i) => i !== index)
  const optionItem = (from: Property, id: string) => {
    const option = optionsOf(from).find((item) => item.id === id)
    return {
      key: id,
      name: id === NO_STATUS ? t('moves.newRow') : (option?.name ?? ''),
      look: option ? <OptionPill option={option} status={from.type === 'status'} /> : undefined,
    }
  }
  const pick = (from: Property, taken: string[]) =>
    optionsOf(from)
      .filter((option) => !taken.includes(option.id))
      .map((option) => ({ value: option.id, label: option.name }))

  return (
    <div className="grid gap-5 pt-2 pb-4">
      <FormField label={t('moves.edit.name')} help={t('moves.edit.nameHelp')}>
        <Input
          autoFocus={!rule.id && !rule.name}
          value={rule.name}
          maxLength={100}
          onChange={(event) => onChange({ name: event.target.value })}
        />
      </FormField>
      <div className="grid gap-5 sm:grid-cols-2">
        <Chosen
          label={t('moves.edit.from')}
          empty={t('moves.anyStatus')}
          items={(rule.from ?? []).map((id) => optionItem(prop, id))}
          choices={[
            ...pick(prop, rule.from ?? []),
            ...(rule.from?.includes(NO_STATUS)
              ? []
              : [{ value: NO_STATUS, label: t('moves.newRow') }]),
          ]}
          add={t('moves.edit.addStatus')}
          onAdd={(id) => onChange({ from: [...(rule.from ?? []), id] })}
          onRemove={(index) => {
            const from = drop(rule.from ?? [], index)
            onChange({ from: from.length ? from : null })
          }}
        />
        <FormField label={t('moves.edit.to')}>
          <Select value={rule.to} onChange={(event) => onChange({ to: event.target.value })}>
            {rule.to ? null : <option value="">{t('property.choose')}</option>}
            {options.map((option) => (
              <option key={option.id} value={option.id}>
                {option.name}
              </option>
            ))}
          </Select>
        </FormField>
      </div>
      {hidden ? (
        <p className="text-sm text-fg-muted">
          {t('moves.edit.hidden', { who: whoText(rule.who, names, t) })}
        </p>
      ) : (
        <Holders rule={rule} names={names} onChange={onChange} />
      )}
      <Chosen
        label={t('moves.edit.required')}
        empty={t('moves.edit.requiredNone')}
        items={rule.required.map((id) => ({ key: id, name: names.property(id) ?? '' }))}
        choices={properties
          .filter((item) => REQUIRED.has(item.type) && !rule.required.includes(item.id))
          .map((item) => ({ value: item.id, label: item.name }))}
        add={t('moves.edit.addProperty')}
        onAdd={(id) => onChange({ required: [...rule.required, id] })}
        onRemove={(index) => onChange({ required: drop(rule.required, index) })}
      />
      {hidden ? null : (
        <Writes rule={rule} properties={properties} names={names} onChange={onChange} />
      )}
      {typed.length ? (
        <div className="grid gap-3">
          <FormField label={t('moves.edit.when')}>
            <Select
              value={about?.id ?? ''}
              onChange={(event) =>
                onChange({
                  when: event.target.value
                    ? { property_id: event.target.value, option_ids: [] }
                    : null,
                })
              }
              className="max-w-72"
            >
              <option value="">{t('moves.edit.everyRow')}</option>
              {typed.map((item) => (
                <option key={item.id} value={item.id}>
                  {t('moves.edit.whenIs', { name: item.name })}
                </option>
              ))}
            </Select>
          </FormField>
          {about && rule.when ? (
            <Chosen
              label={t('moves.edit.whenIs', { name: about.name })}
              empty={t('moves.edit.whenNone')}
              items={rule.when.option_ids.map((id) => optionItem(about, id))}
              choices={pick(about, rule.when.option_ids)}
              add={t('moves.edit.addOption')}
              onAdd={(id) =>
                onChange({
                  when: { ...rule.when!, option_ids: [...rule.when!.option_ids, id] },
                })
              }
              onRemove={(index) =>
                onChange({
                  when: { ...rule.when!, option_ids: drop(rule.when!.option_ids, index) },
                })
              }
            />
          ) : null}
        </div>
      ) : null}
    </div>
  )
}

/** Who may make the move: any of them, or everyone who edits the row. */
function Holders({
  rule,
  names,
  onChange,
}: {
  rule: StatusRule
  names: RuleNames
  onChange: (patch: Partial<StatusRule>) => void
}) {
  const { t } = useTranslation('databases')
  const { workspace, members, database } = useDatabaseContext()
  const groups = useGroups(workspace.id).data ?? []
  const taken = new Set(rule.who.map((one) => JSON.stringify(one)))
  const choice = (one: RuleHolder, label: string, group: string) => ({
    value: JSON.stringify(one),
    label,
    group,
  })
  const roles = t('moves.edit.roles')
  const people = members.filter((member) => member.status === 'active')
  const choices = [
    choice({ kind: 'admins' }, holderText({ kind: 'admins' }, names, t), roles),
    choice({ kind: 'creator' }, holderText({ kind: 'creator' }, names, t), roles),
    ...database.properties
      .filter((item) => item.type === 'person')
      .map((item): Choice => {
        const one: RuleHolder = { kind: 'person', property_id: item.id }
        return choice(one, holderText(one, names, t), roles)
      }),
    ...groups.map((group) =>
      choice({ kind: 'group', id: group.id }, group.name, t('moves.edit.groups')),
    ),
    ...people.map((member) =>
      choice({ kind: 'user', id: member.user_id }, member.name, t('moves.edit.people')),
    ),
  ].filter(({ value }) => !taken.has(value))
  return (
    <Chosen
      label={t('moves.edit.who')}
      empty={t('moves.edit.everyone')}
      items={rule.who.map((one, index) => ({
        key: `${index}-${JSON.stringify(one)}`,
        name: holderText(one, names, t),
      }))}
      choices={choices}
      add={t('moves.edit.addWho')}
      onAdd={(value) => onChange({ who: [...rule.who, JSON.parse(value) as RuleHolder] })}
      onRemove={(index) => onChange({ who: rule.who.filter((_, i) => i !== index) })}
    />
  )
}

const writeKey = ({ source, value }: RuleWrite) =>
  source !== undefined ? `source:${source}` : `value:${JSON.stringify(value ?? null)}`

const writeOf = (property_id: string, key: string): RuleWrite => {
  const held = key.slice(key.indexOf(':') + 1)
  return key.startsWith('source:')
    ? { property_id, source: held }
    : { property_id, value: JSON.parse(held) }
}

/** What a rule can write in a property of a type, besides what it already does. */
function useWriteChoices(properties: Property[]) {
  const { t } = useTranslation('databases')
  return (prop: Property): Choice[] => {
    const source = (id: string, label: string) => ({ value: `source:${id}`, label })
    const value = (held: unknown, label: string) => ({
      value: `value:${JSON.stringify(held)}`,
      label,
    })
    const nothing = value(null, t('moves.write.nothing'))
    const same = properties
      .filter((item) => item.type === prop.type && item.id !== prop.id)
      .map((item) => source(item.id, t('moves.write.same', { name: item.name })))
    switch (prop.type) {
      case 'person':
        return [
          source('mover', t('moves.write.mover')),
          source('creator', t('moves.write.creator')),
          ...same,
          value([], t('moves.write.nobody')),
        ]
      case 'date':
        return [
          source('now', t('moves.write.now')),
          source('today', t('moves.write.today')),
          ...same,
          nothing,
        ]
      case 'checkbox':
        return [value(true, t('cell.checked')), value(false, t('cell.unchecked')), ...same]
      case 'select':
        return [...optionsOf(prop).map((option) => value(option.id, option.name)), nothing]
      case 'multi_select':
        return [
          ...optionsOf(prop).map((option) => value([option.id], option.name)),
          value([], t('moves.write.nothing')),
        ]
      default:
        return [...same, nothing]
    }
  }
}

function Writes({
  rule,
  properties,
  names,
  onChange,
}: {
  rule: StatusRule
  properties: Property[]
  names: RuleNames
  onChange: (patch: Partial<StatusRule>) => void
}) {
  const { t } = useTranslation('databases')
  const choicesOf = useWriteChoices(properties)
  const free = properties.filter(
    (item) =>
      WRITTEN.has(item.type) &&
      !item.synced &&
      !rule.set.some((entry) => entry.property_id === item.id),
  )
  const change = (index: number, entry: RuleWrite) =>
    onChange({ set: rule.set.map((item, i) => (i === index ? entry : item)) })
  return (
    <fieldset className="grid min-w-0 gap-1.5">
      <legend className="mb-1.5 text-sm font-semibold text-fg">{t('moves.edit.writes')}</legend>
      {rule.set.length ? (
        <ul className="grid gap-1.5">
          {rule.set.map((entry, index) => {
            const prop = properties.find((item) => item.id === entry.property_id)
            const name = names.property(entry.property_id) ?? t('moves.someProperty')
            const choices = prop ? choicesOf(prop) : []
            const now = writeKey(entry)
            const known = choices.some((choice) => choice.value === now)
            const writes = TYPED.includes(prop?.type ?? '')
            return (
              <li key={entry.property_id} className="flex min-w-0 flex-wrap items-center gap-1.5">
                <span className="min-w-0 flex-[1_1_8rem] text-sm wrap-anywhere text-fg">
                  {name}
                </span>
                <span className="flex flex-[2_1_12rem] items-center gap-1.5">
                  <Select
                    aria-label={t('moves.edit.writesTo', { name })}
                    value={known ? now : 'other'}
                    onChange={(event) => {
                      const key = event.target.value
                      change(index, writeOf(entry.property_id, key === 'other' ? 'value:""' : key))
                    }}
                    className="min-w-0 flex-1 [&_select]:h-(--control-sm) [&_select]:text-sm"
                  >
                    {choices.map((choice) => (
                      <option key={choice.value} value={choice.value}>
                        {choice.label}
                      </option>
                    ))}
                    {writes || !known ? (
                      <option value="other">
                        {t(writes ? 'moves.write.typed' : 'moves.write.kept')}
                      </option>
                    ) : null}
                  </Select>
                  {writes && !known ? (
                    <Input
                      aria-label={t('moves.edit.writesTo', { name })}
                      type={prop?.type === 'number' ? 'number' : 'text'}
                      step="any"
                      value={String(entry.value ?? '')}
                      onChange={(event) =>
                        change(index, {
                          property_id: entry.property_id,
                          value:
                            prop?.type === 'number' && event.target.value
                              ? Number(event.target.value)
                              : event.target.value,
                        })
                      }
                      className="h-(--control-sm) min-w-0 flex-1 text-sm"
                    />
                  ) : null}
                  <IconButton
                    size="sm"
                    label={t('moves.edit.takeOut', { name })}
                    icon={<X aria-hidden className="size-3.5" />}
                    onClick={() => onChange({ set: rule.set.filter((_, i) => i !== index) })}
                  />
                </span>
              </li>
            )
          })}
        </ul>
      ) : (
        <p className="text-sm text-fg-muted">{t('moves.edit.writesNone')}</p>
      )}
      {free.length ? (
        <Select
          aria-label={`${t('moves.edit.writes')}: ${t('moves.edit.addProperty')}`}
          value=""
          onChange={(event) => {
            const prop = free.find((item) => item.id === event.target.value)
            if (prop) onChange({ set: [...rule.set, writeOf(prop.id, choicesOf(prop)[0]!.value)] })
          }}
          className="max-w-72 [&_select]:h-(--control-sm) [&_select]:text-sm"
        >
          <option value="">{t('moves.edit.addProperty')}</option>
          {free.map((item) => (
            <option key={item.id} value={item.id}>
              {item.name}
            </option>
          ))}
        </Select>
      ) : null}
    </fieldset>
  )
}
