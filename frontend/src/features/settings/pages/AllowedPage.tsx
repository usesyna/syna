import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { hasCapability, queryKeys, useInstance } from '@/api/hooks'
import type { Action } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { useGroups } from '@/features/people/groups'
import { useReachWords } from '@/features/people/words'
import { sharingKeys } from '@/features/sharing/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { settingsPaths } from '@/lib/paths'
import { settingsKeys, useWorkspaceRules, useWorkspaceSettings } from '../api'
import type { WorkspaceSettings } from '../api'
import { useSaveLine } from '../lines/context'
import { Choices, Help } from '../lines/controls'
import { Line, Section } from '../lines/Line'
import { useLineName } from '../lines/names'
import type { LineId } from '../lines/registry'
import { SettingsPage } from '../lines/SettingsPage'
import { Ask, LineFailed, touch, useAccessTo } from './pieces'

type Who = 'off' | 'admins' | 'managers' | 'editors' | 'everyone' | 'groups'
type Stopping = Schemas['Stopping']
type Change = Schemas['WorkspaceSettingsInput']

/** Each thing with who may be let do it, as the server accepts it. */
const ALLOWED = [
  ['ws.mayProjects', 'create_projects', ['off', 'admins', 'editors', 'groups']],
  ['ws.mayPublish', 'public_links', ['off', 'admins', 'editors', 'groups']],
  ['ws.mayExport', 'export', ['off', 'admins', 'editors', 'everyone', 'groups']],
  ['ws.mayGuests', 'guests', ['off', 'admins', 'managers', 'groups']],
  ['ws.maySources', 'personal_sources', ['off', 'admins', 'editors', 'groups']],
  ['ws.mayApps', 'connect_apps', ['off', 'admins', 'editors', 'everyone', 'groups']],
  ['ws.mayAgents', 'create_agents', ['off', 'admins', 'editors', 'groups']],
] as const satisfies readonly (readonly [LineId, Action, readonly Who[]])[]

/** Who may do what in the workspace, one line for each thing. */
export default function AllowedPage() {
  return (
    <SettingsPage page="ws.allowed">
      <Section>
        {ALLOWED.map(([id, action, choices]) => (
          <AllowedLine key={id} id={id} action={action} choices={choices} />
        ))}
      </Section>
    </SettingsPage>
  )
}

interface AllowedProps {
  id: LineId
  action: Action
  choices: readonly Who[]
}

function AllowedLine(props: AllowedProps) {
  const access = useAccessTo(props.id)
  if (access === 'hidden') return null
  return access === 'edit' ? <ToChange {...props} /> : <ToRead {...props} />
}

function ToRead({ id, action }: AllowedProps) {
  const { t } = useTranslation('settings')
  const rules = useWorkspaceRules(useCurrentWorkspace().id)
  if (rules.isError) return <LineFailed id={id} query={rules} />
  const now = rules.data?.[action]
  return <Line id={id} value={now && t(`wsAllowed.now.${now}`)} />
}

