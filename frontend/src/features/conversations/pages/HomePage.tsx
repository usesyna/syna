import { Compass, Hash, MessageSquarePlus, MessagesSquare } from 'lucide-react'
import { useEffect, useMemo, useRef } from 'react'
import { useTranslation } from 'react-i18next'
import { Navigate, useNavigate, useSearchParams } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useProjects, useWorkspaces } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { ListLoading } from '@/components/ListLoading'
import { isGuest } from '@/features/guests/access'
import { Page } from '@/components/Page'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import {
  useCurrentWorkspace,
  useDestinationPicker,
  usePageTitle,
} from '@/features/shell/WorkspaceContext'
import { paths } from '@/lib/paths'
import { LAST_CONVERSATION } from '@/lib/layout'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { useToast } from '@/lib/toast'
import { useAccountConversations, useConversations, useOpenDirect } from '../api'
import { openDialog } from '../manage/dialogs'
import { usePeopleDirectory } from '../people'
import { lastConversation } from '../recent'
import { ConversationRows } from './ConversationRows'

/**
 * /w/:workspace/c: on a wide screen, back to the conversation open last; on a
 * phone, the list of conversations; the first time, what conversations are for.
 */
export function HomePage() {
  const { t } = useTranslation('conversations')
  const { t: sidebar } = useTranslation('sidebar')
  const pick = useDestinationPicker()
  const workspace = useCurrentWorkspace()
  const people = usePeopleDirectory()
  const navigate = useNavigate()
  const notify = useToast()
  const [search] = useSearchParams()
  const all = search.get('scope') === 'all'
  const title = all ? sidebar('allMessages') : t('nav.title')
  const wide = useMediaQuery(LAST_CONVERSATION)
  const workspaces = useWorkspaces()
  const scoped = useConversations(all ? undefined : workspace.id)
  const account = useAccountConversations(all ? workspaces.map(({ id }) => id) : [])
  const conversations = all ? account : scoped
  const projects = useProjects(workspace.id).data
  const openDirect = useOpenDirect(workspace.id)
  const asked = useRef(false)
  usePageTitle(title)

  // The palette asked to write to someone without a conversation yet.
  const withUser = search.get('with')
  useEffect(() => {
    if (!withUser || asked.current) return
    asked.current = true
    openDirect.mutate([withUser], {
      onSuccess: (conversation) =>
        void navigate(paths.conversation(workspace.slug, conversation.id), { replace: true }),
      onError: (error) =>
        notify({ tone: 'error', title: t('direct.failed'), description: errorMessage(error) }),
    })
  }, [withUser, openDirect, navigate, notify, t, workspace.slug])

  const live = useMemo(
    () =>
      (conversations.data ?? [])
        .filter((item) => !item.archived_at)
        .sort((a, b) =>
          (b.last_message_at ?? b.created_at).localeCompare(a.last_message_at ?? a.created_at),
        ),
    [conversations.data],
  )

  if (withUser) return null
  if (conversations.isPending) {
    return (
      <Page title={title}>
        <ListLoading rows={5} />
      </Page>
    )
  }
  if (conversations.isError) {
    return (
      <Page title={title}>
        <LoadError error={conversations.error} onRetry={() => void conversations.refetch()} />
      </Page>
    )
  }

  const last = lastConversation(workspace.id)
  // Back to a conversation of this workspace: one of another would leave it.
  if (
    !all &&
    !search.has('list') &&
    wide &&
    last &&
    live.some((item) => item.id === last && item.workspace_id === workspace.id)
  ) {
    return <Navigate to={paths.conversation(workspace.slug, last)} replace />
  }

  const guest = isGuest(workspace)
  const canCreate = workspace.role !== 'viewer' && !guest
  const actions = (
    <>
      {canCreate ? (
        <Button variant="primary" onClick={() => (pick ? pick('channel') : openDialog('channel'))}>
          <Hash aria-hidden className="size-4" />
          {t('sidebar.newChannel')}
        </Button>
      ) : null}
      <Button onClick={() => openDialog('direct')}>
        <MessageSquarePlus aria-hidden className="size-4" />
        {t('sidebar.newMessage')}
      </Button>
      {guest ? null : (
        <Button variant="ghost" onClick={() => openDialog('browse')}>
          <Compass aria-hidden className="size-4" />
          {t('sidebar.browse')}
        </Button>
      )}
    </>
  )

  if (live.length === 0) {
    return (
      <div className="grid h-full place-items-center p-6">
        <EmptyState
          icon={MessagesSquare}
          titleAs="h2"
          title={t('firstRun.title')}
          description={
            <>
              {t('firstRun.body')} <span className="text-fg-subtle">{t('firstRun.audience')}</span>
            </>
          }
          actions={actions}
          className="max-w-120"
        />
      </div>
    )
  }

  return (
    <Page title={title} actions={actions}>
      <ConversationRows
        conversations={live}
        people={people}
        projectName={(id) => projects?.find((project) => project.id === id)?.name}
      />
    </Page>
  )
}
