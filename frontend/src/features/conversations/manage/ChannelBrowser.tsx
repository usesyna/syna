import { Compass, Hash, Lock } from 'lucide-react'
import { useMemo, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { useLevels, useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { LoadError } from '@/components/LoadError'
import { LevelTag } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import { Dialog, DialogBody, DialogContent, DialogHeader } from '@/components/ui/Dialog'
import { EmptyState } from '@/components/ui/EmptyState'
import { SearchField, Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { api, unwrap } from '@/api/client'
import { useQueryClient } from '@tanstack/react-query'
import { conversationKeys, storeConversation, useBrowseChannels } from '../api'
import type { Conversation } from '../api'
import { openDialog } from './dialogs'

/** The channels of the projects the person can reach: preview one, or join it. */
export function ChannelBrowser({
  workspace,
  onClose,
}: {
  workspace: Workspace
  onClose: () => void
}) {
  const { t } = useTranslation('conversations')
  const navigate = useNavigate()
  const notify = useToast()
  const queryClient = useQueryClient()
  const channels = useBrowseChannels(workspace.id)
  const projects = useProjects(workspace.id).data ?? []
  const levels = useLevels(workspace.id).data ?? []
  const [query, setQuery] = useState('')
  const [project, setProject] = useState('')
  const [joining, setJoining] = useState<string | null>(null)

  const shown = useMemo(() => {
    const text = query.trim().toLowerCase()
    return (channels.data ?? []).filter(
      (channel) =>
        !channel.archived_at &&
        (!project || channel.project_id === project) &&
        (!text ||
          channel.name?.toLowerCase().includes(text) ||
          channel.topic.toLowerCase().includes(text)),
    )
  }, [channels.data, query, project])

  function go(channel: Conversation) {
    onClose()
    void navigate(paths.conversation(workspace.slug, channel.id))
  }

  function join(channel: Conversation) {
    setJoining(channel.id)
    unwrap(
      api.POST('/api/v1/conversations/{conversation_id}/join', {
        params: { path: { conversation_id: channel.id } },
      }),
    )
      .then((joined) => {
        storeConversation(queryClient, joined)
        void queryClient.invalidateQueries({ queryKey: conversationKeys.browse(workspace.id) })
        notify({ title: t('view.joined', { name: channel.name }) })
        go(joined)
      })
      .catch((error: unknown) =>
        notify({ tone: 'error', title: t('view.joinFailed'), description: errorMessage(error) }),
      )
      .finally(() => setJoining(null))
  }

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="flex max-h-[min(40rem,calc(var(--screen)-2rem))] w-140 flex-col">
        <DialogHeader title={t('browse.title')} />
        <DialogBody className="flex min-h-0 flex-1 flex-col gap-3">
          <p className="text-sm text-fg-muted">{t('browse.lead')}</p>
          <div className="flex flex-wrap gap-2">
            <SearchField
              autoFocus
              className="min-w-48 flex-1"
              label={t('browse.search')}
              placeholder={t('browse.search')}
              value={query}
              onValueChange={setQuery}
            />
            <Select
              aria-label={t('browse.project')}
              value={project}
              onChange={(event) => setProject(event.target.value)}
              className="w-44"
            >
              <option value="">{t('browse.allProjects')}</option>
              {projects.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </Select>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto">
            {channels.isPending ? (
              <div className="grid gap-3 py-2">
                <Skeleton className="h-12" />
                <Skeleton className="h-12" />
              </div>
            ) : channels.isError ? (
              <LoadError error={channels.error} onRetry={() => void channels.refetch()} />
            ) : shown.length === 0 ? (
              <EmptyState
                icon={Compass}
                title={query ? t('browse.noMatch') : t('browse.emptyTitle')}
                description={t('browse.emptyBody')}
                actions={
                  workspace.role !== 'viewer' ? (
                    <Button onClick={() => openDialog('channel')}>{t('sidebar.newChannel')}</Button>
                  ) : undefined
                }
              />
            ) : (
              <ul className="divide-y divide-glass-divider rounded-md border border-glass-divider">
                {shown.map((channel) => {
                  const level = levels.find((item) => item.rank === channel.level_rank)
                  const projectName = projects.find((item) => item.id === channel.project_id)?.name
                  return (
                    <li key={channel.id} className="flex items-center gap-3 px-3 py-2.5">
                      {channel.is_private ? (
                        <Lock aria-hidden className="size-4 shrink-0 text-fg-subtle" />
                      ) : (
                        <Hash aria-hidden className="size-4 shrink-0 text-fg-subtle" />
                      )}
                      <button
                        type="button"
                        onClick={() => go(channel)}
                        className="min-w-0 flex-1 cursor-pointer text-left leading-snug"
                      >
                        <span className="flex items-center gap-2">
                          <span className="truncate text-sm font-semibold">{channel.name}</span>
                          {level ? <LevelTag level={level} /> : null}
                        </span>
                        <span className="block truncate text-xs text-fg-subtle">
                          {[projectName, channel.topic].filter(Boolean).join(' · ')}
                        </span>
                      </button>
                      {channel.membership ? (
                        <span className="text-xs text-fg-subtle">{t('browse.member')}</span>
                      ) : (
                        <span className="flex gap-1.5">
                          <Button size="sm" variant="ghost" onClick={() => go(channel)}>
                            {t('browse.preview')}
                          </Button>
                          <Button
                            size="sm"
                            loading={joining === channel.id}
                            onClick={() => join(channel)}
                          >
                            {t('view.join')}
                          </Button>
                        </span>
                      )}
                    </li>
                  )
                })}
              </ul>
            )}
          </div>
          <p className="text-xs text-fg-subtle">{t('browse.access')}</p>
        </DialogBody>
      </DialogContent>
    </Dialog>
  )
}
