import type { TFunction } from 'i18next'
import { useTranslation } from 'react-i18next'
import type { Agent, AgentRun, AgentSchedule } from '@/features/workspaceAgents/api'
import { formatRelative } from '@/lib/format'
import { cityOf } from '../general/zones'

type Words = TFunction<'workspaceAgents'>

export const WEEKDAYS = [
  'monday',
  'tuesday',
  'wednesday',
  'thursday',
  'friday',
  'saturday',
  'sunday',
] as const

/** "Friday" in the language of the reader. 2024 began on a Monday. */
export function weekdayName(day: (typeof WEEKDAYS)[number], language: string): string {
  return new Intl.DateTimeFormat(language, { weekday: 'long', timeZone: 'UTC' }).format(
    new Date(Date.UTC(2024, 0, 1 + WEEKDAYS.indexOf(day))),
  )
}

/** "Every Friday at 17:00, Rome time". */
export function scheduleText(schedule: AgentSchedule, t: Words, language: string): string {
  const { time, time_zone } = schedule
  const said = { time, city: cityOf(time_zone) }
  if (schedule.every === 'weekly' && schedule.weekday)
    return t('schedule.weeklyAt', { ...said, day: weekdayName(schedule.weekday, language) })
  if (schedule.every === 'monthly') return t('schedule.monthlyAt', { ...said, day: schedule.day })
  return t('schedule.dailyAt', said)
}

/** How an agent is now, in a few words. */
export function useAgentState(): (agent: Agent) => string {
  const { t, i18n } = useTranslation('workspaceAgents')
  return (agent) => {
    if (agent.pause_reason) return t('state.paused')
    if (!agent.enabled) return t('state.off')
    if (agent.unavailable) return t('state.unavailable')
    return agent.last_run_at
      ? t('state.worked', { when: formatRelative(agent.last_run_at, i18n.language) })
      : t('state.on')
  }
}

/** How a run ended, and why when it did not get to the end. */
export function runState(run: AgentRun, t: Words): string {
  const state = t(`run.status.${run.status}`)
  // "Nothing to do" is a good end, and says it alone.
  if (run.reason === 'nothing_to_do') return t('run.reason.nothing_to_do')
  return run.reason && run.reason !== 'stopped'
    ? t('run.because', { state, reason: t(`run.reason.${run.reason}`) })
    : state
}
