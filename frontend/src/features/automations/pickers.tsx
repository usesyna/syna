import { FileText, X } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useProjects } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { FormField } from '@/components/ui/FormField'
import { iconSm, iconXs } from '@/components/ui/icon'
import { SearchField, Select } from '@/components/ui/Input'
import { Spinner } from '@/components/ui/Spinner'
import { useBrowseChannels, useConversation, useConversations } from '@/features/conversations/api'
import type { Conversation } from '@/features/conversations/api'
import { ItemIcon } from '@/features/memories/marks'
import { usePage } from '@/features/pages/api'
import { suggestionPlace, useDebouncedValue, useSuggestions } from '@/features/search/api'
import type { MemoryKind, Suggestion } from '@/features/search/api'
import { cn } from '@/lib/cn'

const TYPING_MS = 150

/** Finds by title what the reader can open; the choice shows as a chip that can be cleared. */
function TitlePicker({
  workspace,
  kinds,
  projectId,
  label,
  selected,
  onPick,
  onClear,
  clearLabel,
}: {
  workspace: Workspace
  kinds: MemoryKind[]
  projectId: string | null
  label: string
  selected: ReactNode | null
  onPick: (suggestion: Suggestion) => void
  onClear: () => void
  clearLabel: string
}) {
  const { t } = useTranslation('automations')
  const [query, setQuery] = useState('')
  const typed = useDebouncedValue(query, TYPING_MS)
  const results = useSuggestions({ q: typed, workspaceId: workspace.id, kinds, limit: 8 })
  const items = (results.data ?? []).filter((item) => !projectId || item.project_id === projectId)
  return (
    <div className="grid gap-1.5">
      {selected ? (
        <div className="flex min-h-(--control-md) items-center gap-2 rounded-sm border border-border bg-subtle px-2.5 text-sm">
          <span className="flex min-w-0 flex-1 items-center gap-2">{selected}</span>
          <button
            type="button"
            onClick={onClear}
            aria-label={clearLabel}
            className="grid size-5 shrink-0 cursor-pointer place-items-center rounded-xs text-fg-subtle hover:bg-muted hover:text-fg"
          >
            <X aria-hidden className={iconXs} />
          </button>
        </div>
      ) : (
        <>
          <SearchField label={label} placeholder={label} value={query} onValueChange={setQuery} />
          {query.trim() ? (
            <ul
              aria-label={t('pickers.results')}
              aria-busy={results.isFetching}
              className="grid max-h-52 overflow-y-auto rounded-sm border border-border"
            >
              {items.map((item) => (
                <li key={item.item_id}>
                  <button
                    type="button"
                    onClick={() => {
                      onPick(item)
                      setQuery('')
                    }}
                    className="flex w-full cursor-pointer items-center gap-2 px-2.5 py-1.5 text-left text-sm hover:bg-subtle focus-visible:bg-subtle"
                  >
                    <ItemIcon item={item} className={cn(iconSm, 'shrink-0')} />
                    <span className="min-w-0 flex-1 truncate">{item.title}</span>
                    {projectId ? null : (
                      <span className="max-w-[40%] shrink-0 truncate text-xs text-fg-subtle">
                        {suggestionPlace(item, workspace.id)}
                      </span>
                    )}
                  </button>
                </li>
              ))}
              {items.length === 0 ? (
                <li className="flex items-center gap-2 px-2.5 py-2 text-sm text-fg-subtle">
                  {results.isFetching ? <Spinner /> : null}
                  {results.isFetching ? t('pickers.searching') : t('pickers.nothing')}
                </li>
              ) : null}
            </ul>
          ) : null}
        </>
      )}
    </div>
  )
}

/** A page of the workspace, or "any page" when `anyLabel` is given and nothing is picked. */
export function PagePicker({
  workspace,
  projectId,
  value,
  onChange,
  anyLabel,
}: {
  workspace: Workspace
  projectId: string | null
  value: string | null
  onChange: (pageId: string | null) => void
  anyLabel?: string
}) {
  const { t } = useTranslation('automations')
  const { t: tPages } = useTranslation('pages')
  const page = usePage(value ?? undefined)
  const title = page.data
    ? page.data.title || tPages('untitled')
    : page.isError
      ? t('pickers.unavailable')
      : '…'
  return (
    <div className="grid gap-1.5">
      {anyLabel && !value ? <p className="text-sm text-fg-muted">{anyLabel}</p> : null}
      <TitlePicker
        workspace={workspace}
        kinds={['page']}
        projectId={projectId}
        label={t('pickers.findPage')}
        clearLabel={t('pickers.clear')}
        selected={
          value ? (
            <>
              <FileText aria-hidden className={cn(iconSm, 'shrink-0 text-fg-subtle')} />
              <span className="truncate">{title}</span>
            </>
          ) : null
        }
        onPick={(suggestion) => suggestion.page_id && onChange(suggestion.page_id)}
        onClear={() => onChange(null)}
      />
    </div>
  )
}

