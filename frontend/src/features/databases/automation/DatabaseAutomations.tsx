import { useMutation } from '@tanstack/react-query'
import {
  ArrowLeft,
  ArrowRight,
  CalendarSync,
  Expand,
  FlaskConical,
  Pause,
  Plus,
  ShieldCheck,
  Trash2,
  X,
  Zap,
} from 'lucide-react'
import { useId, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import type { Workspace } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { LoadError } from '@/components/LoadError'
import { Avatar } from '@/components/ui/Avatar'
import { Button, IconButton } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import { FormAlert } from '@/components/FormAlert'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Skeleton } from '@/components/ui/Skeleton'
import {
  dryRun,
  dryRunUnsaved,
  useCreateRule,
  useDeleteRule,
  useRuleCommand,
  useRuns,
  useUpdateRule,
} from '@/features/automations/api'
import type { DryRun, Rule } from '@/features/automations/api'
import { FrequencyPreview } from '@/features/automations/FrequencyPreview'
import { automationPaths } from '@/features/automations/paths'
import { RunHistory } from '@/features/automations/RulePage'
import { useSentenceContext } from '@/features/automations/useSentence'
import { describeRule } from '@/features/automations/sentence'
import { cn } from '@/lib/cn'
import { CellDisplay } from '../components/CellDisplay'
import { useDatabaseContext } from '../context'
import { countLeaves } from '../model/filters'
import type { Database, FilterNode } from '../model/types'
import { FilterBuilder } from '../view/FilterBuilder'
import { useDatabaseRules } from './api'
import { isRecurringRow, RecurringRowEditor } from './RecurringRowEditor'
import { adaptRule, newStep, presets, stepText, triggerText, writableProperties } from './rules'
import type { PreviewRow, RowActionDraft, RowStep, Trigger } from './rules'
import { StepFields, TriggerFields } from './RuleFields'

type Mode = 'panel' | 'rules' | 'history'
type Selection = { type: 'new' | 'recurring' } | { type: 'edit' | 'history'; id: string } | null
type RuleQuery = ReturnType<typeof useDatabaseRules>

