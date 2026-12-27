import { UserPlus } from 'lucide-react'
import { useContext, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useSearchParams } from 'react-router'
import { hasDuty, isAdminRole, useLevels } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { ListLoading } from '@/components/ListLoading'
import { InviteDialog } from '@/features/people/InviteDialog'
import { Segments } from '@/features/people/Segments'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { PHONE, useMediaQuery } from '@/lib/useMediaQuery'
import { FoundContext } from '../lines/context'
import { ActionLine, Advanced, Line, LineError, LineList, Section } from '../lines/Line'
import type { LineId } from '../lines/registry'
import { SettingsPage } from '../lines/SettingsPage'
import { usePeople } from './people/data'
import { Grid } from './people/Grid'
import { Groups } from './people/Groups'
import { AccessReviewLine } from './people/AccessReview'
import { GuestsLine } from './people/Guests'
import { Invites } from './people/Invites'
import { LevelsLine } from './people/Levels'
import { PeopleList } from './people/PeopleList'
import { ProjectList } from './people/ProjectList'
import { TwoStepLine } from './people/TwoStep'
import { touch, useAccessTo } from './pieces'

export default function PeoplePage() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const label = useWorkspaceLabel()(workspace)
  const manager = hasDuty(workspace, 'people')
  const [params, setParams] = useSearchParams()
  const [clicked, setInviting] = useState(false)
  // An address can ask for the dialog; closing it, the address forgets it.
  const searching = useContext(FoundContext) !== null
  const asked = !searching && params.get('invite') === '1'
  const inviting = manager && (clicked || asked)
  const invite = (
    <Button variant="primary" className={touch} onClick={() => setInviting(true)}>
      <UserPlus aria-hidden />
      {t('wsPeople.invite.button')}
    </Button>
  )

  return (
    <>
      <SettingsPage page="ws.people" actions={manager ? invite : undefined}>
        {/* On the page the button beside the title does it. */}
        {searching ? <ActionLine id="ws.invite" value="" action={invite} /> : null}
        <WhenShown id="ws.people">
          <People />
        </WhenShown>
        <WhenShown id="ws.teams">
          <Groups />
        </WhenShown>
        {manager ? (
          <>
            <Section title={t('wsPeople.sections.waiting')}>
              <WhenShown id="ws.invites">
                <Invites />
              </WhenShown>
            </Section>
            <Section title={t('wsPeople.sections.outside')}>
              <WhenShown id="ws.guests">
                <GuestsLine />
              </WhenShown>
            </Section>
          </>
        ) : null}
        <Advanced>
          <WhenShown id="ws.grid">
            <GridLine />
          </WhenShown>
          <WhenShown id="ws.accessReview">
            <AccessReviewLine />
          </WhenShown>
          <LevelsLine />
          <TwoStepLine />
        </Advanced>
      </SettingsPage>
      {manager ? (
        <InviteDialog
          workspace={workspace}
          workspaceLabel={label}
          open={inviting}
          onOpenChange={(open) => {
            setInviting(open)
            if (open || !asked) return
            setParams(
              (current) => {
                const next = new URLSearchParams(current)
                next.delete('invite')
                return next
              },
              { replace: true, preventScrollReset: true },
            )
          }}
        />
      ) : null}
    </>
  )
}

/** Reads nothing for a line that is not drawn: the search shows only a few. */
function WhenShown({ id, children }: { id: LineId; children: ReactNode }) {
  return useAccessTo(id) === 'hidden' ? null : <>{children}</>
}

/** Who is here, by person or, for who manages it, by project. */
function People() {
  const { t } = useTranslation('settings')
  const { workspace, manager, me, people, projects, groups, failed } = usePeople()
  const [params, setParams] = useSearchParams()
  // Who opens a project is changed there: it is of who manages the workspace.
  const admin = isAdminRole(workspace.role)
  const byProject = admin && params.get('view') === 'projects'

  const show = (view: 'people' | 'projects', person?: string) =>
    setParams(
      (current) => {
        const next = new URLSearchParams(current)
        if (view === 'projects') next.set('view', view)
        else next.delete('view')
        if (person) next.set('open', `person:${person}`)
        return next
      },
      { replace: !person, preventScrollReset: true },
    )

  const managing = people?.filter(
    ({ member }) => member.role === 'owner' || member.role === 'admin',
  ).length
  return (
    <LineList
      id="ws.people"
      value={
        people &&
        t('wsPeople.people.count', {
          count: managing,
          total: t('wsPeople.people.total', { count: people.length }),
        })
      }
    >
      <Section
        title={t('wsPeople.sections.here')}
        actions={
          admin ? (
            <Segments
              label={t('wsPeople.people.view')}
              value={byProject ? 'projects' : 'people'}
              onChoose={(view) => show(view)}
              options={[
                { value: 'people', label: t('wsPeople.people.byPerson') },
                { value: 'projects', label: t('wsPeople.people.byProject') },
              ]}
            />
          ) : undefined
        }
      >
        {failed ? (
          <LineError error={failed.error} onRetry={() => void failed.refetch()} />
        ) : !people || !projects ? (
          <ListLoading rows={5} />
        ) : byProject ? (
          <ProjectList
            people={people}
            projects={projects}
            groups={groups}
            onChoose={(userId) => show('people', userId)}
          />
        ) : (
          <PeopleList
            people={people}
            projects={projects}
            groups={groups}
            me={me}
            manager={manager}
          />
        )}
      </Section>
    </LineList>
  )
}

function GridLine() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const { people, projects, failed } = usePeople()
  const levels = useLevels(workspace.id).data
  // A table needs the width: on a phone "By project" says the same things.
  if (useMediaQuery(PHONE)) return null
  return (
    <Line id="ws.grid" value={t('wsPeople.grid.value')} full>
      {failed ? (
        <LineError error={failed.error} onRetry={() => void failed.refetch()} />
      ) : people && projects ? (
        <Grid people={people} projects={projects} levels={levels ?? []} />
      ) : (
        <ListLoading rows={5} />
      )}
    </Line>
  )
}
