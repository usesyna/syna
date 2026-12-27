import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useLevels, useMe, useProjects } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { FormField } from '@/components/ui/FormField'
import { Input, Textarea } from '@/components/ui/Input'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useAgentActions } from '@/features/workspaceAgents/api'
import type {
  Ability,
  AgentDetail,
  AgentModel,
  AgentSave,
  AgentSetup,
} from '@/features/workspaceAgents/api'
import { priceHint, saveOf, toggleAbility } from '@/features/workspaceAgents/setup'
import { formatCost, formatList } from '@/lib/format'
import { useSaveLine } from '../../lines/context'
import { Choices, Help, SaveField } from '../../lines/controls'
import { OwnLine } from '../../lines/Line'
import { touch } from '../pieces'
import { ProjectChecks } from './ProjectChecks'
import { useAgentProjects } from './projects'

export interface SetupProps {
  agent: AgentDetail
  setup: AgentSetup
}

/** Saves one thing of an agent; "Undo" puts back all of it as it was. */
export function useSaveAgent(line: string, agent: AgentDetail) {
  const actions = useAgentActions(useCurrentWorkspace().id)
  const { save, saving } = useSaveLine(line)
  const send = (body: AgentSave) => actions.save(agent.id, body)
  return {
    saving,
    save: (change: Partial<AgentSave>, options?: { keepOpen?: boolean }) =>
      void save(() => send(saveOf(agent, change)), { undo: () => send(saveOf(agent)), ...options }),
  }
}

/** A choice of several things, kept until "Save". */
function Several<T>({
  start,
  saving,
  onSave,
  invalid,
  children,
}: {
  start: T
  saving: boolean
  onSave: (value: T) => void
  /** Why it cannot be saved so. */
  invalid?: (value: T) => string | null
  children: (value: T, change: (value: T) => void) => ReactNode
}) {
  const { t } = useTranslation('settings')
  const [value, setValue] = useState(start)
  const problem = invalid?.(value)
  return (
    <div className="grid justify-items-start gap-3">
      {children(value, setValue)}
      {problem ? <p className="text-sm text-danger-text">{problem}</p> : null}
      <Button
        variant="primary"
        className={touch}
        loading={saving}
        disabled={Boolean(problem)}
        onClick={() => onSave(value)}
      >
        {t('page.save')}
      </Button>
    </div>
  )
}

export function WhoLine({ agent }: SetupProps) {
  const { t } = useTranslation('workspaceAgents')
  const { save, saving } = useSaveAgent('agent.who', agent)
  return (
    <OwnLine id="agent.who" name={t('who.name')} value={agent.name}>
      <Several
        start={{ name: agent.name, avatar: agent.avatar, description: agent.description }}
        saving={saving}
        invalid={(who) => (who.name.trim() ? null : t('new.nameMissing'))}
        onSave={(who) =>
          save({
            name: who.name.trim(),
            avatar: who.avatar.trim(),
            description: who.description.trim(),
          })
        }
      >
        {(who, change) => (
          <div className="grid w-full max-w-110 gap-3">
            <div className="flex items-start gap-3">
              <FormField label={t('new.name')} className="min-w-0 flex-1">
                <Input
                  value={who.name}
                  maxLength={64}
                  autoComplete="off"
                  onChange={(event) => change({ ...who, name: event.target.value })}
                />
              </FormField>
              <FormField label={t('who.emoji')} className="w-20">
                <Input
                  value={who.avatar}
                  maxLength={64}
                  autoComplete="off"
                  className="text-center"
                  onChange={(event) =>
                    change({ ...who, avatar: event.target.value.replace(/\s/g, '') })
                  }
                />
              </FormField>
            </div>
            <FormField label={t('who.description')}>
              <Input
                value={who.description}
                maxLength={500}
                onChange={(event) => change({ ...who, description: event.target.value })}
              />
            </FormField>
          </div>
        )}
      </Several>
    </OwnLine>
  )
}

