import { Hash, Lock, MessagesSquare } from 'lucide-react'
import { useId, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useWorkspaceRetention } from '@/features/retention/api'
import { periodText } from '@/features/retention/words'
import { useLevels, useProjects } from '@/api/hooks'
import type { Level, Project, Workspace } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { levelName } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { SearchField, Select } from '@/components/ui/Input'
import { Issues } from '@/features/imports/Issues'
import { canEditIn } from '@/features/pages/roles'
import { useMembers } from '@/features/people/api'
import { formatDate, formatNumber } from '@/lib/format'
import { useCancelSlack, useChooseSlack, useConfirmSlack } from './api'
import type { SlackAnalysis, SlackChannel, SlackChoices, SlackImport, SlackPlace } from './api'
import { slackErrorMessage } from './words'

const SHOWN = 100
const NAMES = 6

/** A private conversation no member can enter: it is counted among what stays out. */
const closed = (channel: SlackChannel) =>
  channel.kind !== 'public' && !channel.enters.length && !channel.place

interface ReviewProps {
  row: SlackImport
  analysis: SlackAnalysis
  workspace: Workspace
}

/** Before anything is written: which channels, where they go, and who is who. */
export function Review({ row, analysis, workspace }: ReviewProps) {
  const { t, i18n } = useTranslation('slackImport')
  const projects = useProjects(workspace.id)
  const levels = useLevels(workspace.id)
  const choose = useChooseSlack(row.id)
  const confirm = useConfirmSlack(row.id)
  const cancel = useCancelSlack(row.id)
  const number = (value: number) => formatNumber(value, i18n.language)
  const chosen = analysis.channels.filter(
    (channel) => channel.place && (channel.kind === 'public' || channel.enters.length),
  )
  const messages = chosen.reduce((sum, channel) => sum + channel.messages, 0)
  const places = projects.data?.filter(
    (project) => canEditIn(project) && project.default_level_rank <= workspace.clearance_rank,
  )
  const start = places?.find((project) => project.is_default) ?? places?.[0]
  const place: SlackPlace | null = start
    ? { project_id: start.id, level_rank: start.default_level_rank }
    : null
  const problem = confirm.error ?? choose.error ?? cancel.error
  const groups = [
    { key: 'public', channels: analysis.channels.filter((channel) => channel.kind === 'public') },
    {
      key: 'private',
      channels: analysis.channels.filter((item) => item.kind !== 'public' && !closed(item)),
    },
  ] as const

  return (
    <div className="grid gap-10">
      <Facts analysis={analysis} />
      {groups.map(({ key, channels }) =>
        channels.length && places && place && levels.data ? (
          <Channels
            key={key}
            kind={key}
            channels={channels}
            people={analysis.people}
            projects={places}
            levels={levels.data.filter((level) => level.rank <= workspace.clearance_rank)}
            start={place}
            onChoose={(next) => choose.mutate({ channels: next })}
          />
        ) : null,
      )}
      <People
        analysis={analysis}
        workspace={workspace}
        onChoose={(people) => choose.mutate({ people })}
      />
      <LeftOut analysis={analysis} />
      <div className="grid gap-3 border-t border-border-strong pt-5">
        {problem ? <FormAlert>{slackErrorMessage(problem)}</FormAlert> : null}
        <p className="max-w-(--measure) text-sm text-fg-muted">{t('review.quiet')}</p>
        <OldOnes workspaceId={workspace.id} />
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="primary"
            disabled={!chosen.length || choose.isPending}
            loading={confirm.isPending}
            onClick={() => confirm.mutate()}
          >
            {chosen.length
              ? t('review.confirm', { count: messages, formatted: number(messages) })
              : t('review.choose')}
          </Button>
          <Button variant="ghost" loading={cancel.isPending} onClick={() => cancel.mutate()}>
            {t('review.cancel')}
          </Button>
        </div>
      </div>
    </div>
  )
}

