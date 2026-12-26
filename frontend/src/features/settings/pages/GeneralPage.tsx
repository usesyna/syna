import { useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate } from 'react-router'
import { Button } from '@/components/ui/Button'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { settingsPaths } from '@/lib/paths'
import { ActionLine, Advanced, Section } from '../lines/Line'
import { SettingsPage } from '../lines/SettingsPage'
import { WorkspaceTrashDialog } from '../trash/DeleteTenancy'
import { BottomLine, DifferentLine, RowFieldsLine, WidthLine } from './general/DisplayLines'
import { IconLine, NameLine, TimeZoneLine } from './general/IdentityLines'
import { SnippetsLine } from './general/SnippetsLine'
import { TemplatesLine } from './general/TemplatesLine'
import { touch } from './pieces'

export default function GeneralPage() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const navigate = useNavigate()
  const { pathname } = useLocation()
  const trigger = useRef<HTMLButtonElement>(null)
  // The question has an address of its own: e-mails and other pages lead straight to it.
  const deleting =
    /\/general\/delete\/?$/.test(pathname) &&
    workspace.role === 'owner' &&
    workspace.kind !== 'personal'
  return (
    <SettingsPage page="ws.general">
      <Section title={t('wsGeneral.sections.workspace')}>
        <NameLine />
        <IconLine />
        <TimeZoneLine />
        <SnippetsLine />
      </Section>
      <Section title={t('wsGeneral.sections.pages')}>
        <WidthLine />
        <BottomLine id="ws.subpages" field="show_subpages" />
        <BottomLine id="ws.backlinks" field="show_backlinks" />
      </Section>
      <Advanced>
        <RowFieldsLine />
        <DifferentLine />
        <TemplatesLine />
        <ActionLine
          id="ws.delete"
          value={t('wsGeneral.delete.value')}
          action={
            <Button
              ref={trigger}
              size="sm"
              className={`text-danger-text ${touch}`}
              onClick={() => void navigate(settingsPaths.deleteWorkspace(workspace.slug))}
            >
              {t('wsGeneral.delete.action')}
            </Button>
          }
        />
      </Advanced>
      {deleting ? (
        <WorkspaceTrashDialog
          workspace={workspace}
          close={() => void navigate(settingsPaths.workspace(workspace.slug), { replace: true })}
          focusTrigger={() => trigger.current?.focus()}
        />
      ) : null}
    </SettingsPage>
  )
}
