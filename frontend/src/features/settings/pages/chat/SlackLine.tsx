import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { Button } from '@/components/ui/Button'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useSlackImports } from '@/features/slackImport/api'
import { slackPaths } from '@/features/slackImport/paths'
import { formatDate } from '@/lib/format'
import { ActionLine } from '../../lines/Line'
import { LineFailed, touch, useAccessTo } from '../pieces'

/** The history of Slack: the last import, and the page that makes one. */
export function SlackLine() {
  return useAccessTo('ws.slack') === 'edit' ? <Slack /> : null
}

function Slack() {
  const { t, i18n } = useTranslation(['settings', 'slackImport'])
  const workspace = useCurrentWorkspace()
  const imports = useSlackImports(workspace.id)
  if (imports.isError) return <LineFailed id="ws.slack" query={imports} />
  const last = imports.data?.[0]
  return (
    <ActionLine
      id="ws.slack"
      value={
        !imports.data
          ? undefined
          : last
            ? t('wsChat.slack.last', {
                state: t(`slackImport:state.${last.state}`),
                date: formatDate(last.created_at, i18n.language),
              })
            : t('wsChat.slack.none')
      }
      action={
        <Button asChild size="sm" className={touch}>
          <Link to={slackPaths.start(workspace.slug)}>
            {t(last ? 'wsChat.slack.open' : 'wsChat.slack.import')}
          </Link>
        </Button>
      }
    />
  )
}
