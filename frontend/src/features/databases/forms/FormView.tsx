import { useQuery, useQueryClient } from '@tanstack/react-query'
import { LoadError } from '@/components/LoadError'
import { ListLoading } from '@/components/ListLoading'
import { serverOrigin } from '@/lib/server'
import { useDatabaseContext } from '../context'
import { useViewControls } from '../viewContext'
import {
  formKey,
  previewForm,
  publishForm,
  readFormSettings,
  revokeForm,
  saveForm,
  setFormAccepting,
} from './api'
import { FormBuilder } from './FormBuilder'
import { InternalForm } from './FormPages'

export function FormView() {
  const { database, canEdit } = useDatabaseContext()
  const { view } = useViewControls()
  return canEdit ? (
    <EditForm key={view.id} databaseId={database.id} viewId={view.id} />
  ) : (
    <div className="mx-auto max-w-(--measure) px-4 py-8 sm:px-0">
      <InternalForm key={view.id} viewId={view.id} />
    </div>
  )
}

function EditForm({ databaseId, viewId }: { databaseId: string; viewId: string }) {
  const { database, members, me } = useDatabaseContext()
  const queryClient = useQueryClient()
  const key = formKey(databaseId, viewId)
  const state = useQuery({ queryKey: key, queryFn: () => readFormSettings(databaseId, viewId) })
  if (state.isPending) return <ListLoading className="py-6" />
  if (state.isError) return <LoadError error={state.error} onRetry={state.refetch} />
  const people = members
    .filter(
      (member) => member.status === 'active' && member.account_active && member.role !== 'guest',
    )
    .map((member) => ({ id: member.user_id, name: member.name }))
  if (!people.some((person) => person.id === me.id)) people.unshift(me)
  return (
    <FormBuilder
      state={state.data}
      properties={database.properties}
      people={people}
      internalUrl={new URL(`/forms/${viewId}`, serverOrigin).href}
      save={async (settings) => {
        const updated = await saveForm(databaseId, viewId, settings)
        queryClient.setQueryData(key, updated)
        void queryClient.invalidateQueries({ queryKey: ['internal-form', viewId] })
        return updated
      }}
      setAccepting={async (enabled) => {
        const updated = await setFormAccepting(databaseId, viewId, enabled)
        queryClient.setQueryData(key, updated)
        void queryClient.invalidateQueries({ queryKey: ['internal-form', viewId] })
        return updated
      }}
      preview={() => previewForm(databaseId, viewId)}
      publish={async (digest) => {
        const updated = await publishForm(databaseId, viewId, digest)
        queryClient.setQueryData(key, updated)
        return updated
      }}
      revoke={async () => {
        await revokeForm(databaseId, viewId)
        queryClient.setQueryData(key, { ...state.data, public_url: null, public_active: false })
      }}
    />
  )
}
