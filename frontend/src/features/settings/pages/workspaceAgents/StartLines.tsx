import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useProjects } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { PagePicker } from '@/features/automations/pickers'
import { browserZone } from '@/features/conversations/scheduled/time'
import { useDatabase, useWorkspaceDatabases } from '@/features/databases/api'
import { timeZones } from '@/features/notifications/preferences'
import { usePage } from '@/features/pages/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import type { AgentEvent, AgentSchedule } from '@/features/workspaceAgents/api'
import { eventTarget, toggleAbility } from '@/features/workspaceAgents/setup'
import { formatDateTime } from '@/lib/format'
import { Choices, Help } from '../../lines/controls'
import { OwnLine } from '../../lines/Line'
import { spoken } from '../general/zones'
import { touch } from '../pieces'
import { useSaveAgent } from './SetupLines'
import type { SetupProps } from './SetupLines'
import { scheduleText, WEEKDAYS, weekdayName } from './words'

export function ScheduleLine({ agent, setup }: SetupProps) {
  const { t, i18n } = useTranslation('workspaceAgents')
  const { save, saving } = useSaveAgent('agent.schedule', agent)
  return (
    <OwnLine
      id="agent.schedule"
      name={t('schedule.name')}
      value={setup.schedule ? scheduleText(setup.schedule, t, i18n.language) : t('schedule.never')}
      why={
        setup.next_run_at
          ? t('schedule.next', { when: formatDateTime(setup.next_run_at, i18n.language) })
          : undefined
      }
    >
      <ScheduleForm
        schedule={setup.schedule}
        saving={saving}
        onSave={(schedule) => save({ schedule })}
      />
    </OwnLine>
  )
}

function ScheduleForm({
  schedule,
  saving,
  onSave,
}: {
  schedule: AgentSchedule | null
  saving: boolean
  onSave: (schedule: AgentSchedule | null) => void
}) {
  const { t, i18n } = useTranslation('workspaceAgents')
  const { t: tSettings } = useTranslation('settings')
  const [every, setEvery] = useState<AgentSchedule['every'] | 'never'>(schedule?.every ?? 'never')
  const [time, setTime] = useState(schedule?.time ?? '09:00')
  const [weekday, setWeekday] = useState(schedule?.weekday ?? 'monday')
  const [day, setDay] = useState(schedule?.day ?? 1)
  const [zone, setZone] = useState(schedule?.time_zone ?? browserZone())
  return (
    <form
      className="grid max-w-110 gap-3"
      onSubmit={(event) => {
        event.preventDefault()
        onSave(
          every === 'never'
            ? null
            : {
                every,
                time,
                time_zone: zone,
                weekday: every === 'weekly' ? weekday : null,
                day: every === 'monthly' ? day : null,
              },
        )
      }}
    >
      <Choices
        inline
        label={t('schedule.name')}
        value={every}
        onChoose={setEvery}
        options={(['never', 'daily', 'weekly', 'monthly'] as const).map((value) => ({
          value,
          label: t(`schedule.${value}`),
        }))}
      />
      {every === 'never' ? null : (
        <>
          <div className="grid gap-3 min-[461px]:grid-cols-2">
            {every === 'weekly' ? (
              <FormField label={t('schedule.weekday')}>
                <Select
                  value={weekday}
                  onChange={(event) => setWeekday(event.target.value as typeof weekday)}
                >
                  {WEEKDAYS.map((item) => (
                    <option key={item} value={item}>
                      {weekdayName(item, i18n.language)}
                    </option>
                  ))}
                </Select>
              </FormField>
            ) : null}
            {every === 'monthly' ? (
              <FormField label={t('schedule.day')}>
                <Select value={day} onChange={(event) => setDay(Number(event.target.value))}>
                  {Array.from({ length: 31 }, (_, index) => (
                    <option key={index} value={index + 1}>
                      {index + 1}
                    </option>
                  ))}
                </Select>
              </FormField>
            ) : null}
            <FormField label={t('schedule.time')}>
              <Input
                type="time"
                required
                value={time}
                onChange={(event) => setTime(event.target.value)}
              />
            </FormField>
          </div>
          <FormField label={t('schedule.zone')}>
            <Select value={zone} onChange={(event) => setZone(event.target.value)}>
              {timeZones(zone).map((item) => (
                <option key={item} value={item}>
                  {spoken(item)}
                </option>
              ))}
            </Select>
          </FormField>
          {every === 'monthly' && day > 28 ? <Help>{t('schedule.short')}</Help> : null}
        </>
      )}
      <Button
        type="submit"
        variant="primary"
        className={`justify-self-start ${touch}`}
        loading={saving}
      >
        {tSettings('page.save')}
      </Button>
    </form>
  )
}