/** What is in the archive, in a line of figures. */
function Facts({ analysis }: { analysis: SlackAnalysis }) {
  const { t, i18n } = useTranslation('slackImport')
  const times = analysis.channels.flatMap(({ first_at, last_at }) =>
    first_at && last_at ? [first_at, last_at] : [],
  )
  times.sort()
  const facts = [
    { key: 'messages', value: analysis.channels.reduce((sum, item) => sum + item.messages, 0) },
    { key: 'channels', value: analysis.channels.length },
    { key: 'people', value: analysis.people.length },
  ] as const
  return (
    <div className="grid gap-3 border-y border-border py-4">
      <dl className="grid grid-cols-3 gap-x-4">
        {facts.map(({ key, value }) => (
          <div key={key} className="grid gap-0.5">
            <dt className="text-xs font-semibold text-fg-subtle">{t(`review.facts.${key}`)}</dt>
            <dd className="font-display text-2xl leading-tight font-bold tracking-display tabular-nums sm:text-3xl">
              {formatNumber(value, i18n.language)}
            </dd>
          </div>
        ))}
      </dl>
      {times.length ? (
        <p className="text-sm text-fg-muted">
          {t('review.dates', {
            from: formatDate(times[0]!, i18n.language),
            to: formatDate(times.at(-1)!, i18n.language),
          })}
        </p>
      ) : null}
    </div>
  )
}

function Channels({
  kind,
  channels,
  people,
  projects,
  levels,
  start,
  onChoose,
}: {
  kind: 'public' | 'private'
  channels: SlackChannel[]
  people: SlackAnalysis['people']
  projects: Project[]
  levels: Level[]
  /** Where a channel goes when it is ticked. */
  start: SlackPlace
  onChoose: (channels: NonNullable<SlackChoices['channels']>) => void
}) {
  const { t } = useTranslation('slackImport')
  const id = useId()
  const on = channels.filter((channel) => channel.place).length
  const names = useMemo(() => new Map(people.map(({ id, name }) => [id, name])), [people])
  return (
    <section aria-labelledby={id} className="grid gap-2">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 id={id} className="font-display text-xl font-semibold tracking-heading">
          {t(`review.${kind}.title`)}
        </h2>
        <Checkbox
          checked={on === 0 ? false : on === channels.length ? true : 'indeterminate'}
          onCheckedChange={(checked) =>
            onChoose(
              Object.fromEntries(
                channels.map((channel) => [
                  channel.id,
                  checked === true ? (channel.place ?? channel.existing ?? start) : null,
                ]),
              ),
            )
          }
          label={t('review.all')}
        />
      </div>
      <p className="max-w-(--measure) text-sm text-fg-muted">{t(`review.${kind}.help`)}</p>
      <ul className="divide-y divide-border border-y border-border">
        {channels.map((channel) => (
          <ChannelRow
            key={channel.id}
            channel={channel}
            names={names}
            projects={projects}
            levels={levels}
            onChoose={(place) => onChoose({ [channel.id]: place })}
            start={start}
          />
        ))}
      </ul>
    </section>
  )
}

const ICONS = { public: Hash, private: Lock, group: MessagesSquare, direct: MessagesSquare }

function ChannelRow({
  channel,
  names,
  projects,
  levels,
  start,
  onChoose,
}: {
  channel: SlackChannel
  names: Map<string, string>
  projects: Project[]
  levels: Level[]
  start: SlackPlace
  onChoose: (place: SlackPlace | null) => void
}) {
  const { t, i18n } = useTranslation('slackImport')
  const { t: tCommon } = useTranslation()
  const id = useId()
  const Icon = ICONS[channel.kind]
  const place = channel.place
  const level = levels.find((item) => item.rank === place?.level_rank)
  const hidden = channel.kind !== 'public'
  const named = (people: string[]) => people.map((person) => names.get(person) ?? person)
  const enters = named(channel.enters)
  const out = named(channel.stays_out)
  // Only who was in a private conversation sees what it is called.
  const title =
    channel.name ?? (channel.kind === 'public' ? channel.id : t(`review.kinds.${channel.kind}`))
  const called = channel.name ?? `${title}, ${[...enters, ...out].slice(0, NAMES).join(', ')}`
  const notes = [
    t('review.messages', {
      count: channel.messages,
      formatted: formatNumber(channel.messages, i18n.language),
    }),
    channel.last_at
      ? t('review.until', { date: formatDate(channel.last_at, i18n.language) })
      : null,
    channel.archived ? t('review.archived') : null,
    channel.skipped ? t(`done.skipped.${channel.skipped}`) : null,
    place && channel.readers !== null ? t('review.readers', { count: channel.readers }) : null,
  ].filter(Boolean)
  return (
    <li className="grid gap-2 py-2.5 sm:grid-cols-[minmax(0,1fr)_22rem] sm:items-center sm:gap-4">
      <div className="grid min-w-0 gap-0.5">
        <Checkbox
          className="items-start"
          aria-describedby={hidden ? id : undefined}
          checked={Boolean(place)}
          onCheckedChange={(checked) =>
            onChoose(checked === true ? (channel.existing ?? start) : null)
          }
          label={
            <span className="grid min-w-0 gap-0.5 leading-snug">
              <span className="flex min-w-0 items-center gap-1.5 font-medium">
                <Icon aria-hidden className="size-3.5 shrink-0 text-fg-subtle" />
                <span className="min-w-0 wrap-anywhere">{title}</span>
              </span>
              <span className="text-sm text-fg-muted">{notes.join(' · ')}</span>
            </span>
          }
        />
        {hidden ? (
          <div id={id} className="grid gap-0.5 pl-6 text-sm leading-snug text-fg-muted">
            {enters.length ? <Names text="enters" names={enters} /> : null}
            {out.length ? <Names text="stays" names={out} /> : null}
            {enters.length ? null : <p className="text-warning-text">{t('review.nobody')}</p>}
          </div>
        ) : null}
      </div>
      {place && channel.existing && !channel.skipped ? (
        // It goes on where it is: nobody else gets to read it.
        <p className="pl-6 text-sm text-fg-muted sm:pl-0">
          {t('review.existing', {
            project: projects.find((item) => item.id === place.project_id)?.name,
            level: level && levelName(level, tCommon),
          })}
        </p>
      ) : place ? (
        <span className="grid grid-cols-2 gap-2 pl-6 sm:pl-0">
          <Select
            aria-label={t('review.project', { name: called })}
            value={place.project_id}
            onChange={(event) => {
              const next = projects.find((item) => item.id === event.target.value)!
              onChoose({ project_id: next.id, level_rank: next.default_level_rank })
            }}
          >
            {projects.map((item) => (
              <option key={item.id} value={item.id}>
                {item.name}
              </option>
            ))}
          </Select>
          <LevelChoice
            label={t('review.level', { name: called })}
            levels={levels}
            value={place.level_rank}
            onChange={(level_rank) => onChoose({ ...place, level_rank })}
          />
        </span>
      ) : null}
    </li>
  )
}