export function InstructionsLine({ agent, setup }: SetupProps) {
  const { t } = useTranslation('workspaceAgents')
  const { save, saving } = useSaveAgent('agent.instructions', agent)
  return (
    <OwnLine
      id="agent.instructions"
      name={t('new.instructions')}
      value={<span className="line-clamp-2 font-regular">{setup.instructions}</span>}
    >
      <Several
        start={setup.instructions}
        saving={saving}
        invalid={(text) => (text.trim() ? null : t('new.instructionsMissing'))}
        onSave={(text) => save({ instructions: text.trim() })}
      >
        {(text, change) => (
          <>
            <Textarea
              aria-label={t('new.instructions')}
              className="w-full"
              rows={12}
              maxLength={8000}
              value={text}
              onChange={(event) => change(event.target.value)}
            />
            <Help>{t('new.instructionsHelp')}</Help>
          </>
        )}
      </Several>
    </OwnLine>
  )
}

export function ReadsLine({ agent, setup }: SetupProps) {
  const { t, i18n } = useTranslation('workspaceAgents')
  const { save, saving } = useSaveAgent('agent.reads', agent)
  const projects = useAgentProjects()
  return (
    <OwnLine
      id="agent.reads"
      name={t('reads.name')}
      value={
        setup.read_projects.length
          ? formatList(
              setup.read_projects.map((project) => project.name),
              i18n.language,
            )
          : t('reads.nothing')
      }
      why={setup.hidden_projects ? t('reads.hidden', { count: setup.hidden_projects }) : undefined}
    >
      <Several
        start={setup.read_projects.map((project) => project.id)}
        saving={saving}
        invalid={(ids) => (ids.length ? null : t('new.projectsMissing'))}
        onSave={(read_project_ids) => save({ read_project_ids })}
      >
        {(ids, change) => (
          <ProjectChecks
            label={t('reads.name')}
            projects={projects}
            chosen={ids}
            onChange={change}
          />
        )}
      </Several>
    </OwnLine>
  )
}

export function WritesLine({ agent, setup }: SetupProps) {
  const { t, i18n } = useTranslation('workspaceAgents')
  const { save, saving } = useSaveAgent('agent.writes', agent)
  const roles = useProjects(useCurrentWorkspace().id).data
  const chosen = setup.read_projects.filter((project) =>
    setup.write_project_ids.includes(project.id),
  )
  const writable = setup.read_projects.filter((project) =>
    ['owner', 'admin', 'editor'].includes(
      roles?.find((item) => item.id === project.id)?.role ?? '',
    ),
  )
  return (
    <OwnLine
      id="agent.writes"
      name={t('writes.name')}
      value={
        chosen.length
          ? formatList(
              chosen.map((project) => project.name),
              i18n.language,
            )
          : t('writes.nowhere')
      }
      why={chosen.length < setup.read_projects.length ? t('writes.elsewhere') : undefined}
    >
      <Several
        start={setup.write_project_ids}
        saving={saving}
        onSave={(write_project_ids) => save({ write_project_ids })}
      >
        {(ids, change) => (
          <>
            <ProjectChecks
              label={t('writes.name')}
              projects={writable}
              chosen={ids}
              onChange={change}
            />
            <Help>{t('writes.help')}</Help>
          </>
        )}
      </Several>
    </OwnLine>
  )
}

