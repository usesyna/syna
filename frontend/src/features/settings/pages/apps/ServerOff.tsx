import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useMe } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { settingsPaths } from '@/lib/paths'
import { touch } from '../pieces'

/** For who runs the server: the way to turn the connection for assistants on again. */
export function GoToServer() {
  const { t } = useTranslation('settings')
  if (!useMe().data?.user.is_instance_admin) return null
  return (
    <Button asChild className={touch}>
      <Link to={settingsPaths.server('agents', 'server.mcp')}>{t('youApps.connect.goServer')}</Link>
    </Button>
  )
}

/** In place of the steps, while no assistant can connect to the server. */
export function ServerOff() {
  const { t } = useTranslation('settings')
  return (
    <div className="grid justify-items-start gap-3">
      <p className="text-fg">{t('youApps.connect.off')}</p>
      <GoToServer />
    </div>
  )
}