export function DatabaseAutomations({
  workspace,
  database,
  rules,
  mode,
  initialRuleId,
  onMode,
  onPreview,
}: {
  workspace: Workspace
  database: Database
  rules: RuleQuery
  mode: Mode
  initialRuleId?: string | null
  onMode: (mode: Mode | null, ruleId?: string) => void
  onPreview: (rows: PreviewRow[]) => void
}) {
  const { t } = useTranslation('databases')
  const { canEdit } = useDatabaseContext()
  const [selection, setSelection] = useState<Selection>(() =>
    initialRuleId ? { type: mode === 'history' ? 'history' : 'edit', id: initialRuleId } : null,
  )
  const [problem, setProblem] = useState<unknown>(null)
  const [toDelete, setToDelete] = useState<Rule | null>(null)
  const update = useUpdateRule()
  const resume = useRuleCommand('resume')
  const remove = useDeleteRule()
  const full = mode !== 'panel'
  const listed = rules.data ?? []
  const active = listed.filter((rule) => rule.state === 'active').length
  const selectedRule =
    selection && 'id' in selection ? listed.find((rule) => rule.id === selection.id) : undefined
  const historyRule = selectedRule ?? listed[0]
  function choose(next: Selection) {
    setSelection(next)
    setProblem(null)
    onPreview([])
  }
  async function modify(work: () => Promise<unknown>) {
    setProblem(null)
    try {
      await work()
    } catch (error) {
      setProblem(error)
    }
  }
  return (
    <section
      aria-label={t('automation.title')}
      className={cn(
        'min-w-0 bg-surface',
        full
          ? 'mx-auto w-full max-w-4xl px-4 py-8 sm:px-10'
          : 'mb-3 rounded-lg border border-border',
      )}
    >
      <header
        className={cn(
          'flex min-w-0 flex-wrap items-center gap-2',
          full ? 'pb-4' : 'border-b border-border px-3 py-2 sm:px-4',
        )}
      >
        {full || selection ? (
          <IconButton
            label={t('automation.back')}
            icon={<ArrowLeft aria-hidden />}
            onClick={() => {
              if (selection && !full) choose(null)
              else {
                choose(null)
                onMode('panel')
              }
            }}
          />
        ) : (
          <Zap aria-hidden className="size-4 text-fg-muted" />
        )}
        <h2
          className={cn(
            'font-semibold',
            full ? 'font-display text-2xl tracking-heading' : 'text-sm',
          )}
        >
          {selection?.type === 'new'
            ? t('automation.newRule')
            : selection?.type === 'recurring'
              ? t('recurring.action')
              : t('automation.title')}
        </h2>
        {!selection && !full && rules.data && (
          <span className="text-xs text-fg-subtle">
            {t('automation.active', { count: active })}
          </span>
        )}
        <div className="ms-auto flex items-center gap-1">
          {canEdit && !selection && mode !== 'history' && (
            <>
              <Button size="sm" variant="ghost" onClick={() => choose({ type: 'recurring' })}>
                <CalendarSync aria-hidden className="size-4" />
                {t('recurring.action')}
              </Button>
              <Button size="sm" onClick={() => choose({ type: 'new' })}>
                <Plus aria-hidden className="size-4" />
                {t('automation.new')}
              </Button>
            </>
          )}
          {!full && (
            <IconButton
              label={t('automation.expand')}
              icon={<Expand aria-hidden />}
              onClick={() => {
                onPreview([])
                onMode(selection?.type === 'history' ? 'history' : 'rules', selectedRule?.id)
              }}
            />
          )}
          <IconButton
            label={t('automation.close')}
            icon={<X aria-hidden />}
            onClick={() => {
              choose(null)
              onMode(null)
            }}
          />
        </div>
      </header>
      {full && (
        <div className="mb-4 border-b border-border pb-3">
          <p className="mb-3 text-sm text-fg-muted">{database.title || t('untitled')}</p>
          <SegmentedControl
            label={t('automation.title')}
            value={mode}
            onValueChange={(value) => {
              choose(null)
              onMode(value)
            }}
            options={[
              { value: 'rules', label: t('automation.rules') },
              { value: 'history', label: t('automation.history') },
            ]}
          />
        </div>
      )}
      <div className={cn(!full && 'px-3 py-3 sm:px-4')}>
        {problem != null && <FormAlert className="mb-3">{errorMessage(problem)}</FormAlert>}
        {rules.isPending ? (
          <div className="grid gap-2 py-2" aria-busy>
            <Skeleton className="w-1/2" />
            <Skeleton className="w-3/4" />
          </div>
        ) : rules.isError ? (
          <LoadError error={rules.error} onRetry={rules.refetch} />
        ) : mode === 'history' || selection?.type === 'history' ? (
          <div className="grid gap-4">
            {full && listed.length > 0 && (
              <FormField label={t('automation.rules')}>
                <Select
                  value={historyRule?.id ?? ''}
                  onChange={(event) => choose({ type: 'history', id: event.target.value })}
                >
                  {listed.map((rule) => (
                    <option value={rule.id} key={rule.id}>
                      {rule.name}
                    </option>
                  ))}
                </Select>
              </FormField>
            )}
            {historyRule ? (
              <RunHistory key={historyRule.id} rule={historyRule} />
            ) : (
              <p className="text-sm text-fg-subtle">{t('automation.noRules')}</p>
            )}
          </div>
        ) : selection?.type === 'recurring' ||
          (selection?.type === 'edit' && selectedRule && isRecurringRow(selectedRule)) ? (
          <RecurringRowEditor
            key={selectedRule?.id ?? 'recurring'}
            workspace={workspace}
            database={database}
            rule={selectedRule}
            onClose={() => choose(null)}
          />
        ) : selection?.type === 'new' || (selection?.type === 'edit' && selectedRule) ? (
          <RuleEditor
            key={selectedRule?.id ?? 'new'}
            workspace={workspace}
            database={database}
            rule={selectedRule}
            onClose={() => choose(null)}
            onPreview={onPreview}
          />
        ) : listed.length === 0 ? (
          <div className="flex flex-wrap items-center justify-between gap-3 py-2">
            <p className="text-sm text-fg-subtle">{t('automation.noRules')}</p>
            {canEdit && (
              <Button size="sm" variant="ghost" onClick={() => choose({ type: 'new' })}>
                {t('automation.newRule')}
                <ArrowRight aria-hidden className="size-4" />
              </Button>
            )}
          </div>
        ) : (
          <ul className="divide-y divide-border">
            {listed.map((rule) => (
              <RuleListItem
                key={rule.id}
                rule={rule}
                workspace={workspace}
                database={database}
                busy={update.isPending || resume.isPending || remove.isPending}
                onEdit={() => choose({ type: 'edit', id: rule.id })}
                onHistory={() => choose({ type: 'history', id: rule.id })}
                onSwitch={(enabled) =>
                  void modify(async () => {
                    if (enabled && rule.paused_at) await resume.mutateAsync(rule.id)
                    if (rule.enabled !== enabled)
                      await update.mutateAsync({ ruleId: rule.id, enabled })
                  })
                }
                onRemove={() => {
                  remove.reset()
                  setToDelete(rule)
                }}
              />
            ))}
          </ul>
        )}
      </div>
      {toDelete && (
        <ConfirmDialog
          open
          onOpenChange={(open) => {
            if (!open) setToDelete(null)
          }}
          title={t('automation.deleteConfirm', { name: toDelete.name })}
          confirmLabel={t('automation.delete')}
          destructive
          pending={remove.isPending}
          error={remove.error}
          onConfirm={() => remove.mutate(toDelete.id, { onSuccess: () => setToDelete(null) })}
        >
          <p>{t('automation.deleteHelp')}</p>
        </ConfirmDialog>
      )}
      {!selection && mode !== 'history' && (
        <footer
          className={cn(
            'flex items-start gap-2 border-t border-border text-xs text-fg-subtle',
            full ? 'py-3' : 'px-4 py-2.5',
          )}
        >
          <ShieldCheck aria-hidden className="mt-px size-3.5 shrink-0" />
          {t('automation.chainPolicy')}
        </footer>
      )}
    </section>
  )
}

