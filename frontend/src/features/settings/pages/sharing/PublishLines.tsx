import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { hasCapability, useInstance } from '@/api/hooks'
import { useUpdateSharingSettings, useWorkspacePublicLinks } from '@/features/sharing/api'
import type { PublicLinksMode } from '@/features/sharing/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceSettings } from '../../api'
import { useSaveLine } from '../../lines/context'
import { Choices } from '../../lines/controls'
import { Line, SwitchLine } from '../../lines/Line'
import { useLineName } from '../../lines/names'
import { Ask, LineFailed } from '../pieces'

export function PublishLine() {
  const { t } = useTranslation('settings')
  const label = useLineName()('ws.publish')
  const workspace = useCurrentWorkspace()
  const personal = workspace.kind === 'personal'
  const instance = useInstance().data
  const settings = useWorkspaceSettings(workspace.id)
  const links = useWorkspacePublicLinks(workspace.id)
  const update = useUpdateSharingSettings(workspace.id)
  const { save, saving } = useSaveLine('ws.publish')
  const [stopping, setStopping] = useState(false)
  if (settings.isError) return <LineFailed id="ws.publish" query={settings} />

  // Only what the reader opens is counted: sites and other people's pages stop as well.
  const live = links.isSuccess ? links.data.filter((link) => link.status === 'active').length : 0
  const mode = settings.data?.public_links
  const nameOf = (value: PublicLinksMode) => {
    if (!personal) return t(`wsSharing.publish.${value}`)
    return t(
      value === 'off' ? 'wsSharing.publish.offPersonal' : 'wsSharing.publish.editorsPersonal',
    )
  }
  const change = (public_links: PublicLinksMode) => update.mutateAsync({ public_links })
  function apply(next: PublicLinksMode) {
    void save(() => change(next), {
      // Turning it off again stops every link: that is always asked.
      undo: mode && mode !== 'off' && next !== 'off' ? () => change(mode) : undefined,
    })
  }
  // Alone in a workspace, whoever manages it and whoever edits are the same person.
  const modes: PublicLinksMode[] = personal ? ['off', 'editors'] : ['off', 'admins', 'editors']
  return (
    <>
      <Line
        id="ws.publish"
        value={mode && nameOf(mode)}
        why={
          instance && !hasCapability(instance, 'public_links')
            ? t('wsSharing.publish.serverOff')
            : undefined
        }
      >
        {mode ? (
          <Choices<PublicLinksMode>
            label={label}
            value={personal && mode === 'admins' ? 'editors' : mode}
            disabled={saving}
            onChoose={(next) => (next === 'off' ? setStopping(true) : apply(next))}
            options={modes.map((value) => ({
              value,
              label: nameOf(value),
              hint:
                value === 'off'
                  ? t('wsSharing.publish.offHint')
                  : value === 'editors' && !personal
                    ? t('wsSharing.publish.editorsHint')
                    : undefined,
            }))}
          />
        ) : null}
      </Line>
      <Ask
        open={stopping}
        onOpenChange={setStopping}
        title={t('wsSharing.publish.askTitle')}
        confirmLabel={t('wsSharing.publish.askConfirm')}
        destructive
        onConfirm={() => {
          setStopping(false)
          apply('off')
        }}
      >
        {live > 0 ? <p>{t('wsSharing.publish.askBody', { count: live })}</p> : null}
        <p>{t(live > 0 ? 'wsSharing.publish.askMore' : 'wsSharing.publish.askAll')}</p>
      </Ask>
    </>
  )
}

export function PublicNameLine() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const settings = useWorkspaceSettings(workspace.id)
  const update = useUpdateSharingSettings(workspace.id)
  const { save } = useSaveLine('ws.publicName')
  if (settings.isError) return <LineFailed id="ws.publicName" query={settings} />
  const on = settings.data?.public_links_show_workspace
  const change = (value: boolean) => update.mutateAsync({ public_links_show_workspace: value })
  return (
    <SwitchLine
      id="ws.publicName"
      value={
        on === undefined
          ? undefined
          : on
            ? t('wsSharing.publicName.on', { workspace: workspace.name })
            : t('wsSharing.publicName.off')
      }
      checked={on ?? false}
      disabled={on === undefined}
      onCheckedChange={(next) => void save(() => change(next), { undo: () => change(!next) })}
    />
  )
}