/** Who gets in or stays out: the first few, and everybody when asked. */
function Names({ text, names }: { text: 'enters' | 'stays'; names: string[] }) {
  const { t, i18n } = useTranslation('slackImport')
  const [all, setAll] = useState(false)
  const cut = !all && names.length > NAMES + 2
  const listed = cut
    ? `${names.slice(0, NAMES).join(', ')} ${t('review.more', { count: names.length - NAMES })}`
    : new Intl.ListFormat(i18n.language).format(names)
  return (
    <p className="wrap-anywhere">
      {t(`review.${text}`, { names: listed })}{' '}
      {cut ? (
        <button
          type="button"
          onClick={() => setAll(true)}
          className="cursor-pointer rounded-xs text-secondary-text hover:underline focus-visible:shadow-focus focus-visible:outline-none"
        >
          {t('review.showAll')}
        </button>
      ) : null}
    </p>
  )
}

function LevelChoice({
  label,
  levels,
  value,
  onChange,
}: {
  label: string
  levels: Level[]
  value: number
  onChange: (rank: number) => void
}) {
  const { t } = useTranslation()
  return (
    <Select
      aria-label={label}
      value={value}
      onChange={(event) => onChange(Number(event.target.value))}
    >
      {levels.map((level) => (
        <option key={level.id} value={level.rank}>
          {levelName(level, t)}
        </option>
      ))}
    </Select>
  )
}