function RuleListItem({
  rule,
  workspace,
  database,
  busy,
  onEdit,
  onHistory,
  onSwitch,
  onRemove,
}: {
  rule: Rule
  workspace: Workspace
  database: Database
  busy: boolean
  onEdit: () => void
  onHistory: () => void
  onSwitch: (enabled: boolean) => void
  onRemove: () => void
}) {
  const { t, i18n } = useTranslation('databases')
  const { cells } = useDatabaseContext()
  const recent = useRuns(rule.id, 1, rule.can_edit).data?.pages[0]?.items[0]
  const adapted = adaptRule(rule)
  const sentence = describeRule(rule, useSentenceContext(workspace, [rule]))
  const owner = rule.owner_id ? cells.userName(rule.owner_id) : undefined
  return (
    <li className="grid gap-1 py-3 first:pt-0 last:pb-0 sm:grid-cols-[auto_minmax(0,1fr)_auto] sm:items-start sm:gap-x-3">
      <Switch
        className="mt-1"
        checked={rule.enabled && !rule.paused_at}
        onCheckedChange={onSwitch}
        disabled={!rule.can_edit || busy}
        aria-label={t('automation.toggleRule', { name: rule.name })}
      />
      <div className="min-w-0">
        <div className="font-semibold text-fg">{rule.name}</div>
        <p className="mt-0.5 text-sm leading-relaxed text-fg-muted">
          {adapted ? (
            <>
              {t('automation.when')}{' '}
              <span className="font-medium text-fg">
                {triggerText(adapted.trigger, database.properties, t)}
              </span>
              {adapted.filter && (
                <>, {t('automation.conditionsSentence', { count: countLeaves(adapted.filter) })}</>
              )}
              {', '}
              {adapted.steps.map((step) => stepText(step, database.properties, t)).join(', ')}.
            </>
          ) : (
            sentence.map((part) => part.text).join('')
          )}
        </p>
        <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-fg-subtle">
          {owner && (
            <>
              <Avatar name={owner} size="xs" />
              {owner}
            </>
          )}
          {recent && (
            <time dateTime={recent.created_at}>
              {t('automation.lastRun', {
                when: new Intl.DateTimeFormat(i18n.language, {
                  dateStyle: 'short',
                  timeStyle: 'short',
                }).format(new Date(recent.created_at)),
              })}
            </time>
          )}
          {rule.state === 'waiting_for_model' && <span>{t('automation.modelUnavailable')}</span>}
        </div>
        {rule.pause_reason && (
          <p className="mt-2 flex items-start gap-2 rounded-sm bg-muted px-2 py-1.5 text-sm text-fg-muted">
            <Pause aria-hidden className="mt-0.5 size-4 shrink-0" />
            {rule.pause_code === 'repeated_failures'
              ? t('automation.repeatedFailures')
              : rule.pause_code === 'invite_withdrawn'
                ? t('automation.inviteWithdrawn')
                : rule.pause_reason}
          </p>
        )}
      </div>
      <div className="flex flex-wrap items-center gap-1">
        {rule.can_edit &&
          (adapted || isRecurringRow(rule) ? (
            <Button size="xs" variant="ghost" onClick={onEdit}>
              {t('automation.edit')}
            </Button>
          ) : (
            <Button asChild size="xs" variant="ghost">
              <Link to={automationPaths.edit(workspace.slug, rule.id)}>{t('automation.edit')}</Link>
            </Button>
          ))}
        {rule.can_edit && (
          <Button size="xs" variant="ghost" onClick={onHistory}>
            {t('automation.history')}
          </Button>
        )}
        {rule.can_edit && !rule.is_default && (
          <IconButton
            size="xs"
            label={t('automation.delete')}
            icon={<Trash2 aria-hidden />}
            disabled={busy}
            onClick={onRemove}
          />
        )}
      </div>
    </li>
  )
}

