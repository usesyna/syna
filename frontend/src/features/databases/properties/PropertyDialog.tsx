import { ArrowDown, ArrowUp, ChevronDown, GripVertical, Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, IconButton } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@/components/ui/DropdownMenu'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { cn } from '@/lib/cn'
import { useDatabase, useWorkspaceDatabases } from '../api'
import { OPTION_SWATCH, OptionPill } from '../components/look'
import { DatabaseContext, useDatabaseContext } from '../context'
import { groupChildren, isGroup, needsValue } from '../model/filters'
import {
  NUMBER_FORMATS,
  OPTION_COLORS,
  rollupFunctionsFor,
  STATUS_GROUPS,
  optionsOf,
} from '../model/types'
import type {
  FilterNode,
  OptionColor,
  Property,
  PropertyType,
  SelectOption,
  StatusGroup,
} from '../model/types'
import { NO_STATUS, rulesOf, withoutRules } from '../model/statusRules'
import { formatNumber } from '../model/values'
import { FilterBuilder } from '../view/FilterBuilder'
import { FormulaEditor } from './FormulaEditor'
import { uniquePropertyName } from './names'

/** Types with settings beyond their name. */
export const CONFIGURABLE: ReadonlySet<PropertyType> = new Set<PropertyType>([
  'number',
  'button',
  'select',
  'multi_select',
  'status',
  'date',
  'relation',
  'rollup',
  'formula',
  'unique_id',
  'pull_requests',
])

/** Types that cannot be created without settings. */
export const NEEDS_SETUP: ReadonlySet<PropertyType> = new Set<PropertyType>([
  'relation',
  'rollup',
  'formula',
  'pull_requests',
])

interface PropertyDialogProps {
  /** The property to edit, or the type and name of one to create. */
  target:
    Property | { type: PropertyType; name: string; beforeId?: string | null; relationId?: string }
  onClose: () => void
  onCreated?: (prop: Property) => void
}

function hasFilterValues(node: FilterNode | null): boolean {
  if (!node) return true
  if (isGroup(node)) return groupChildren(node).every(hasFilterValues)
  return !needsValue(node.operator) || node.value != null
}

