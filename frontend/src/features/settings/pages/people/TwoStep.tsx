import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import { hasDuty, isAdminRole, useMe } from '@/api/hooks'
import { isCancelled, useConfirmed } from '@/features/account/confirmation'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { paths } from '@/lib/paths'
import { settingsKeys, useWorkspaceRules, useWorkspaceSettings } from '../../api'
import { useSaveLine } from '../../lines/context'
import { Line, SwitchLine } from '../../lines/Line'
import { useConfirmedSave } from '../confirmed'
import { Ask, LineFailed } from '../pieces'

/** Whether everybody needs the code from the phone to come in. */
export function TwoStepLine() {
  return hasDuty(useCurrentWorkspace(), 'security') ? <Requirement /> : <Rule />
}

function Rule() {
  const { t } = useTranslation('settings')
  const rules = useWorkspaceRules(useCurrentWorkspace().id)
  if (rules.isError) return <LineFailed id="ws.requireTwoStep" query={rules} />
  return (
    <Line
      id="ws.requireTwoStep"
      value={
        rules.data &&
        t(rules.data.require_two_step ? 'wsPeople.twoStep.required' : 'wsPeople.twoStep.optional')
      }
    />
  )
}

function Requirement() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const label = useWorkspaceLabel()(workspace)
  const queryClient = useQueryClient()
  const user = useMe().data?.user
  const confirmed = useConfirmed()
  const settings = useWorkspaceSettings(workspace.id)
  const confirmedSave = useConfirmedSave()
  const { save } = useSaveLine('ws.requireTwoStep')
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>()
  if (settings.isError) return <LineFailed id="ws.requireTwoStep" query={settings} />

  const required = settings.data?.require_two_step
  // The server refuses it from somebody who would be left out themselves. Who signs in only
  // with the company account already satisfies it.
  const satisfied = user ? user.two_step_enabled || !user.has_password : false
  const value =
    required === undefined
      ? undefined
      : t(required ? 'wsPeople.twoStep.required' : 'wsPeople.twoStep.optional')

  if (required === false && !satisfied)
    return (
      <Line
        id="ws.requireTwoStep"
        fixed
        value={value}
        why={
          <Link
            to={paths.security}
            className="font-semibold text-secondary-text underline-offset-3 hover:underline"
          >
            {t('wsPeople.twoStep.first')}
          </Link>
        }
      />
    )

  const change = async (next: boolean) => {
    const saved = await unwrap(
      api.PATCH('/api/v1/workspaces/{workspace_id}/settings', {
        params: { path: { workspace_id: workspace.id } },
        body: { require_two_step: next },
      }),
    )
    queryClient.setQueryData(settingsKeys.settings(workspace.id), saved)
  }

  async function turnOff() {
    setBusy(true)
    await confirmedSave('ws.requireTwoStep', () => change(false), { undo: () => change(true) })
    setBusy(false)
  }

  async function turnOn() {
    setBusy(true)
    setError(undefined)
    try {
      await confirmed(() => change(true))
      setAsking(false)
      void save(() => Promise.resolve())
    } catch (reason) {
      if (!isCancelled(reason)) setError(reason)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <SwitchLine
        id="ws.requireTwoStep"
        value={value}
        checked={Boolean(required)}
        // Who looks after security asks for it, and only who manages the workspace stops asking.
        disabled={required === undefined || busy || (required && !isAdminRole(workspace.role))}
        onCheckedChange={(on) => (on ? setAsking(true) : void turnOff())}
      />
      <Ask
        open={asking}
        onOpenChange={(open) => {
          setError(undefined)
          setAsking(open)
        }}
        title={t('wsPeople.twoStep.question')}
        confirmLabel={t('wsPeople.twoStep.confirm')}
        pending={busy}
        error={error}
        onConfirm={() => void turnOn()}
      >
        <p>{t('wsPeople.twoStep.body', { workspace: label })}</p>
      </Ask>
    </>
  )
}
