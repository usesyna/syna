import { Hourglass } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import { iconXs } from '@/components/ui/icon'
import { useNow } from '@/features/sources/parts'
import { formatDateTime } from '@/lib/format'
import { useToast } from '@/lib/toast'
import { RetentionForm } from './RetentionForm'
import { useConversationRetention, useSetRetention, useWorkspaceRetention } from './api'
import type { ConversationRetention } from './api'
import { periodText } from './words'

/** In the sentence of a conversation: whether its messages expire, and when. */
export function useRetentionText(conversationId: string): string | null {
  const { t, i18n } = useTranslation('retention')
  const now = useNow()
  const { data } = useConversationRetention(conversationId)
  if (!data || data.days === null) return null
  const period = periodText(t, data.days).toLowerCase()
  if (data.held) return t('here.held', { period })
  return data.starts_at && Date.parse(data.starts_at) > now
    ? t('here.soon', { period, date: formatDateTime(data.starts_at, i18n.language) })
    : t('here.expires', { period })
}

/** In the top bar of a conversation whose messages expire. */
export function RetentionChip({ conversationId }: { conversationId: string }) {
  const { t } = useTranslation('retention')
  const { data } = useConversationRetention(conversationId)
  if (!data || data.days === null || data.held) return null
  const period = periodText(t, data.days)
  return (
    <Badge
      icon={<Hourglass aria-hidden className={iconXs} />}
      title={t('here.chipLabel', { period: period.toLowerCase() })}
    >
      {period}
    </Badge>
  )
}

/**
 * In the details of a conversation: the rule for everybody, and how an admin changes the one
 * of a channel. Direct and group conversations follow the workspace.
 */
export function RetentionSection({
  conversationId,
  workspaceId,
  admin,
}: {
  conversationId: string
  workspaceId: string
  admin: boolean
}) {
  const { t, i18n } = useTranslation('retention')
  const [changing, setChanging] = useState(false)
  const text = useRetentionText(conversationId)
  const { data } = useConversationRetention(conversationId)
  if (!data || (data.days === null && !admin)) return null
  const kept = (['pinned', 'saved', 'used'] as const)
    .filter((what) => data[`keep_${what}`])
    .map((what) => t(`here.${what}`))
  return (
    <section className="grid gap-2 border-t border-glass-divider pt-4 text-sm">
      <div className="flex items-start justify-between gap-3">
        <div className="grid gap-1">
          <h3 className="font-semibold">{t('label')}</h3>
          <p className="text-fg-muted">{text ?? t('here.forever')}</p>
          {data.days !== null && kept.length ? (
            <p className="text-xs text-fg-subtle">
              {t('here.kept', { what: new Intl.ListFormat(i18n.language).format(kept) })}
            </p>
          ) : null}
        </div>
        {admin && !changing ? (
          <Button size="sm" onClick={() => setChanging(true)}>
            {t('here.change')}
          </Button>
        ) : null}
      </div>
      {changing ? (
        <Change
          conversationId={conversationId}
          workspaceId={workspaceId}
          now={data}
          onDone={() => setChanging(false)}
        />
      ) : null}
    </section>
  )
}

function Change({
  conversationId,
  workspaceId,
  now,
  onDone,
}: {
  conversationId: string
  workspaceId: string
  now: ConversationRetention
  onDone: () => void
}) {
  const { t } = useTranslation('retention')
  const notify = useToast()
  const target = { kind: 'conversation', id: conversationId } as const
  const workspace = useWorkspaceRetention(workspaceId)
  const set = useSetRetention(target)
  if (workspace.isError) return <FormAlert>{errorMessage(workspace.error)}</FormAlert>
  if (!workspace.data) return null
  return (
    <div className="grid gap-3">
      {set.isError ? <FormAlert>{errorMessage(set.error)}</FormAlert> : null}
      <RetentionForm
        target={target}
        now={now}
        follows={!now.own}
        workspace={workspace.data}
        saving={set.isPending}
        onSave={async (rule, confirm) => {
          try {
            await set.mutateAsync({ rule, confirm })
          } catch {
            return false
          }
          notify({ title: t('here.done') })
          onDone()
          return true
        }}
      />
    </div>
  )
}