/** The settings of a property: number format, options, date format, relation, rollup, formula. */
export function PropertyDialog({ target, onClose, onCreated }: PropertyDialogProps) {
  const { t } = useTranslation('databases')
  const { actions, database } = useDatabaseContext()
  const existing = 'id' in target ? target : null
  const type = target.type
  const [name, setName] = useState(target.name)
  const [draftConfig, setConfig] = useState<Record<string, unknown>>(() =>
    existing
      ? { ...existing.config }
      : defaultConfig(type, 'relationId' in target ? target.relationId : undefined),
  )
  const [relatedName, setRelatedName] = useState(database.title || t('untitled'))
  const identifier = database.properties.find((prop) => prop.type === 'unique_id')
  const needsPrefix =
    type === 'pull_requests' &&
    !database.properties.some((prop) => prop.type === 'unique_id' && prop.config.prefix)
  const [prefix, setPrefix] = useState('TASK')
  const [formulaValid, setFormulaValid] = useState(type !== 'formula')
  const [saving, setSaving] = useState(false)
  const set = (patch: Record<string, unknown>) => setConfig((current) => ({ ...current, ...patch }))

  const config = draftConfig
  const ready =
    name.trim().length > 0 &&
    (!needsPrefix || prefix.length > 0) &&
    (type !== 'formula' || formulaValid) &&
    (type !== 'relation' || Boolean(config.database_id)) &&
    (type !== 'rollup' ||
      (Boolean(config.relation_property_id) &&
        Boolean(config.target_property_id) &&
        hasFilterValues((config.filter ?? null) as FilterNode | null)))

  async function save() {
    if (!ready) return
    setSaving(true)
    const config = Array.isArray(draftConfig.options)
      ? { ...draftConfig, options: cleanOptions(draftConfig.options as SelectOption[]) }
      : draftConfig
    if (existing) {
      const body: { name?: string; config?: Record<string, unknown> } = {}
      if (name.trim() !== existing.name) body.name = name.trim()
      if (JSON.stringify(config) !== JSON.stringify(existing.config))
        body.config = withoutRules(config)
      const saved = !(body.name || body.config) || (await actions.updateProperty(existing, body))
      setSaving(false)
      if (saved) onClose()
      return
    }
    if (needsPrefix) {
      // What a pull request names a row by comes first.
      const ready = identifier
        ? await actions.updateProperty(identifier, { config: { prefix } })
        : await actions.addProperty({
            name: uniquePropertyName(t('types.unique_id'), database.properties),
            type: 'unique_id',
            config: { prefix },
          })
      if (!ready) {
        setSaving(false)
        return
      }
    }
    const created = await actions.addProperty({
      name: name.trim(),
      type,
      config:
        type === 'relation' && config.two_way
          ? { ...config, related_property_name: relatedName.trim() || database.title }
          : config,
      before_id: 'beforeId' in target ? (target.beforeId ?? null) : null,
    })
    setSaving(false)
    if (created) {
      onCreated?.(created)
      onClose()
    }
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent
        className={cn(
          'flex max-h-[calc(var(--screen)-2rem)] w-130 flex-col',
          type === 'rollup' && 'w-200',
        )}
      >
        <DialogHeader title={existing ? t('property.editTitle') : t('property.newTitle')} />
        <form
          className="contents"
          onSubmit={(event) => {
            event.preventDefault()
            void save()
          }}
        >
          <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
            <FormField label={t('property.name')}>
              <Input
                autoFocus
                value={name}
                maxLength={100}
                onChange={(event) => setName(event.target.value)}
              />
            </FormField>
            {type === 'number' ? <NumberSettings config={config} set={set} /> : null}
            {type === 'select' || type === 'multi_select' || type === 'status' ? (
              <OptionsSettings
                status={type === 'status'}
                options={optionsOf({ config } as Property)}
                onChange={(options) => set({ options })}
              />
            ) : null}
            {existing && type === 'status' ? (
              <MovesNote prop={existing} options={optionsOf({ config } as Property)} />
            ) : null}
            {type === 'date' ? <DateSettings config={config} set={set} /> : null}
            {type === 'relation' ? (
              <RelationSettings
                config={config}
                set={set}
                locked={Boolean(existing)}
                relatedName={relatedName}
                onRelatedName={setRelatedName}
              />
            ) : null}
            {type === 'rollup' ? <RollupSettings config={config} set={set} /> : null}
            {type === 'formula' ? (
              <FormField label={t('formula.label')}>
                <FormulaEditor
                  databaseId={database.id}
                  properties={database.properties}
                  propertyName={existing?.name}
                  value={String(config.expression ?? '')}
                  onChange={(expression) => set({ expression })}
                  onValidity={setFormulaValid}
                />
              </FormField>
            ) : null}
            {type === 'rollup' || type === 'formula' ? (
              <div className="grid gap-4 sm:grid-cols-2">
                <LookSettings config={config} set={set} />
              </div>
            ) : null}
            {type === 'button' ? (
              <FormField label={t('automation.buttonLabel')} optional>
                <Input
                  value={String(config.label ?? '')}
                  maxLength={60}
                  placeholder={name}
                  onChange={(event) => set({ label: event.target.value })}
                />
              </FormField>
            ) : null}
            {type === 'pull_requests' ? (
              <>
                {needsPrefix ? (
                  <FormField label={t('property.prefix')} help={t('pulls.prefixHelp')}>
                    <Input
                      value={prefix}
                      maxLength={10}
                      onChange={(event) =>
                        setPrefix(event.target.value.replace(/[^A-Za-z0-9]/g, '').toUpperCase())
                      }
                    />
                  </FormField>
                ) : null}
                <PullRequestSettings config={config} set={set} />
              </>
            ) : null}
            {type === 'unique_id' ? (
              <FormField label={t('property.prefix')} help={t('property.prefixHelp')} optional>
                <Input
                  value={String(config.prefix ?? '')}
                  maxLength={10}
                  onChange={(event) =>
                    set({
                      prefix: event.target.value.replace(/[^A-Za-z0-9]/g, '').toUpperCase() || null,
                    })
                  }
                />
              </FormField>
            ) : null}
          </DialogBody>
          <DialogFooter>
            <DialogClose asChild>
              <Button>{t('cancel')}</Button>
            </DialogClose>
            <Button type="submit" variant="primary" loading={saving} disabled={!ready}>
              {existing ? t('property.save') : t('property.create')}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** How many moves the status allows, and those that go with an option taken out. */
function MovesNote({ prop, options }: { prop: Property; options: SelectOption[] }) {
  const { t } = useTranslation('databases')
  const rules = rulesOf(prop)
  if (!rules.length) return null
  const here = new Set([NO_STATUS, ...options.map((option) => option.id)])
  const gone = rules.filter(
    (rule) => !here.has(rule.to) || (rule.from && !rule.from.some((id) => here.has(id))),
  ).length
  return (
    <div className="grid gap-1 text-sm">
      <p>{t('moves.settings', { count: rules.length })}</p>
      {gone ? (
        <p role="status" className="text-warning-text">
          {t('moves.goneWith', { count: gone })}
        </p>
      ) : null}
    </div>
  )
}

function defaultConfig(type: PropertyType, relationId?: string): Record<string, unknown> {
  switch (type) {
    case 'number':
      return { format: 'number', precision: null }
    case 'select':
    case 'multi_select':
      return { options: [] }
    case 'date':
      return { date_format: 'full', time_format: '24h' }
    case 'relation':
      return { database_id: null, two_way: false }
    case 'rollup':
      return {
        relation_property_id: relationId ?? null,
        target_property_id: null,
        function: 'count',
        filter: null,
      }
    case 'formula':
      return { expression: '' }
    default:
      return {}
  }
}

type SettingsProps = {
  config: Record<string, unknown>
  set: (patch: Record<string, unknown>) => void
}

function NumberSettings({ config, set }: SettingsProps) {
  const { t, i18n } = useTranslation('databases')
  const precision =
    config.precision === null || config.precision === undefined ? '' : String(config.precision)
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <FormField label={t('property.numberFormat')}>
        <Select
          value={String(config.format ?? 'number')}
          onChange={(event) => set({ format: event.target.value })}
        >
          {NUMBER_FORMATS.map((format) => (
            <option key={format} value={format}>
              {t(`numberFormat.${format}`)} ·{' '}
              {formatNumber(
                1234.5,
                { format, precision: config.precision as number | null },
                i18n.language,
              )}
            </option>
          ))}
        </Select>
      </FormField>
      <FormField label={t('property.decimals')}>
        <Select
          value={precision}
          onChange={(event) =>
            set({ precision: event.target.value === '' ? null : Number(event.target.value) })
          }
        >
          <option value="">{t('property.decimalsAuto')}</option>
          {[0, 1, 2, 3, 4].map((digits) => (
            <option key={digits} value={digits}>
              {digits}
            </option>
          ))}
        </Select>
      </FormField>
      <LookSettings config={config} set={set} />
    </div>
  )
}

/** The status a pull request moves when it opens or merges, if any. */
function PullRequestSettings({ config, set }: SettingsProps) {
  const { t } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const targets = database.properties.filter(
    (prop) => (prop.type === 'status' || prop.type === 'select') && !prop.synced,
  )
  const target = targets.find((prop) => prop.id === config.status_property_id)
  if (!targets.length) return null
  return (
    <div className="grid gap-4">
      <FormField label={t('pulls.moves')} help={t('pulls.movesHelp')}>
        <Select
          value={target?.id ?? ''}
          onChange={(event) =>
            set({
              status_property_id: event.target.value || null,
              opened_option_id: null,
              merged_option_id: null,
            })
          }
        >
          <option value="">{t('pulls.movesNothing')}</option>
          {targets.map((prop) => (
            <option key={prop.id} value={prop.id}>
              {prop.name}
            </option>
          ))}
        </Select>
      </FormField>
      {target ? (
        <div className="grid gap-4 sm:grid-cols-2">
          {(['opened', 'merged'] as const).map((moment) => (
            <FormField key={moment} label={t(`pulls.when.${moment}`)}>
              <Select
                value={String(config[`${moment}_option_id`] ?? '')}
                onChange={(event) => set({ [`${moment}_option_id`]: event.target.value || null })}
              >
                <option value="">{t('pulls.keep')}</option>
                {optionsOf(target).map((option) => (
                  <option key={option.id} value={option.id}>
                    {option.name}
                  </option>
                ))}
              </Select>
            </FormField>
          ))}
        </div>
      ) : null}
    </div>
  )
}

/** Whether a number, typed or calculated, is drawn as text, a bar or a ring. */
function LookSettings({ config, set }: SettingsProps) {
  const { t } = useTranslation('databases')
  return (
    <>
      <FormField label={t('property.showAs')}>
        <Select
          value={String(config.show_as ?? 'number')}
          onChange={(event) => set({ show_as: event.target.value })}
        >
          {(['number', 'bar', 'ring'] as const).map((look) => (
            <option key={look} value={look}>
              {t(`numberLook.${look}`)}
            </option>
          ))}
        </Select>
      </FormField>
      {config.show_as === 'bar' || config.show_as === 'ring' ? (
        <FormField label={t('property.target')}>
          <Input
            type="number"
            min={0}
            step="any"
            defaultValue={String(config.target ?? 100)}
            onChange={(event) => {
              const target = Number(event.target.value)
              if (target > 0) set({ target })
            }}
          />
        </FormField>
      ) : null}
    </>
  )
}

function DateSettings({ config, set }: SettingsProps) {
  const { t } = useTranslation('databases')
  return (
    <div className="grid gap-4 sm:grid-cols-2">
      <FormField label={t('property.dateFormat')}>
        <Select
          value={String(config.date_format ?? 'full')}
          onChange={(event) => set({ date_format: event.target.value })}
        >
          {(['full', 'short', 'iso', 'relative'] as const).map((format) => (
            <option key={format} value={format}>
              {t(`dateFormat.${format}`)}
            </option>
          ))}
        </Select>
      </FormField>
      <FormField label={t('property.timeFormat')}>
        <Select
          value={String(config.time_format ?? '24h')}
          onChange={(event) => set({ time_format: event.target.value })}
        >
          <option value="24h">{t('timeFormat.24h')}</option>
          <option value="12h">{t('timeFormat.12h')}</option>
        </Select>
      </FormField>
    </div>
  )
}

/** The options of a select or status: names, colours, order and, for statuses, their group. */
export function OptionsSettings({
  options,
  onChange,
  status,
}: {
  options: SelectOption[]
  onChange: (options: SelectOption[]) => void
  status: boolean
}) {
  const { t } = useTranslation('databases')
  const [dragging, setDragging] = useState<number | null>(null)
  const update = (index: number, patch: Partial<SelectOption>) =>
    onChange(options.map((option, i) => (i === index ? { ...option, ...patch } : option)))
  const move = (from: number, to: number) => {
    if (to < 0 || to >= options.length) return
    const next = [...options]
    const [item] = next.splice(from, 1)
    next.splice(to, 0, item!)
    onChange(next)
  }
  const add = () =>
    onChange([
      ...options,
      {
        id: '',
        name: '',
        color: OPTION_COLORS[(options.length % (OPTION_COLORS.length - 1)) + 1]!,
        ...(status ? { group: 'to_do' as StatusGroup } : {}),
      },
    ])

  return (
    <fieldset className="grid gap-1.5">
      <legend className="mb-1.5 text-sm font-semibold text-fg">{t('property.options')}</legend>
      {options.length === 0 ? (
        <p className="text-sm text-fg-subtle">{t('property.noOptions')}</p>
      ) : null}
      <ul className="grid gap-1">
        {options.map((option, index) => (
          <li
            key={option.id || `new-${index}`}
            draggable
            onDragStart={() => setDragging(index)}
            onDragOver={(event) => {
              if (dragging === null) return
              event.preventDefault()
            }}
            onDrop={() => {
              if (dragging !== null) move(dragging, index)
              setDragging(null)
            }}
            onDragEnd={() => setDragging(null)}
            className={cn('flex items-center gap-1.5', dragging === index && 'opacity-50')}
          >
            <GripVertical aria-hidden className="size-3.5 cursor-grab text-fg-disabled" />
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <button
                  type="button"
                  aria-label={t('property.optionColor', {
                    name: option.name || t('property.optionName'),
                  })}
                  className={cn(
                    'size-5 shrink-0 cursor-pointer rounded-xs border',
                    OPTION_SWATCH[option.color],
                  )}
                />
              </DropdownMenuTrigger>
              <DropdownMenuContent align="start" className="min-w-44">
                <DropdownMenuLabel>{t('property.color')}</DropdownMenuLabel>
                {OPTION_COLORS.map((color) => (
                  <DropdownMenuItem
                    key={color}
                    icon={
                      <span
                        aria-hidden
                        className={cn('size-3.5 rounded-xs border', OPTION_SWATCH[color])}
                      />
                    }
                    end={option.color === color ? '✓' : undefined}
                    onSelect={() => update(index, { color: color as OptionColor })}
                  >
                    {t(`colors.${color}`)}
                  </DropdownMenuItem>
                ))}
                <DropdownMenuSeparator />
                <DropdownMenuItem
                  icon={<ArrowUp aria-hidden />}
                  disabled={index === 0}
                  onSelect={() => move(index, index - 1)}
                >
                  {t('property.moveUp')}
                </DropdownMenuItem>
                <DropdownMenuItem
                  icon={<ArrowDown aria-hidden />}
                  disabled={index === options.length - 1}
                  onSelect={() => move(index, index + 1)}
                >
                  {t('property.moveDown')}
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
            <Input
              aria-label={t('property.optionName')}
              value={option.name}
              maxLength={100}
              placeholder={t('property.optionName')}
              onChange={(event) => update(index, { name: event.target.value.replace(/,/g, '') })}
              className="h-(--control-sm) text-sm"
            />
            {status ? (
              <Select
                aria-label={t('property.statusGroup')}
                value={option.group ?? 'to_do'}
                onChange={(event) => update(index, { group: event.target.value as StatusGroup })}
                className="w-36 shrink-0 [&_select]:h-(--control-sm) [&_select]:text-sm"
              >
                {STATUS_GROUPS.map((group) => (
                  <option key={group} value={group}>
                    {t(`status.${group}`)}
                  </option>
                ))}
              </Select>
            ) : null}
            <IconButton
              size="sm"
              label={t('property.removeOption', { name: option.name || t('property.optionName') })}
              icon={<Trash2 aria-hidden className="size-3.5" />}
              onClick={() => onChange(options.filter((_, i) => i !== index))}
            />
          </li>
        ))}
      </ul>
      <Button size="sm" variant="ghost" className="justify-self-start" onClick={add}>
        <Plus aria-hidden className="size-3.5" />
        {t('property.addOption')}
      </Button>
      {options.some((option) => option.name) ? (
        <div className="mt-1 flex flex-wrap gap-1" aria-hidden>
          {options
            .filter((option) => option.name)
            .map((option, index) => (
              <OptionPill key={option.id || index} option={option} status={status} />
            ))}
        </div>
      ) : null}
    </fieldset>
  )
}

/** The options as the API takes them: new ones without an id, empty ones left out. */
export function cleanOptions(options: SelectOption[]): Record<string, unknown>[] {
  return options
    .filter((option) => option.name.trim())
    .map(({ id, ...rest }) => (id ? { id, ...rest } : rest))
}

function RelationSettings({
  config,
  set,
  locked,
  relatedName,
  onRelatedName,
}: SettingsProps & {
  locked: boolean
  relatedName: string
  onRelatedName: (name: string) => void
}) {
  const { t } = useTranslation('databases')
  const { workspace, database } = useDatabaseContext()
  const databases = useWorkspaceDatabases(workspace.id)
  return (
    <>
      <FormField
        label={t('property.relatedDatabase')}
        help={locked ? t('property.relationLocked') : undefined}
      >
        <Select
          disabled={locked}
          value={String(config.database_id ?? '')}
          onChange={(event) => set({ database_id: event.target.value || null })}
        >
          <option value="">{t('property.chooseDatabase')}</option>
          {(databases.data ?? []).map((item) => (
            <option key={item.id} value={item.id}>
              {[item.icon, item.title || t('untitled')].filter(Boolean).join(' ')}
            </option>
          ))}
        </Select>
      </FormField>
      <div className="grid justify-items-start gap-2.5">
        <Switch
          disabled={locked}
          checked={Boolean(config.two_way)}
          onCheckedChange={(two_way) => set({ two_way })}
          label={t('property.twoWay')}
          className="text-sm"
        />
        <Switch
          checked={Boolean(config.single)}
          onCheckedChange={(single) => set({ single })}
          label={t('property.single')}
          className="text-sm"
        />
      </div>
      {config.database_id === database.id ? <DependencySettings config={config} set={set} /> : null}
      {config.two_way && !locked ? (
        <FormField label={t('property.relatedName')} help={t('property.relatedNameHelp')}>
          <Input
            value={relatedName}
            maxLength={100}
            onChange={(event) => onRelatedName(event.target.value)}
          />
        </FormField>
      ) : null}
    </>
  )
}

/** Rows that wait for other rows: arrows on the timeline, and dates that move together. */
function DependencySettings({ config, set }: SettingsProps) {
  const { t } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const dates = database.properties.filter((prop) => prop.type === 'date')
  const on = Boolean(config.dependency) && config.dependency !== 'none'
  return (
    <>
      <Switch
        checked={on}
        disabled={!on && dates.length === 0}
        onCheckedChange={(checked) =>
          set(
            checked
              ? {
                  dependency: 'overlap',
                  dependency_date: config.dependency_date ?? dates[0]?.id ?? null,
                }
              : { dependency: 'none' },
          )
        }
        label={t('property.dependency')}
        className="text-sm"
      />
      {on ? (
        <>
          <FormField label={t('property.dependencyMoves')}>
            <Select
              value={String(config.dependency)}
              onChange={(event) => set({ dependency: event.target.value })}
            >
              {(['overlap', 'gap', 'arrows'] as const).map((mode) => (
                <option key={mode} value={mode}>
                  {t(`property.dependencyMode.${mode}`)}
                </option>
              ))}
            </Select>
          </FormField>
          <FormField label={t('property.dependencyDate')}>
            <Select
              value={String(config.dependency_date ?? '')}
              onChange={(event) => set({ dependency_date: event.target.value })}
            >
              {dates.map((prop) => (
                <option key={prop.id} value={prop.id}>
                  {prop.name}
                </option>
              ))}
            </Select>
          </FormField>
        </>
      ) : null}
    </>
  )
}

function RollupSettings({ config, set }: SettingsProps) {
  const { t } = useTranslation('databases')
  const context = useDatabaseContext()
  const { database } = context
  const relations = database.properties.filter((prop) => prop.type === 'relation')
  const relation = relations.find((prop) => prop.id === config.relation_property_id)
  const targetId = (relation?.config as { database_id?: string } | undefined)?.database_id
  const target = useDatabase(targetId).data
  const filter = (config.filter ?? null) as FilterNode | null
  const functionsFor = (id: unknown) =>
    rollupFunctionsFor(target?.properties.find((prop) => prop.id === id)?.type)
  const functions = functionsFor(config.target_property_id)
  const selectedFunction = functions.find((fn) => fn === config.function)
  return (
    <>
      {relations.length === 0 ? (
        <p className="text-sm text-fg-subtle">{t('property.rollupNeedsRelation')}</p>
      ) : null}
      <FormField label={t('property.rollupRelation')}>
        <Select
          value={String(config.relation_property_id ?? '')}
          onChange={(event) =>
            set({
              relation_property_id: event.target.value || null,
              target_property_id: null,
              filter: null,
              function: 'count',
            })
          }
        >
          <option value="">{t('property.choose')}</option>
          {relations.map((prop) => (
            <option key={prop.id} value={prop.id}>
              {prop.name}
            </option>
          ))}
        </Select>
      </FormField>
      <div className="grid gap-4 sm:grid-cols-2">
        <FormField label={t('property.rollupTarget')}>
          <Select
            disabled={!target}
            value={String(config.target_property_id ?? '')}
            onChange={(event) => {
              const id = event.target.value || null
              set({
                target_property_id: id,
                function: functionsFor(id).find((fn) => fn === config.function) ?? 'count',
              })
            }}
          >
            <option value="">{t('property.choose')}</option>
            {(target?.properties ?? []).map((prop) => (
              <option key={prop.id} value={prop.id}>
                {prop.name}
              </option>
            ))}
          </Select>
        </FormField>
        <FormField label={t('property.rollupFunction')}>
          <Select
            disabled={!functions.length}
            required
            value={selectedFunction ?? ''}
            onChange={(event) => set({ function: event.target.value })}
          >
            {!selectedFunction ? <option value="">{t('property.choose')}</option> : null}
            {functions.map((fn) => (
              <option key={fn} value={fn}>
                {t(`rollup.${fn}`)}
              </option>
            ))}
          </Select>
        </FormField>
      </div>
      {target && config.target_property_id ? (
        <details open={filter ? true : undefined} className="group space-y-2">
          <summary className="flex cursor-pointer list-none items-center gap-2 rounded-xs text-sm font-medium focus-visible:shadow-focus focus-visible:outline-none [&::-webkit-details-marker]:hidden">
            <ChevronDown
              aria-hidden
              className="size-4 shrink-0 -rotate-90 text-fg-subtle group-open:rotate-0"
            />
            {t('property.rollupFilter')}
          </summary>
          <DatabaseContext.Provider value={{ ...context, database: target }}>
            <FilterBuilder filter={filter} onChange={(next) => set({ filter: next })} />
          </DatabaseContext.Provider>
          {/* The property is saved once every condition has its value: say why it waits. */}
          {hasFilterValues(filter) ? null : (
            <p className="text-xs text-warning-text">{t('property.rollupFilterIncomplete')}</p>
          )}
        </details>
      ) : null}
    </>
  )
}