/** Who each person of Slack is here. Nobody is invited: the others stay as a name. */
function People({
  analysis,
  workspace,
  onChoose,
}: {
  analysis: SlackAnalysis
  workspace: Workspace
  onChoose: (people: Record<string, string | null>) => void
}) {
  const { t, i18n } = useTranslation('slackImport')
  const members = useMembers(workspace.id)
  const [query, setQuery] = useState('')
  const [all, setAll] = useState(false)
  const matched = analysis.people.filter((person) => person.user_id).length
  const candidates = useMemo(
    () =>
      (members.data ?? [])
        .filter((member) => member.status === 'active' && member.role !== 'guest')
        .sort((a, b) => a.name.localeCompare(b.name)),
    [members.data],
  )
  const words = query.trim().toLowerCase()
  const found = analysis.people.filter((person) =>
    `${person.name} ${person.email ?? ''}`.toLowerCase().includes(words),
  )
  const shown = all ? found : found.slice(0, SHOWN)
  if (!analysis.people.length) return null
  return (
    <section aria-labelledby="slack-people" className="grid gap-2">
      <h2 id="slack-people" className="font-display text-xl font-semibold tracking-heading">
        {t('review.people.title')}
      </h2>
      <p className="max-w-(--measure) text-sm text-fg-muted">
        {t('review.people.matched', { count: matched, total: analysis.people.length })}{' '}
        {t('review.people.help')}
      </p>
      {analysis.people.length > 12 ? (
        <SearchField
          label={t('review.people.search')}
          placeholder={t('review.people.search')}
          value={query}
          onValueChange={setQuery}
          className="max-w-80"
        />
      ) : null}
      <ul className="divide-y divide-border border-y border-border">
        {shown.map((person) => (
          <li
            key={person.id}
            className="grid gap-2 py-2.5 sm:grid-cols-[minmax(0,1fr)_22rem] sm:items-center sm:gap-4"
          >
            <span className="grid min-w-0 gap-0.5 leading-snug">
              <span className="font-medium wrap-anywhere">{person.name}</span>
              <span className="text-sm wrap-anywhere text-fg-muted">
                {[
                  person.email,
                  t('review.messages', {
                    count: person.messages,
                    formatted: formatNumber(person.messages, i18n.language),
                  }),
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </span>
            </span>
            <Select
              aria-label={t('review.people.who', { name: person.name })}
              value={person.user_id ?? ''}
              onChange={(event) => onChoose({ [person.id]: event.target.value || null })}
            >
              <option value="">{t('review.people.nobody')}</option>
              {candidates.map((member) => (
                <option key={member.user_id} value={member.user_id}>
                  {member.name}
                </option>
              ))}
            </Select>
          </li>
        ))}
      </ul>
      {found.length > shown.length ? (
        <div>
          <Button size="sm" onClick={() => setAll(true)}>
            {t('review.people.all', { count: found.length })}
          </Button>
        </div>
      ) : null}
      {!found.length ? <p className="text-sm text-fg-muted">{t('review.people.none')}</p> : null}
    </section>
  )
}

/** What will not come in, and why. */
function LeftOut({ analysis }: { analysis: SlackAnalysis }) {
  const { t, i18n } = useTranslation('slackImport')
  const reasons = (['service', 'deleted', 'empty', 'unreadable', 'repeated'] as const).filter(
    (reason) => analysis.left_out[reason],
  )
  const hidden = analysis.channels.filter(
    (item) => item.kind !== 'public' && !item.place && !closed(item),
  )
  const nobody = analysis.channels.filter(closed)
  const files = analysis.channels.reduce((sum, item) => sum + (item.place ? item.files : 0), 0)
  const lines: ReactNode[] = [
    ...reasons.map((reason) =>
      t(`review.leftOut.${reason}`, {
        count: analysis.left_out[reason],
        formatted: formatNumber(analysis.left_out[reason], i18n.language),
      }),
    ),
    hidden.length ? t('review.leftOut.private', { count: hidden.length }) : null,
    nobody.length ? t('review.leftOut.nobody', { count: nobody.length }) : null,
    files
      ? t('review.leftOut.files', { count: files, formatted: formatNumber(files, i18n.language) })
      : null,
    analysis.unknown_files ? t('review.leftOut.unknown', { count: analysis.unknown_files }) : null,
  ].filter(Boolean)
  if (!lines.length && !analysis.skipped_count) return null
  return (
    <section aria-labelledby="slack-left-out" className="grid gap-2">
      <h2 id="slack-left-out" className="font-display text-xl font-semibold tracking-heading">
        {t('review.leftOut.title')}
      </h2>
      <ul className="grid max-w-(--measure) gap-1 text-sm text-fg-muted">
        {lines.map((line, index) => (
          <li key={index}>{line}</li>
        ))}
      </ul>
      <Issues
        tone="skip"
        lang={i18n.language}
        title={t('review.leftOut.parts', { count: analysis.skipped_count })}
        explanation={t('review.leftOut.partsHelp')}
        issues={analysis.skipped.map((item) => ({
          path: item.path,
          reason: t(`review.leftOut.reasons.${item.reason}`),
        }))}
      />
    </section>
  )
}

/** Old messages brought into a workspace that deletes them would go in the next night. */
function OldOnes({ workspaceId }: { workspaceId: string }) {
  const { t } = useTranslation('slackImport')
  const { t: tRetention } = useTranslation('retention')
  const days = useWorkspaceRetention(workspaceId).data?.days
  if (!days) return null
  const period = periodText(tRetention, days).toLowerCase()
  return (
    <p className="max-w-(--measure) text-sm font-semibold text-warning-text">
      {t('review.old', { period })}
    </p>
  )
}
