import { Navigate, Outlet, useLocation } from 'react-router'
import { personalWorkspace, useInstance, useMe } from '@/api/hooks'
import { RealtimeProvider } from '@/api/RealtimeProvider'
import { BootSkeleton } from '@/components/BootSkeleton'
import { LoadError } from '@/components/LoadError'
import { lastWorkspace, paths } from '@/lib/paths'

/** `/`: first-time setup, sign in, or the workspace used last. */
export function RootRedirect() {
  const instance = useInstance()
  const me = useMe()
  if (instance.isPending || me.isPending) return <BootSkeleton />
  if (instance.isError) return <LoadError error={instance.error} onRetry={instance.refetch} />
  if (instance.data.setup_required) return <Navigate to={paths.setup} replace />
  if (me.isError) return <LoadError error={me.error} onRetry={me.refetch} />
  if (!me.data) return <Navigate to={paths.login()} replace />
  const { workspaces } = me.data
  const target =
    workspaces.find((workspace) => workspace.slug === lastWorkspace()) ??
    personalWorkspace(workspaces) ??
    workspaces[0]
  return <Navigate to={target ? paths.workspace(target.slug) : paths.account} replace />
}

/** Signed-in area: sends anyone else to sign in, and back here afterwards. */
export function RequireSignIn() {
  const location = useLocation()
  const me = useMe()
  if (me.isPending) return <BootSkeleton />
  if (me.isError) return <LoadError error={me.error} onRetry={me.refetch} />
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