export function LevelLine({ agent, setup }: SetupProps) {
  const { t, i18n } = useTranslation('workspaceAgents')
  const { t: tCommon } = useTranslation()
  const { save, saving } = useSaveAgent('agent.level', agent)
  const workspace = useCurrentWorkspace()
  const levels = useLevels(workspace.id).data
  const level = levels?.find((item) => item.rank === setup.max_level_rank)
  // Where a new page would start above what it may write.
  const above = (useProjects(workspace.id).data ?? []).filter(
    (project) =>
      setup.write_project_ids.includes(project.id) &&
      project.default_level_rank > setup.max_level_rank,
  )
  return (
    <OwnLine
      id="agent.level"
      name={t('level.name')}
      value={levels && (level ? levelName(level, tCommon) : t('level.unknown'))}
      why={
        above.length
          ? t('level.above', {
              projects: formatList(
                above.map((project) => project.name),
                i18n.language,
              ),
            })
          : undefined
      }
    >
      <Choices
        label={t('level.name')}
        value={String(setup.max_level_rank)}
        disabled={saving}
        onChoose={(rank) => save({ max_level_rank: Number(rank) })}
        options={(levels ?? [])
          .filter((item) => item.rank <= workspace.clearance_rank)
          .map((item) => ({ value: String(item.rank), label: levelName(item, tCommon) }))}
      />
      <Help className="mt-2">{t('level.help')}</Help>
    </OwnLine>
  )
}

const ABILITIES: Ability[] = [
  'pages',
  'databases',
  'whiteboards',
  'conversations',
  'write_pages',
  'write_rows',
  'post_messages',
]

export function AbilitiesLine({ agent, setup }: SetupProps) {
  const { t, i18n } = useTranslation('workspaceAgents')
  const { save, saving } = useSaveAgent('agent.abilities', agent)
  const said = ABILITIES.filter((ability) => setup.abilities.includes(ability)).map((ability) =>
    t(`abilities.${ability}`),
  )
  return (
    <OwnLine
      id="agent.abilities"
      name={t('abilities.name')}
      value={
        said.length ? (
          <span className="block first-letter:uppercase">{formatList(said, i18n.language)}</span>
        ) : (
          t('abilities.none')
        )
      }
    >
      <Several start={setup.abilities} saving={saving} onSave={(abilities) => save({ abilities })}>
        {(abilities, change) => (
          <>
            <div role="group" aria-label={t('abilities.name')} className="grid gap-1">
              {ABILITIES.map((ability) => (
                <Checkbox
                  key={ability}
                  className="min-h-8 max-[760px]:min-h-11"
                  label={
                    <span className="block first-letter:uppercase">
                      {t(`abilities.${ability}`)}
                    </span>
                  }
                  checked={abilities.includes(ability)}
                  onCheckedChange={(on) =>
                    change(toggleAbility(abilities, ability, on === true) as Ability[])
                  }
                />
              ))}
            </div>
            <Help>{t('abilities.help')}</Help>
          </>
        )}
      </Several>
    </OwnLine>
  )
}

export function SponsorLine({ setup }: SetupProps) {
  const { t } = useTranslation('workspaceAgents')
  const me = useMe().data!.user.id
  return (
    <OwnLine
      id="agent.sponsor"
      name={t('sponsor.name')}
      value={
        !setup.sponsor
          ? t('sponsor.nobody')
          : setup.sponsor.id === me
            ? t('sponsor.you')
            : setup.sponsor.name
      }
      why={t('sponsor.why')}
    />
  )
}