function RuleEditor({
  workspace,
  database,
  rule,
  onClose,
  onPreview,
}: {
  workspace: Workspace
  database: Database
  rule?: Rule
  onClose: () => void
  onPreview: (rows: PreviewRow[]) => void
}) {
  const { t } = useTranslation('databases')
  const initial = rule ? adaptRule(rule) : null
  const [name, setName] = useState(rule?.name ?? '')
  const [trigger, setTrigger] = useState<Trigger>(initial?.trigger ?? { type: 'row_created' })
  const [filter, setFilter] = useState<FilterNode | null>(initial?.filter ?? null)
  const [steps, setSteps] = useState<RowStep[]>(
    initial?.steps ?? [newStep('set_properties', database.properties)],
  )
  const [mode, setMode] = useState<'sentence' | 'steps' | null>(null)
  const [part, setPart] = useState<string | null>(null)
  const [result, setResult] = useState<DryRun | null>(null)
  const frequencyId = useId()
  const create = useCreateRule(workspace.id)
  const update = useUpdateRule()
  const test = useMutation({
    mutationFn: (body: Schemas['AutomationRuleDraft']) => {
      if (
        rule &&
        initial &&
        JSON.stringify(initial) === JSON.stringify({ trigger, filter, steps })
      ) {
        return dryRun(rule.id, null)
      }
      return dryRunUnsaved(workspace.id, body, null)
    },
    onSuccess: (result) => {
      setResult(result)
      onPreview(result.rows ?? [])
    },
  })
  const busy = test.isPending || update.isPending || create.isPending
  const display = mode ?? (1 + countLeaves(filter) + steps.length > 3 ? 'steps' : 'sentence')
  const action: RowActionDraft = {
    type: 'database_action',
    operation: 'steps',
    database_id: database.id,
    filter: filter as Record<string, unknown> | null,
    steps,
  }
  const definition: Schemas['AutomationRuleDraft'] = {
    project_id: database.project_id,
    trigger,
    action,
    ...(rule ? { conditions: rule.conditions } : {}),
  }
  const ctx = useSentenceContext(workspace, [definition], { frequency: true })
  const clear = () => {
    onPreview([])
    setResult(null)
    test.reset()
  }
  const ready =
    steps.length > 0 &&
    (!('property' in trigger) || Boolean(trigger.property)) &&
    steps.every((step) => {
      switch (step.type) {
        case 'set_properties':
          return step.values.every(
            (value) =>
              value.property &&
              (!['property', 'formula'].includes(value.source ?? '') || !!value.value),
          )
        case 'create_row':
          return Boolean(step.target_database_id && step.relation_property)
        case 'notify':
          return Boolean(step.recipient_property || step.user_ids?.length || step.conversation_id)
        case 'fill_property':
          return Boolean(step.property && step.instruction.trim())
        case 'connection_action':
          return Boolean(step.connection_id && step.action)
        case 'webhook':
          return Boolean(step.webhook_id)
        default:
          return true
      }
    })
  const save = () => {
    if (!ready || !name.trim()) return
    const options = { name: name.trim(), trigger: definition.trigger, action: definition.action }
    if (rule)
      update.mutate(
        { ...options, ruleId: rule.id },
        {
          onSuccess: onClose,
        },
      )
    else
      create.mutate(
        { ...options, project_id: database.project_id, enabled: true },
        {
          onSuccess: onClose,
        },
      )
  }
  const token = (id: string, contents: ReactNode) => (
    <button
      type="button"
      aria-expanded={part === id}
      onClick={() => setPart(part === id ? null : id)}
      className="cursor-pointer rounded-xs px-1 font-semibold text-secondary-text underline decoration-secondary/50 underline-offset-4 hover:bg-secondary-soft focus-visible:shadow-focus focus-visible:outline-none"
    >
      {contents}
    </button>
  )
  const selectedStep = part === null ? undefined : steps[Number(part)]
  const triggerEditor = (
    <TriggerFields
      trigger={trigger}
      database={database}
      onChange={(next) => {
        clear()
        setTrigger(next)
      }}
    />
  )
  const filterEditor = (
    <FilterBuilder
      filter={filter}
      allowedProperties={database.properties.filter(
        (prop) =>
          writableProperties([prop]).length ||
          [
            'created_time',
            'created_by',
            'last_edited_time',
            'last_edited_by',
            'unique_id',
          ].includes(prop.type),
      )}
      onChange={(next) => {
        clear()
        setFilter(next)
      }}
    />
  )
  const actionEditor = (step: RowStep, index: number) => (
    <div className="grid gap-2">
      <StepFields
        workspace={workspace}
        database={database}
        step={step}
        onChange={(next) => {
          clear()
          setSteps(steps.map((value, i) => (i === index ? next : value)))
        }}
      />
      {steps.length > 1 && (
        <Button
          size="xs"
          variant="ghost"
          className="justify-self-start"
          onClick={() => {
            clear()
            setSteps(steps.filter((_, i) => i !== index))
            setPart(null)
          }}
        >
          <Trash2 aria-hidden className="size-3" />
          {t('automation.removeAction')}
        </Button>
      )}
    </div>
  )
  const quick = presets(database.properties)
  const issue = create.error ?? update.error ?? test.error
  return (
    <div className="grid gap-4">
      {!rule && quick.length > 0 && (
        <div className="flex flex-wrap items-center gap-1.5">
          {quick.map((preset) => (
            <Button
              key={preset.key}
              size="xs"
              onClick={() => {
                clear()
                setName(t(`automation.${preset.key}`))
                setTrigger(preset.trigger)
                setFilter(null)
                setSteps([preset.step])
                setPart(null)
              }}
            >
              {t(`automation.${preset.key}`)}
            </Button>
          ))}
        </div>
      )}
      <div className="flex flex-wrap items-end gap-3">
        <FormField label={t('automation.name')} className="min-w-40 flex-1">
          <Input value={name} maxLength={120} onChange={(event) => setName(event.target.value)} />
        </FormField>
        <SegmentedControl
          label={t('automation.layout')}
          value={display}
          onValueChange={setMode}
          options={[
            { value: 'sentence', label: t('automation.sentence') },
            { value: 'steps', label: t('automation.steps') },
          ]}
        />
      </div>
      <fieldset disabled={busy} className="grid min-w-0 gap-2">
        {display === 'sentence' ? (
          <>
            <p className="rounded-md bg-subtle px-3 py-2.5 text-sm leading-loose">
              {t('automation.when')} {token('when', triggerText(trigger, database.properties, t))}
              {filter ? (
                <>
                  ,{' '}
                  {token('if', t('automation.conditionsSentence', { count: countLeaves(filter) }))}
                </>
              ) : null}
              {', '}
              {steps.map((step, index) => (
                <span key={index}>
                  {index ? ', ' : ''}
                  {token(String(index), stepText(step, database.properties, t))}
                </span>
              ))}
              .
            </p>
            {part !== null && (
              <div className="rounded-md border border-border p-3">
                {part === 'when'
                  ? triggerEditor
                  : part === 'if'
                    ? filterEditor
                    : selectedStep && actionEditor(selectedStep, Number(part))}
              </div>
            )}
            {!filter && (
              <Button
                size="xs"
                variant="ghost"
                className="justify-self-start"
                onClick={() => setPart('if')}
              >
                <Plus aria-hidden className="size-3" />
                {t('automation.addCondition')}
              </Button>
            )}
          </>
        ) : (
          <>
            <RuleBlock title={t('automation.when')}>{triggerEditor}</RuleBlock>
            <RuleBlock title={t('automation.onlyIf')}>{filterEditor}</RuleBlock>
            <RuleBlock title={t('automation.then')}>
              {steps.map((step, index) => (
                <div key={index}>{actionEditor(step, index)}</div>
              ))}
            </RuleBlock>
          </>
        )}
        <Button
          size="xs"
          variant="ghost"
          className="justify-self-start"
          disabled={steps.length >= 12}
          onClick={() => {
            clear()
            if (mode === null && 2 + countLeaves(filter) + steps.length > 3) setPart(null)
            else setPart(String(steps.length))
            setSteps([...steps, newStep('set_properties', database.properties)])
          }}
        >
          <Plus aria-hidden className="size-3" />
          {t('automation.addAction')}
        </Button>
      </fieldset>
      {issue && <FormAlert>{errorMessage(issue)}</FormAlert>}
      {result && <DryPreview result={result} database={database} />}
      <FrequencyPreview
        id={frequencyId}
        draft={definition}
        ctx={{ ...ctx, pageTitle: () => database.title || t('untitled') }}
      />
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-3">
        <Button
          size="sm"
          variant="secondary"
          disabled={!ready || busy}
          loading={test.isPending}
          onClick={() => test.mutate(definition)}
        >
          <FlaskConical aria-hidden className="size-4" />
          {t('automation.test')}
        </Button>
        <div className="flex gap-2">
          <Button size="sm" variant="ghost" onClick={onClose}>
            {t('cancel')}
          </Button>
          <Button
            size="sm"
            variant="primary"
            aria-describedby={frequencyId}
            disabled={!name.trim() || !ready || busy}
            loading={create.isPending || update.isPending}
            onClick={save}
          >
            {t('automation.save')}
          </Button>
        </div>
      </div>
    </div>
  )
}

