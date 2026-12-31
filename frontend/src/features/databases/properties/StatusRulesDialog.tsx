import { ArrowRight, ChevronRight, ListOrdered, Plus, Trash2 } from 'lucide-react'
import { useId, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { isAdminRole } from '@/api/hooks'
import { Button, IconButton } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { SearchField } from '@/components/ui/Input'
import { cn } from '@/lib/cn'
import { OptionPill } from '../components/look'
import { useDatabaseContext } from '../context'
import { MAX_RULES, NO_STATUS, rulesOf, whoText } from '../model/statusRules'
import type { RuleNames, StatusRule } from '../model/statusRules'
import { optionsOf } from '../model/types'
import type { Property } from '../model/types'
import { useRuleNames } from '../moves'
import { StatusRuleForm } from './StatusRuleForm'

/** Past this many the list gets a field to search it. */
const SEARCHED = 12

/** A rule of the list, with a key of its own: a new one has no id yet. */
type Draft = StatusRule & { key: string }

const complete = (rule: StatusRule) =>
  Boolean(rule.name.trim() && rule.to && (!rule.when || rule.when.option_ids.length))

/** The moves a status allows: for the admins of the project to change, for others to read. */
export function StatusRulesDialog({ prop, onClose }: { prop: Property; onClose: () => void }) {
  const { t } = useTranslation('databases')
  const { project, actions, propertyById } = useDatabaseContext()
  const live = propertyById(prop.id) ?? prop
  const canChange = isAdminRole(project.role)
  const [rules, setRules] = useState<Draft[]>(() =>
    rulesOf(live).map((rule) => ({ ...rule, key: rule.id! })),
  )
  const [first] = useState(() => JSON.stringify(rules))
  const [open, setOpen] = useState<string | null>(null)
  const [query, setQuery] = useState('')
  const [saving, setSaving] = useState(false)
  const [next, setNext] = useState(1)
  const names = useRuleNames(live, canChange)
  const options = optionsOf(live)
  const changed = JSON.stringify(rules) !== first
  const words = query.trim().toLocaleLowerCase()
  const nameOf = (id: string) =>
    id === NO_STATUS
      ? t('moves.newRow')
      : (options.find((option) => option.id === id)?.name ?? t('moves.anyStatus'))
  const shown = rules.filter(
    (rule) =>
      !words ||
      // The one being written stays in sight whatever it is called.
      rule.key === open ||
      [rule.name, nameOf(rule.to), ...(rule.from ?? []).map(nameOf)].some((text) =>
        text.toLocaleLowerCase().includes(words),
      ),
  )

  function add() {
    const key = `new-${next}`
    setNext(next + 1)
    setRules([
      ...rules,
      { key, name: '', from: null, to: '', when: null, who: [], required: [], set: [] },
    ])
    setOpen(key)
  }

  /** Each option leads to the next one: a start to change from. */
  function chain() {
    setRules(
      options.map((option, index) => ({
        key: `chain-${option.id}`,
        name: index ? t('moves.chainTo', { name: option.name }) : t('moves.chainStart'),
        from: [index ? options[index - 1]!.id : NO_STATUS],
        to: option.id,
        when: null,
        who: [],
        required: [],
        set: [],
      })),
    )
  }

  async function save() {
    setSaving(true)
    const saved = await actions.updateProperty(live, {
      config: {
        ...live.config,
        rules: rules.map((rule) => ({ ...rule, key: undefined, name: rule.name.trim() })),
      },
    })
    setSaving(false)
    if (saved) onClose()
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent
        className="flex max-h-[calc(var(--screen)-2rem)] w-170 flex-col"
        // A click beside it would throw away what was written.
        onInteractOutside={(event) => {
          if (changed) event.preventDefault()
        }}
      >
        <DialogHeader title={t('moves.title', { name: live.name })} />
        <DialogBody className="min-h-0 overflow-y-auto">
          <DialogDescription>{t('moves.help')}</DialogDescription>
          {canChange ? null : <p>{t('moves.readOnly')}</p>}
          {rules.length > SEARCHED ? (
            <SearchField
              label={t('moves.find')}
              placeholder={t('moves.find')}
              value={query}
              onValueChange={setQuery}
              className="max-w-80"
            />
          ) : null}
          {rules.length ? (
            <ul className="divide-y divide-border border-y border-border">
              {shown.map((rule) => (
                <RuleRow
                  key={rule.key}
                  prop={live}
                  rule={rule}
                  names={names}
                  open={open === rule.key}
                  onToggle={
                    canChange ? () => setOpen(open === rule.key ? null : rule.key) : undefined
                  }
                  onChange={(patch) =>
                    setRules(
                      rules.map((item) => (item.key === rule.key ? { ...item, ...patch } : item)),
                    )
                  }
                  onRemove={() => setRules(rules.filter((item) => item.key !== rule.key))}
                />
              ))}
            </ul>
          ) : (
            <p className="text-sm">{t('moves.none')}</p>
          )}
          {rules.length && !shown.length ? <p className="text-sm">{t('picker.noMatch')}</p> : null}
          {canChange ? (
            <div className="flex flex-wrap gap-2">
              <Button size="sm" disabled={rules.length >= MAX_RULES} onClick={add}>
                <Plus aria-hidden className="size-3.5" />
                {t('moves.add')}
              </Button>
              {!rules.length && options.length > 1 ? (
                <Button size="sm" variant="ghost" onClick={chain}>
                  <ListOrdered aria-hidden className="size-3.5" />
                  {t('moves.chain')}
                </Button>
              ) : null}
            </div>
          ) : null}
        </DialogBody>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            {canChange ? t('cancel') : t('moves.close')}
          </Button>
          {canChange ? (
            <Button
              variant="primary"
              loading={saving}
              disabled={!changed || !rules.every(complete)}
              onClick={() => void save()}
            >
              {t('moves.save')}
            </Button>
          ) : null}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}

/** One move in a line: what it is called, where it leads, and what it asks for. */
function RuleRow({
  prop,
  rule,
  names,
  open,
  onToggle,
  onChange,
  onRemove,
}: {
  prop: Property
  rule: StatusRule
  names: RuleNames
  open: boolean
  /** Without it the rule is only read. */
  onToggle?: () => void
  onChange: (patch: Partial<StatusRule>) => void
  onRemove: () => void
}) {
  const { t } = useTranslation('databases')
  const { propertyById } = useDatabaseContext()
  const id = useId()
  const options = optionsOf(prop)
  const pill = (option: string) => {
    const found = options.find((item) => item.id === option)
    return found ? (
      <OptionPill key={option} option={found} status />
    ) : (
      <span key={option} className="text-xs text-fg-muted">
        {option === NO_STATUS ? t('moves.newRow') : null}
      </span>
    )
  }
  const about = rule.when ? propertyById(rule.when.property_id) : undefined
  const notes = [
    rule.who.length ? t('moves.onlyFor', { who: whoText(rule.who, names, t) }) : null,
    rule.required.length
      ? t('moves.asks', {
          names: names.list(rule.required.map((item) => names.property(item) ?? '')),
        })
      : null,
    rule.set.length
      ? t('moves.writes', {
          names: names.list(rule.set.map((item) => names.property(item.property_id) ?? '')),
        })
      : null,
    about && rule.when?.option_ids.length
      ? t('moves.about', {
          name: about.name,
          options: names.either(
            optionsOf(about)
              .filter((option) => rule.when!.option_ids.includes(option.id))
              .map((option) => option.name),
          ),
        })
      : null,
  ].filter(Boolean)
  const name = rule.name || t('moves.unnamed')
  const line = (
    <span className="grid min-w-0 flex-1 gap-1 text-left">
      <span className="font-medium wrap-anywhere text-fg">{name}</span>
      <span className="flex flex-wrap items-center gap-1.5">
        {rule.from ? (
          rule.from.map(pill)
        ) : (
          <span className="text-xs text-fg-muted">{t('moves.anyStatus')}</span>
        )}
        <ArrowRight aria-label={t('moves.to')} className="size-3.5 shrink-0 text-fg-subtle" />
        {rule.to ? pill(rule.to) : <span className="text-xs text-fg-subtle">…</span>}
      </span>
      {notes.length ? (
        <span className="text-xs wrap-anywhere text-fg-muted">{notes.join(' · ')}</span>
      ) : null}
    </span>
  )
  return (
    <li>
      <div className="flex items-start gap-1 py-1.5">
        {onToggle ? (
          <button
            type="button"
            aria-expanded={open}
            aria-controls={open ? id : undefined}
            onClick={onToggle}
            className="flex min-w-0 flex-1 cursor-pointer items-start gap-2 rounded-md px-1 py-1 hover:bg-subtle focus-visible:shadow-focus focus-visible:outline-none"
          >
            <ChevronRight
              aria-hidden
              className={cn(
                'mt-0.5 size-3.5 shrink-0 text-fg-subtle transition-transform duration-(--duration-fast) motion-reduce:transition-none',
                open && 'rotate-90',
              )}
            />
            {line}
          </button>
        ) : (
          <div className="min-w-0 flex-1 px-1 py-1">{line}</div>
        )}
        {onToggle ? (
          <IconButton
            size="sm"
            label={t('moves.remove', { name })}
            icon={<Trash2 aria-hidden className="size-3.5" />}
            onClick={onRemove}
          />
        ) : null}
      </div>
      {open && onToggle ? (
        <div id={id} className="pl-6.5">
          <StatusRuleForm prop={prop} rule={rule} names={names} onChange={onChange} />
          {complete(rule) ? null : (
            <p className="pb-4 text-xs text-warning-text">{t('moves.incomplete')}</p>
          )}
        </div>
      ) : null}
    </li>
  )
}
