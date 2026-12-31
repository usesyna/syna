import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Button } from '@/components/ui/Button'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useAtlassianImports } from '@/features/atlassianImport/api'
import { atlassianPaths } from '@/features/atlassianImport/paths'
import { formatDate } from '@/lib/format'
import { ActionLine } from '../../lines/Line'
import { LineFailed, touch, useAccessTo } from '../pieces'

/** A whole Confluence or Jira, from its backup: the last import, and the page that makes one. */
export function AtlassianLine() {
  return useAccessTo('ws.atlassian') === 'edit' ? <Atlassian /> : null
}

function Atlassian() {
  const { t, i18n } = useTranslation(['settings', 'atlassianImport'])
  const workspace = useCurrentWorkspace()
  const imports = useAtlassianImports(workspace.id)
  if (imports.isError) return <LineFailed id="ws.atlassian" query={imports} />
  const last = imports.data?.[0]
  return (
    <ActionLine
      id="ws.atlassian"
      value={
        !imports.data
          ? undefined
          : last
            ? t('wsChat.atlassian.last', {
                state: t(`atlassianImport:state.${last.state}`),
                date: formatDate(last.created_at, i18n.language),
              })
            : t('wsChat.atlassian.none')
      }
      action={
        <Button asChild size="sm" className={touch}>
          <Link to={atlassianPaths.start(workspace.slug)}>
            {t(last ? 'wsChat.atlassian.open' : 'wsChat.atlassian.import')}
          </Link>
        </Button>
      }
    />
  )
}