function ToChange({ id, action, choices }: AllowedProps) {
  const { t } = useTranslation('settings')
  const { join } = useReachWords()
  const label = useLineName()(id)
  const workspace = useCurrentWorkspace()
  const queryClient = useQueryClient()
  const instance = useInstance().data
  const settings = useWorkspaceSettings(workspace.id)
  const groups = useGroups(workspace.id).data
  const { save, saving: writing } = useSaveLine(id)
  const [checking, setChecking] = useState(false)
  const [problem, setProblem] = useState<unknown>()
  const saving = writing || checking
  /** The groups being chosen, before "Save". */
  const [picking, setPicking] = useState<string[] | null>(null)
  const [question, setQuestion] = useState<{ body: Change; stopping: Stopping } | null>(null)
  const [existing, setExisting] = useState<'stop' | 'keep'>('stop')
  if (settings.isError) return <LineFailed id={id} query={settings} />

  const { data } = settings
  const now = data?.[action]
  const chosen = data?.allowed_groups?.[action] ?? []
  const left = data?.kept?.[action]?.length ?? 0
  const picked = picking ?? chosen
  const path = { workspace_id: workspace.id }
  const names = join((groups ?? []).filter((one) => chosen.includes(one.id)).map((one) => one.name))

  const change = async (body: Change, stays: 'stop' | 'keep' = 'stop') => {
    const saved: WorkspaceSettings = await unwrap(
      api.PATCH('/api/v1/workspaces/{workspace_id}/settings', {
        params: { path, query: { existing: stays } },
        body,
      }),
    )
    queryClient.setQueryData(settingsKeys.settings(workspace.id), saved)
    setPicking(null)
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: settingsKeys.rules(workspace.id) }),
      queryClient.invalidateQueries({ queryKey: sharingKeys.all }),
      // What every screen offers follows it.
      queryClient.invalidateQueries({ queryKey: queryKeys.me }),
    ])
  }

  /** What of today would stop is said first; with nothing to stop it is saved at once. */
  async function choose(who: Who, ids = chosen) {
    if (!data) return
    const body: Change = { [action]: who }
    if (who === 'groups') body.allowed_groups = { [action]: ids }
    // The groups of the other lines are not of this change.
    const back: Change = { [action]: now, allowed_groups: { [action]: chosen } }
    setChecking(true)
    setProblem(undefined)
    try {
      const [stopping] = await unwrap(
        api.POST('/api/v1/workspaces/{workspace_id}/settings/preview', {
          params: { path },
          body,
        }),
      )
      if (stopping) {
        setExisting('stop')
        setQuestion({ body, stopping })
      } else void save(() => change(body), { undo: () => change(back) })
    } catch (error) {
      setProblem(error)
    } finally {
      setChecking(false)
    }
  }

  const apps = action === 'connect_apps'
  return (
    <>
      <Line
        id={id}
        value={
          now &&
          (now === 'groups' && names
            ? t('wsAllowed.only', { groups: names })
            : t(`wsAllowed.now.${now}`))
        }
        why={
          action === 'public_links' && instance && !hasCapability(instance, 'public_links')
            ? t('wsSharing.publish.serverOff')
            : undefined
        }
      >
        {now ? (
          <div className="grid gap-3">
            {problem ? <FormAlert>{errorMessage(problem)}</FormAlert> : null}
            <Choices<Who>
              label={label}
              value={picking ? 'groups' : now}
              disabled={saving}
              onChoose={(who) => (who === 'groups' ? setPicking(chosen) : void choose(who))}
              options={choices.map((who) => ({
                value: who,
                label: t(`wsAllowed.who.${who}`),
                hint:
                  who === 'groups'
                    ? t('wsAllowed.groupsHint')
                    : who === 'managers'
                      ? t('wsPeople.guests.managersHint')
                      : who === 'off' && action === 'guests'
                        ? t('wsPeople.guests.offHint')
                        : undefined,
              }))}
            />
            {picking || now === 'groups' ? (
              <div className="grid gap-1.5 pl-7">
                {groups?.length ? (
                  <div role="group" aria-label={t('wsAllowed.who.groups')} className="grid">
                    {groups.map((group) => (
                      <Checkbox
                        key={group.id}
                        checked={picked.includes(group.id)}
                        disabled={saving}
                        onCheckedChange={(on) =>
                          setPicking(
                            on === true
                              ? [...picked, group.id]
                              : picked.filter((one) => one !== group.id),
                          )
                        }
                        label={group.name}
                        className="min-h-8.5 justify-self-start max-[760px]:min-h-11"
                      />
                    ))}
                  </div>
                ) : (
                  <p className="text-sm text-fg-muted">
                    {t('wsAllowed.noGroups')}{' '}
                    <Link
                      to={settingsPaths.workspace(workspace.slug, 'people', 'ws.teams')}
                      className="font-semibold text-secondary-text underline-offset-3 hover:underline"
                    >
                      {t('wsAllowed.toGroups')}
                    </Link>
                  </p>
                )}
                {picking && groups?.length ? (
                  <div className="flex flex-wrap gap-2">
                    <Button
                      size="sm"
                      variant="primary"
                      className={touch}
                      loading={saving}
                      disabled={!picked.length}
                      onClick={() => void choose('groups', picked)}
                    >
                      {t('page.save')}
                    </Button>
                    <Button
                      size="sm"
                      variant="ghost"
                      className={touch}
                      disabled={saving}
                      onClick={() => setPicking(null)}
                    >
                      {t('page.keep')}
                    </Button>
                  </div>
                ) : null}
              </div>
            ) : null}
            <Help>{t(`wsAllowed.help.${action}`)}</Help>
            {left ? <Help>{t('wsAllowed.left', { count: left })}</Help> : null}
          </div>
        ) : null}
      </Line>
      <Ask
        open={question !== null}
        onOpenChange={(open) => (open ? null : setQuestion(null))}
        title={t(apps ? 'wsAllowed.ask.apps' : 'wsAllowed.ask.title')}
        confirmLabel={t(apps ? 'wsAllowed.ask.disconnect' : 'page.save')}
        destructive={apps}
        onConfirm={() => {
          if (question) void save(() => change(question.body, existing))
          setQuestion(null)
        }}
      >
        <div className="grid gap-2">
          <p>
            {question
              ? t(`wsAllowed.stops.${question.stopping.action as 'connect_apps'}`, {
                  count: question.stopping.things,
                })
              : null}
          </p>
          {apps ? null : (
            <Choices
              label={t('wsAllowed.ask.title')}
              value={existing}
              onChoose={setExisting}
              options={[
                {
                  value: 'stop',
                  label: t('wsAllowed.ask.stop'),
                  hint: t('wsAllowed.ask.stopHint'),
                },
                {
                  value: 'keep',
                  label: t('wsAllowed.ask.keep'),
                  hint: t('wsAllowed.ask.keepHint'),
                },
              ]}
            />
          )}
        </div>
      </Ask>
    </>
  )
}