/** Which of the models of the workspace it works with, with what is known of their prices. */
export function ModelLine({ agent, setup }: SetupProps) {
  const { t } = useTranslation('workspaceAgents')
  const { save, saving } = useSaveAgent('agent.model', agent)
  const usual = setup.models.find((entry) => entry.model === 'chat')
  const fast = setup.models.find((entry) => entry.model === 'fast')
  const now = setup.model === 'fast' ? fast : usual
  const compared = usual && fast ? priceHint(usual, fast) : null
  const hintOf = (entry: AgentModel) => {
    if (entry.unavailable === 'no_model' || entry.unavailable === 'no_tools')
      return t(`model.${entry.unavailable}`)
    const unpriced = entry.input_usd === null ? t('model.unpriced') : null
    const price =
      entry.model === 'fast' && compared
        ? compared.is === 'lower'
          ? t('model.lower', { times: compared.times })
          : t(`model.${compared.is}`)
        : null
    return [t(`model.${entry.model}Why`), price, unpriced].filter(Boolean).join(' ')
  }
  return (
    <OwnLine
      id="agent.model"
      name={t('model.name')}
      value={
        <>
          {t(`model.${setup.model}`)}
          {now?.name ? (
            <span className="font-regular wrap-anywhere text-fg-muted">, {now.name}</span>
          ) : null}
        </>
      }
      why={
        now?.unavailable === 'no_model' || now?.unavailable === 'no_tools'
          ? t(`model.${now.unavailable}`)
          : undefined
      }
    >
      <Choices
        label={t('model.name')}
        value={setup.model}
        disabled={saving}
        onChoose={(model) => save({ model })}
        options={setup.models.map((entry) => ({
          value: entry.model,
          label: entry.name
            ? `${t(`model.${entry.model}`)}, ${entry.name}`
            : t(`model.${entry.model}`),
          hint: hintOf(entry),
          disabled:
            entry.model !== setup.model &&
            (entry.unavailable === 'no_model' || entry.unavailable === 'no_tools'),
        }))}
      />
      <Help className="mt-2">{t('model.help')}</Help>
    </OwnLine>
  )
}

export function BudgetLine({ agent, setup }: SetupProps) {
  const { save, saving } = useSaveAgent('agent.budget', agent)
  return (
    <Budget
      costs={setup}
      saving={saving}
      onSave={(monthly_budget_usd) => save({ monthly_budget_usd })}
    />
  )
}

/** The same line for who only looks after what the agents cost. */
export function CostsLine({ agent, costs }: { agent: AgentDetail; costs: Costs }) {
  const { limit } = useAgentActions(useCurrentWorkspace().id)
  const { save, saving } = useSaveLine('agent.budget')
  return (
    <Budget
      costs={costs}
      saving={saving}
      onSave={(amount) => void save(() => limit(agent.id, amount))}
    />
  )
}

type Costs = NonNullable<AgentDetail['costs']>

function Budget({
  costs,
  saving,
  onSave,
}: {
  costs: Costs
  saving: boolean
  onSave: (amount: string) => void
}) {
  const { t, i18n } = useTranslation('workspaceAgents')
  return (
    <OwnLine
      id="agent.budget"
      name={t('budget.name')}
      value={t('budget.value', {
        spent: formatCost(Number(costs.spent_this_month_usd), i18n.language),
        budget: formatCost(Number(costs.monthly_budget_usd), i18n.language),
      })}
    >
      <SaveField
        label={t('budget.name')}
        value={String(Number(costs.monthly_budget_usd))}
        inputMode="decimal"
        autoComplete="off"
        suffix={t('budget.unit')}
        help={t('budget.help')}
        validate={(text) => {
          const amount = Number(text.replace(',', '.'))
          return amount >= 0.01 && amount <= 10_000 ? null : t('budget.invalid')
        }}
        saving={saving}
        onSave={(text) => onSave(Number(text.replace(',', '.')).toFixed(2))}
      />
    </OwnLine>
  )
}

export function ActionsLine({ agent, setup }: SetupProps) {
  const { t } = useTranslation('workspaceAgents')
  const { save, saving } = useSaveAgent('agent.actions', agent)
  return (
    <OwnLine
      id="agent.actions"
      name={t('actions.name')}
      value={t('actions.value', { count: setup.max_actions })}
    >
      <SaveField
        label={t('actions.name')}
        value={String(setup.max_actions)}
        inputMode="numeric"
        autoComplete="off"
        help={t('actions.help')}
        validate={(text) =>
          /^\d+$/.test(text) && Number(text) <= 50 ? null : t('actions.invalid')
        }
        saving={saving}
        onSave={(text) => save({ max_actions: Number(text) })}
      />
    </OwnLine>
  )
}