export interface PickedItem {
  id: string
  title: string
  kind: MemoryKind
  source_type: string
}

/** A memory item, found by title. */
export function ItemPicker({
  workspace,
  projectId,
  value,
  onChange,
}: {
  workspace: Workspace
  projectId: string | null
  value: PickedItem | null
  onChange: (item: PickedItem | null) => void
}) {
  const { t } = useTranslation('automations')
  return (
    <TitlePicker
      workspace={workspace}
      kinds={['source', 'fact', 'page']}
      projectId={projectId}
      label={t('pickers.findItem')}
      clearLabel={t('pickers.clear')}
      selected={
        value ? (
          <>
            <ItemIcon item={value} className={cn(iconSm, 'shrink-0')} />
            <span className="truncate">{value.title}</span>
          </>
        ) : null
      }
      onPick={(suggestion) =>
        onChange({
          id: suggestion.item_id,
          title: suggestion.title,
          kind: suggestion.kind,
          source_type: suggestion.source_type,
        })
      }
      onClear={() => onChange(null)}
    />
  )
}

/**
 * The open channels a rule of this scope may post in, as the person sees them: the ones
 * they joined and the public ones, of the rule's project when it has one. Whether every
 * reader of the channel may read what the rule posts is checked by the server on saving.
 */
export function usePostableChannels(workspace: Workspace, projectId: string | null) {
  const joined = useConversations(workspace.id)
  const browsed = useBrowseChannels(workspace.id)
  const byId = new Map<string, Conversation>()
  for (const channel of [...(joined.data ?? []), ...(browsed.data ?? [])]) {
    if (channel.kind !== 'channel' || channel.archived_at) continue
    if (projectId && channel.project_id !== projectId) continue
    byId.set(channel.id, channel)
  }
  const channels = [...byId.values()].sort((a, b) => (a.name ?? '').localeCompare(b.name ?? ''))
  return { channels, isLoading: joined.isLoading || browsed.isLoading }
}

/** A channel to post in, chosen from the ones of the rule's scope. */
export function ChannelPicker({
  workspace,
  projectId,
  value,
  onChange,
  label,
  help,
  optional = false,
}: {
  workspace: Workspace
  projectId: string | null
  value: string | null
  onChange: (conversationId: string | null) => void
  label: string
  help?: string
  /** Offer "no channel" as a choice. */
  optional?: boolean
}) {
  const { t } = useTranslation('automations')
  const { channels, isLoading } = usePostableChannels(workspace, projectId)
  const projects = useProjects(workspace.id).data ?? []
  const chosen = useConversation(value ?? undefined)
  const listed = channels.some((channel) => channel.id === value)
  const place = (channel: Conversation) =>
    projectId ? null : projects.find((project) => project.id === channel.project_id)?.name
  if (!isLoading && channels.length === 0 && !value) {
    return (
      <FormField label={label} help={help}>
        <p className="text-sm text-fg-subtle">{t('pickers.noChannels')}</p>
      </FormField>
    )
  }
  return (
    <FormField label={label} help={help}>
      <Select
        value={value ?? ''}
        onChange={(event) => onChange(event.target.value || null)}
        data-testid="rule-channel"
      >
        <option value="" disabled={!optional}>
          {optional ? t('pickers.noChannel') : t('pickers.chooseChannel')}
        </option>
        {value && !listed ? (
          <option value={value}>
            {chosen.data?.name ? `#${chosen.data.name}` : t('pickers.channelUnavailable')}
          </option>
        ) : null}
        {channels.map((channel) => {
          const project = place(channel)
          return (
            <option key={channel.id} value={channel.id}>
              {`#${channel.name ?? ''}${project ? ` · ${project}` : ''}`}
            </option>
          )
        })}
      </Select>
    </FormField>
  )
}
