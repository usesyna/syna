import { SearchX, X } from 'lucide-react'
import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { api, unwrap } from '@/api/client'
import { isGuest } from '@/features/guests/access'
import { globalKeys } from '../global/api'
import { useTranslation } from 'react-i18next'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useDebouncedValue } from '@/features/search/api'
import { LoadError } from '@/components/LoadError'
import { IconButton } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { SearchField } from '@/components/ui/Input'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { Skeleton } from '@/components/ui/Skeleton'
import { useConversations, useMessageSearch } from '../api'
import type { Message } from '../api'
import { MessageBody } from '../message/MessageBody'
import { AuthorName } from '../message/author'
import { conversationTitle } from '../names'
import type { PeopleDirectory } from '../people'
import { formatTime } from '../time'

type Scope = 'here' | 'all'

/** Words in this conversation or in all of them, with the message around each result. */
export function SearchPanel({
  anchor,
  title,
  people,
  onClose,
  onOpen,
}: {
  anchor: string
  title: string
  people: PeopleDirectory
  onClose: () => void
  onOpen: (message: Message) => void
}) {
  const { t, i18n } = useTranslation('conversations')
  const workspace = useCurrentWorkspace()
  const [query, setQuery] = useState('')
  const [scope, setScope] = useState<Scope>('here')
  const settled = useDebouncedValue(query.trim(), 200)
  const searched = useQuery({
    queryKey: [...globalKeys.all, 'search', anchor, settled],
    queryFn: ({ signal }) =>
      unwrap(
        api.GET('/api/v1/global-messages/conversations/{conversation_id}/search', {
          params: { path: { conversation_id: anchor }, query: { q: settled } },
          signal,
        }),
      ),
    enabled: scope === 'here' && Boolean(settled),
  })
  const acrossWorkspace = useMessageSearch(workspace.id, settled, null, scope === 'all')
  const results = scope === 'here' ? searched : acrossWorkspace
  const conversations = useConversations(workspace.id).data
  const nameOf = (id: string) => {
    const found = conversations?.find((item) => item.id === id)
    if (!found) return null
    const name = conversationTitle(found, people, t)
    return found.kind === 'channel' ? `#${name}` : name
  }

  return (
    <>
      <header className="flex h-(--topbar-height) shrink-0 items-center gap-2 border-b border-glass-divider pr-2 pl-4">
        <h2 className="mr-auto font-display text-lg font-semibold tracking-heading">
          {t('search.title')}
        </h2>
        <IconButton
          label={t('search.close')}
          icon={<X aria-hidden />}
          tooltip={false}
          onClick={onClose}
        />
      </header>
      <div className="grid gap-2 border-b border-glass-divider p-3">
        <SearchField
          autoFocus
          label={t('search.field')}
          placeholder={
            scope === 'here'
              ? t('search.placeholderHere', { name: title })
              : t('search.placeholderAll')
          }
          value={query}
          maxLength={200}
          onValueChange={setQuery}
        />
        {!isGuest(workspace) && (
          <SegmentedControl<Scope>
            label={t('search.scope')}
            value={scope}
            onValueChange={setScope}
            options={[
              { value: 'here', label: t('search.here') },
              { value: 'all', label: t('search.all') },
            ]}
          />
        )}
      </div>
      <div
        className="min-h-0 flex-1 overflow-y-auto"
        aria-live="polite"
        aria-busy={results.isFetching}
      >
        {!settled ? (
          <p className="px-4 py-6 text-sm text-fg-subtle">{t('search.hint')}</p>
        ) : results.isPending ? (
          <div className="grid gap-4 p-4">
            {[0, 1, 2].map((item) => (
              <div key={item} className="grid gap-2">
                <Skeleton className="w-32" />
                <Skeleton className="w-full" />
              </div>
            ))}
          </div>
        ) : results.isError ? (
          <LoadError error={results.error} onRetry={() => void results.refetch()} className="m-4" />
        ) : results.data.items.length === 0 ? (
          <EmptyState
            icon={SearchX}
            title={t('search.emptyTitle')}
            description={t('search.emptyBody')}
            className="py-10"
          />
        ) : (
          <ul className="divide-y divide-glass-divider">
            {results.data.items.map((message) => (
              <li key={message.id}>
                <button
                  type="button"
                  onClick={() => onOpen(message)}
                  className="block w-full cursor-pointer px-4 py-3 text-left transition-colors duration-(--duration-fast) hover:bg-glass-hover"
                >
                  <span className="flex items-baseline gap-2 text-xs text-fg-subtle">
                    <AuthorName message={message} className="text-fg" />
                    {scope === 'all' && nameOf(message.conversation_id) ? (
                      <span className="truncate">{nameOf(message.conversation_id)}</span>
                    ) : null}
                    <span className="ml-auto shrink-0 tabular-nums">
                      {new Intl.DateTimeFormat(i18n.language, { dateStyle: 'medium' }).format(
                        new Date(message.created_at),
                      )}{' '}
                      {formatTime(message.created_at, i18n.language)}
                    </span>
                  </span>
                  {message.body ? (
                    <MessageBody
                      body={message.body}
                      withheld={message.withheld}
                      me={people.me}
                      className="mt-1 line-clamp-4 text-sm"
                    />
                  ) : null}
                </button>
              </li>
            ))}
          </ul>
        )}
        {results.data?.has_more ? (
          <p className="px-4 py-3 text-xs text-fg-subtle">{t('search.more')}</p>
        ) : null}
      </div>
    </>
  )
}