function RuleBlock({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="grid gap-3 rounded-md border border-border px-3 py-3">
      <h3 className="text-sm font-semibold">{title}</h3>
      {children}
    </section>
  )
}

function DryPreview({ result, database }: { result: DryRun; database: Database }) {
  const { t } = useTranslation('databases')
  const { cells } = useDatabaseContext()
  const listed = result.rows ?? []
  return (
    <div aria-live="polite" className="overflow-hidden rounded-md border border-border">
      <h3 className="bg-subtle px-3 py-2 text-sm font-semibold">
        {t('automation.previewRows', { count: listed.length })}
      </h3>
      <ul className="divide-y divide-border">
        {listed.map((row) => (
          <li
            key={row.row_id}
            className="grid gap-1 px-3 py-2 text-sm sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)] sm:gap-3"
          >
            <span className="min-w-0 truncate font-medium">{row.title || t('untitled')}</span>
            <span className="flex min-w-0 flex-wrap items-center gap-2 text-fg-muted">
              {Object.entries(row.values).map(([id, value]) => {
                const prop = database.properties.find((property) => property.id === id)
                return (
                  prop && (
                    <span key={id} className="inline-flex min-w-0 items-center gap-1">
                      <span className="text-xs">{prop.name}</span>
                      <ArrowRight aria-hidden className="size-3 shrink-0" />
                      {value == null ? (
                        t('automation.emptyValue')
                      ) : (
                        <CellDisplay prop={prop} ctx={cells} value={value} />
                      )}
                    </span>
                  )
                )
              })}
              {row.actions
                .filter(
                  (type) =>
                    type !== 'set_properties' && type !== 'fill_property' && type !== 'webhook',
                )
                .map((type, i) => (
                  <span key={i}>{t(`automation.step.${type as RowStep['type']}`)}</span>
                ))}
            </span>
            {row.webhooks?.map((sent) => (
              <details key={sent.step} className="min-w-0 sm:col-span-2">
                <summary className="cursor-pointer text-xs text-fg-muted">
                  {t('automation.webhookPreview', { step: sent.step + 1 })}
                </summary>
                <pre className="mt-1 max-h-60 overflow-auto rounded-md bg-subtle p-2 font-mono text-xs leading-relaxed break-words whitespace-pre-wrap">
                  {JSON.stringify(sent.payload, null, 2)}
                </pre>
              </details>
            ))}
          </li>
        ))}
      </ul>
      <p className="border-t border-border px-3 py-2 text-xs text-fg-subtle">
        {result.skipped.confidentiality ? t('automation.copyRefused') : t('automation.previewHelp')}
        {result.model_calls ? ` ${t('automation.modelCalls', { count: result.model_calls })}` : ''}
      </p>
    </div>
  )
}
