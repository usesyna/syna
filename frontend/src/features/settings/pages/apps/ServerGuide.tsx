import { Suspense, useId } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useMe } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { settingsPaths } from '@/lib/paths'
import { BaseGuide, GuideEditor } from '../../AgentGuideParts'
import { useAgentGuide } from '../../AgentGuideSection'
import { Help } from '../../lines/controls'
import { touch } from '../pieces'

/** What every assistant reads before it starts: only to look at, who runs the server writes it. */
export function ServerGuide() {
  const { t } = useTranslation('settings')
  const titleId = useId()
  const admin = useMe().data?.user.is_instance_admin
  const guide = useAgentGuide({ kind: 'instance' })
  if (guide.isPending) return <ListLoading rows={3} />
  if (guide.isError) return <LoadError error={guide.error} onRetry={() => void guide.refetch()} />
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
      <span id={titleId} className="sr-only">
        {t('serverAgents.guide.label')}
      </span>
      {guide.data.markdown ? (
        <Suspense fallback={<ListLoading rows={3} />}>
          <GuideEditor content={guide.data.content} editable={false} labelledBy={titleId} />
        </Suspense>
      ) : (
        <Help>{t('agentGuide.empty')}</Help>
      )}
      <BaseGuide />
      {admin ? (
        <Button asChild size="sm" className={`justify-self-start ${touch}`}>
          <Link to={settingsPaths.server('agents', 'server.guide')}>{t('agentGuide.edit')}</Link>
        </Button>
      ) : null}
    </div>
  )
}