const EVENTS = ['page_changed', 'row_created', 'row_changed', 'item_added'] as const
type EventType = (typeof EVENTS)[number]

/** "When a row is added to Orders". */
function EventText({ event }: { event: AgentEvent }) {
  const { t } = useTranslation('workspaceAgents')
  const target = eventTarget(event)
  const page = usePage(event.type === 'page_changed' ? target : undefined).data
  const onRows = event.type === 'row_created' || event.type === 'row_changed'
  const database = useDatabase(onRows ? target : undefined).data
  const project = useProjects(useCurrentWorkspace().id).data?.find((item) => item.id === target)
  const name = page?.title ?? database?.title ?? project?.name
  return <>{t(`event.said.${event.type}`, { name: name || t('event.unnamed') })}</>
}

export function EventLine({ agent, setup }: SetupProps) {
  const { t } = useTranslation('workspaceAgents')
  const { save, saving } = useSaveAgent('agent.event', agent)
  return (
    <OwnLine
      id="agent.event"
      name={t('event.name')}
      value={setup.event ? <EventText event={setup.event} /> : t('event.none')}
    >
      <EventForm event={setup.event} saving={saving} onSave={(event) => save({ event })} />
    </OwnLine>
  )
}

function EventForm({
  event: now,
  saving,
  onSave,
}: {
  event: AgentEvent | null
  saving: boolean
  onSave: (event: AgentEvent | null) => void
}) {
  const { t } = useTranslation('workspaceAgents')
  const { t: tSettings } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const [type, setType] = useState<EventType | 'none'>(now?.type ?? 'none')
  const [target, setTarget] = useState<string | null>(now ? eventTarget(now) : null)
  const onRows = type === 'row_created' || type === 'row_changed'
  const databases = useWorkspaceDatabases(workspace.id, onRows).data ?? []
  const projects = useProjects(workspace.id).data ?? []
  const event: AgentEvent | null =
    type === 'none' || !target
      ? null
      : type === 'page_changed'
        ? { type, page_id: target }
        : type === 'item_added'
          ? { type, project_id: target }
          : type === 'row_created'
            ? { type, database_id: target }
            : {
                type,
                database_id: target,
                // Narrowed to one property by the API: kept while the database is the same.
                property:
                  now?.type === 'row_changed' && now.database_id === target ? now.property : null,
              }
  const choose = (next: EventType | 'none') => {
    const rows = (value: string) => value.startsWith('row_')
    if (!(rows(next) && rows(type))) setTarget(null)
    setType(next)
  }
  return (
    <div className="grid max-w-110 gap-3">
      <Choices
        label={t('event.name')}
        value={type}
        onChoose={choose}
        options={(['none', ...EVENTS] as const).map((value) => ({
          value,
          label: t(`event.${value}`),
        }))}
      />
      {type === 'page_changed' ? (
        <PagePicker workspace={workspace} projectId={null} value={target} onChange={setTarget} />
      ) : onRows ? (
        <FormField label={t('event.database')}>
          <Select value={target ?? ''} onChange={(change) => setTarget(change.target.value)}>
            <option value="" disabled>
              {t('event.choose')}
            </option>
            {databases.map((database) => (
              <option key={database.id} value={database.id}>
                {database.title || t('event.unnamed')}
              </option>
            ))}
          </Select>
        </FormField>
      ) : type === 'item_added' ? (
        <FormField label={t('event.project')}>
          <Select value={target ?? ''} onChange={(change) => setTarget(change.target.value)}>
            <option value="" disabled>
              {t('event.choose')}
            </option>
            {projects.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </Select>
        </FormField>
      ) : null}
      <Help>{t('event.help')}</Help>
      <Button
        variant="primary"
        className={`justify-self-start ${touch}`}
        loading={saving}
        disabled={type !== 'none' && !target}
        onClick={() => onSave(event)}
      >
        {tSettings('page.save')}
      </Button>
    </div>
  )
}

export function MentionLine({ agent, setup }: SetupProps) {
  const { t } = useTranslation('workspaceAgents')
  const { save, saving } = useSaveAgent('agent.mention', agent)
  const reads = setup.abilities.includes('conversations')
  return (
    <OwnLine
      id="agent.mention"
      name={t('mention.name')}
      value={t(agent.on_mention ? 'mention.on' : 'mention.off')}
      why={t(agent.on_mention && !reads ? 'mention.needs' : 'mention.help')}
      end={
        <Switch
          className="min-h-8 max-[760px]:min-h-11"
          aria-label={t('mention.switch')}
          checked={agent.on_mention}
          disabled={saving}
          onCheckedChange={(on_mention) =>
            save(
              on_mention
                ? { on_mention, abilities: toggleAbility(setup.abilities, 'conversations', true) }
                : { on_mention },
            )
          }
        />
      }
    />
  )
}
