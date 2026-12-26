import { useQueries, useQueryClient } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { useWorkspaces } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { settingsKeys, useWhoKnowsChoice } from '../../api'
import { useSaveLine } from '../../lines/context'
import { Choices, Help, SaveField } from '../../lines/controls'
import { Line } from '../../lines/Line'

type Choice = Schemas['WhoKnowsChoice']

/** Being suggested to colleagues, where an owner turned that on: one choice per workspace. */
export function WhoKnowsLine() {
  const { t } = useTranslation('settings')
  const members = useWorkspaces().filter((item) => item.role !== 'guest')
  const on = useQueries({
    queries: members.map((workspace) => ({
      queryKey: settingsKeys.rules(workspace.id),
      queryFn: () =>
        unwrap(
          api.GET('/api/v1/workspaces/{workspace_id}/rules', {
            params: { path: { workspace_id: workspace.id } },
          }),
        ),
    })),
    combine: (rules) => members.filter((_, index) => rules[index]?.data?.who_knows),
  })
  if (!on.length) return null
  return (
    <Line id="you.whoKnows" value={<Now workspace={on[0]!} several={on.length > 1} />}>
      <div className="grid gap-5">
        <Help>{t('youProfile.who.help')}</Help>
        {on.map((workspace) => (
          <Chosen key={workspace.id} workspace={workspace} named={on.length > 1} />
        ))}
      </div>
    </Line>
  )
}

/** How it is now, for the one workspace; with several, each says it inside the line. */
function Now({ workspace, several }: { workspace: Workspace; several: boolean }) {
  const { t } = useTranslation('settings')
  const choice = useWhoKnowsChoice(workspace.id).data
  if (several) return t('youProfile.who.perWorkspace')
  if (!choice) return null
  if (!choice.suggested) return t('youProfile.who.left')
  return choice.ask_about
    ? t('youProfile.who.about', { topics: choice.ask_about })
    : t('youProfile.who.suggested')
}

function Chosen({ workspace, named }: { workspace: Workspace; named: boolean }) {
  const { t } = useTranslation('settings')
  const label = useWorkspaceLabel()(workspace)
  const queryClient = useQueryClient()
  const { save, saving } = useSaveLine('you.whoKnows')
  const current = useWhoKnowsChoice(workspace.id).data
  if (!current) return null
  const change = async (body: Choice) => {
    const saved = await unwrap(
      api.PUT('/api/v1/workspaces/{workspace_id}/who-knows/me', {
        params: { path: { workspace_id: workspace.id } },
        body,
      }),
    )
    queryClient.setQueryData(settingsKeys.whoKnows(workspace.id), saved)
  }
  const choose = (next: Partial<Choice>) =>
    void save(() => change({ ...current, ...next }), {
      undo: () => change(current),
      keepOpen: true,
    })
  const withPlace = (text: string) => (named ? `${text} (${label})` : text)
  return (
    <div className="grid gap-3">
      {named ? <h3 className="text-md font-semibold text-fg">{label}</h3> : null}
      <Choices<'yes' | 'no'>
        label={withPlace(t('youProfile.who.choice'))}
        value={current.suggested ? 'yes' : 'no'}
        disabled={saving}
        onChoose={(value) => choose({ suggested: value === 'yes' })}
        options={[
          { value: 'yes', label: t('youProfile.who.yes') },
          { value: 'no', label: t('youProfile.who.no'), hint: t('youProfile.who.noHint') },
        ]}
      />
      {current.suggested ? (
        <div className="grid gap-1.5">
          <p className="text-md font-[550]">{t('youProfile.who.askAbout')}</p>
          <SaveField
            key={current.ask_about}
            label={withPlace(t('youProfile.who.askAbout'))}
            value={current.ask_about}
            maxLength={200}
            help={t('youProfile.who.askAboutHelp')}
            saving={saving}
            onSave={(value) => choose({ ask_about: value })}
          />
        </div>
      ) : null}
    </div>
  )
}
