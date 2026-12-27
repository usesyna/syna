import { Navigate, Outlet, useLocation } from 'react-router'
import { useInstance, useMe } from '@/api/hooks'
import { RealtimeProvider } from '@/api/RealtimeProvider'
import { BootSkeleton } from '@/components/BootSkeleton'
import { LoadError } from '@/components/LoadError'
import { SignedOutBeside } from '@/features/beside/SignedOutBeside'
import { landingWorkspace } from '@/features/shell/landing'
import { framed } from '@/lib/frame'
import { paths } from '@/lib/paths'

/** `/`: first-time setup, sign in, or the workspace to land in. */
export function RootRedirect() {
  const instance = useInstance()
  const me = useMe()
  const { key } = useLocation()
  if (instance.isPending || me.isPending) return <BootSkeleton />
  if (instance.isError) return <LoadError error={instance.error} onRetry={instance.refetch} />
  if (instance.data.setup_required) return <Navigate to={paths.setup} replace />
  if (me.isError) return <LoadError error={me.error} onRetry={me.refetch} />
  if (!me.data) return <Navigate to={paths.login()} replace />
  const { workspaces } = me.data
  const target = landingWorkspace(workspaces)
  // A link that leads here again stops a redirect still loading its page: then it starts anew.
  return <Navigate key={key} to={target ? paths.workspace(target.slug) : paths.account} replace />
}

/** Signed-in area: sends anyone else to sign in, and back here afterwards. */
export function RequireSignIn() {
  const location = useLocation()
  const me = useMe()
  if (me.isPending) return <BootSkeleton />
  if (me.isError) return <LoadError error={me.error} onRetry={me.refetch} />
  // The first half goes to sign in and takes this one with it.
  if (!me.data && framed) return <SignedOutBeside />
  if (!me.data) {
    const next = `${location.pathname}${location.search}${location.hash}`
    return <Navigate to={paths.login(next)} replace />
  }
  // The live stream belongs to the signed-in area: public pages never ask for a session.
  return (
    <RealtimeProvider>
      <Outlet />
    </RealtimeProvider>
  )
}
