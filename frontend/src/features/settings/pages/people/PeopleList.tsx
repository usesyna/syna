import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useLevels } from '@/api/hooks'
import type { Role } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { SearchField } from '@/components/ui/Input'
import { activeUntil } from '@/features/account/status/api'
import { PersonName } from '@/features/account/status/PersonStatus'
import { usePresence } from '@/features/conversations/api'
import { PresenceDot } from '@/features/conversations/presence/PresenceDot'
import { isNear, useUntilWords } from '@/features/people/ends'
import type { ReachProject } from '@/features/people/reach'
import { useReachWords } from '@/features/people/words'
import { usePageState } from '../../lines/context'
import { Thing } from '../../lines/Line'
import { matches, searchWords } from '../../lines/registry'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import type { AccessGroup } from '../../api'
import { openedBy, personReach } from './data'
import type { Draft, Person } from './data'
import { PersonPanel } from './PersonPanel'

/** So many people are listed at first, when there are clearly more. */
const FIRST = 8

/** One line for each person: what they can do and, for who may know it, how far they reach. */
export function PeopleList({
  people,
  projects,
  groups,
  me,
  manager,
}: {
  people: Person[]
  projects: ReachProject[]
  groups: AccessGroup[]
  me: string | undefined
  manager: boolean
}) {
  const { t } = useTranslation('settings')
  const { reach } = useReachWords()
  const until = useUntilWords()
  const workspace = useCurrentWorkspace()
  const levels = useLevels(workspace.id).data ?? []
  const presence = usePresence(workspace.id).data
  const { open } = usePageState()
  const [query, setQuery] = useState('')
  const [all, setAll] = useState(false)
  const [drafts, setDrafts] = useState<Record<string, Draft | undefined>>({})

  const rows = people.map((person) => {
    const { member } = person
    const stopped = !member.account_active
      ? t('wsPeople.reach.blocked')
      : member.status !== 'active'
        ? t('wsPeople.reach.suspended')
        : null
    const far =
      person.access && !stopped
        ? reach(
            member.role,
            personReach(person, projects),
            projects,
            manager,
            openedBy(person, projects),
          )
        : null
    const does = t(`wsPeople.does.${member.role as Exclude<Role, 'guest'>}`)
    // Who sees only some projects stands out, the usual case does not.
    const some =
      far !== null && !member.all_projects && member.role !== 'owner' && member.role !== 'admin'
    return { person, stopped, far, does, some }
  })
  const words = searchWords(query)
  const hits = words.length
    ? rows.filter(({ person, stopped, far, does }) =>
        matches(
          words,
          `${person.member.name} ${person.member.email} ${stopped ?? `${does}, ${far}`}`,
        ),
      )
    : rows
  const cut = !words.length && !all && rows.length > FIRST + 2
  // The person an address asks for is on screen, however far down the list.
  const shown = cut
    ? hits.filter((row, index) => index < FIRST || open === `person:${row.person.member.user_id}`)
    : hits

  return (
    <>
      {people.length > FIRST ? (
        <SearchField
          value={query}
          onValueChange={setQuery}
          label={t('wsPeople.people.search')}
          placeholder={t('wsPeople.people.search')}
          className="mt-1.5 mb-2.5"
        />
      ) : null}
      <div>
        {shown.map(({ person, stopped, far, does, some }) => {
          const { member } = person
          const here = presence?.find((entry) => entry.user_id === member.user_id)
          const status = here?.status
          const past = Boolean(status?.expires_at) && !activeUntil(status?.expires_at)
          return (
            <Thing
              key={member.user_id}
              id={`person:${member.user_id}`}
              full
              icon={
                <span className="relative inline-flex">
                  <Avatar name={member.name} userId={member.user_id} decorative />
                  {here ? (
                    <PresenceDot
                      presence={here.presence}
                      paused={Boolean(activeUntil(here.notifications_paused_until))}
                      className="absolute -right-0.5 -bottom-0.5"
                    />
                  ) : null}
                </span>
              }
              name={
                <span className="flex min-w-0 items-center gap-1.5">
                  <PersonName name={member.name} status={past ? null : status} />
                  {member.user_id === me ? (
                    <span className="shrink-0 font-regular text-fg-subtle">
                      {t('wsPeople.people.you')}
                    </span>
                  ) : null}
                  {member.is_external ? (
                    <span className="shrink-0 font-regular text-fg-subtle">
                      {t('wsPeople.external.tag')}
                    </span>
                  ) : null}
                </span>
              }
              value={
                stopped ? (
                  <span className="font-regular text-fg-subtle">{stopped}</span>
                ) : (
                  <span className="font-regular text-fg">
                    {does}
                    {far ? (
                      <>
                        ,{' '}
                        <span className={some ? 'font-semibold text-fg' : 'text-fg-muted'}>
                          {far}
                        </span>
                      </>
                    ) : null}
                    {person.access?.ends_on ? (
                      <span
                        className={
                          isNear(person.access.ends_on, workspace.time_zone)
                            ? 'text-warning-text'
                            : 'text-fg-muted'
                        }
                      >
                        , {until(person.access.ends_on)}
                      </span>
                    ) : null}
                  </span>
                )
              }
            >
              {person.access ? (
                <PersonPanel
                  person={person}
                  people={people}
                  projects={projects}
                  groups={groups}
                  levels={levels}
                  me={me}
                  draft={drafts[member.user_id]}
                  onDraft={(draft) =>
                    setDrafts((current) => ({ ...current, [member.user_id]: draft }))
                  }
                />
              ) : undefined}
            </Thing>
          )
        })}
      </div>
      {hits.length ? null : (
        <p role="status" className="py-3 text-fg-muted">
          {t('wsPeople.people.none')}
        </p>
      )}
      {shown.length < hits.length ? (
        <button
          type="button"
          onClick={() => setAll(true)}
          className="mt-2 min-h-9 cursor-pointer rounded-xs text-sm font-semibold text-fg-muted outline-none hover:text-fg focus-visible:shadow-focus max-[760px]:min-h-11"
        >
          {t('wsPeople.people.more', { count: hits.length - shown.length })}
        </button>
      ) : null}
    </>
  )
}
