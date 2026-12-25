import { Eye, MessageCircle } from 'lucide-react'
import { createContext, useContext } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { isAdminRole, useMe, useWorkspaces } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { useOpenDirect } from '@/features/conversations/api'
import { useMembers } from '@/features/people/api'
import type { Member } from '@/features/people/api'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'

/** What the page of Settings on screen is about, for the pages that render inside it. */
export interface SettingsFrameValue {
  /** The line above the title: who, where. */
  eyebrow: ReactNode
  /** Under the lead: who it applies to, who changes it, and the read-only notice. */
  scope: ReactNode
}

export const SettingsFrameContext = createContext<SettingsFrameValue | null>(null)

/** The frame of the page of Settings on screen, or null outside Settings. */
export function useSettingsFrame(): SettingsFrameValue | null {
  return useContext(SettingsFrameContext)
}

/** The owners and admins of a workspace who can be asked, owners first, never the person. */
export function managersOf(members: Member[] | undefined, me: string | undefined): Member[] {
  return (members ?? [])
    .filter(
      (member) =>
        isAdminRole(member.role) &&
        member.status === 'active' &&
        member.account_active &&
        member.user_id !== me,
    )
    .sort((a, b) => Number(b.role === 'owner') - Number(a.role === 'owner'))
}

/** The members a member may list: not in a personal workspace, never for a guest. */
export function useWorkspaceMembers(workspace: Workspace | undefined) {
  const listable =
    Boolean(workspace) && workspace!.kind !== 'personal' && workspace!.role !== 'guest'
  return useMembers(workspace?.id ?? '', listable)
}

/**
 * Opens a direct conversation with the first owner or admin of the workspace who can be asked,
 * or an e-mail when the conversation cannot be opened. Nothing for a guest, who cannot list them.
 */
export function AskButton({
  workspace,
  invite = false,
  link = false,
}: {
  workspace: Workspace
  /** Asks to invite someone, from People. */
  invite?: boolean
  /** Inside a sentence. */
  link?: boolean
}) {
  const { t } = useTranslation('settings')
  const me = useMe().data?.user.id
  const navigate = useNavigate()
  const notify = useToast()
  const open = useOpenDirect(workspace.id)
  const members = useWorkspaceMembers(workspace).data
  const [admin] = managersOf(members, me)
  if (!admin || workspace.role === 'guest') return null
  const first = admin.name.split(' ')[0] || admin.name
  const ask = () =>
    open.mutate([admin.user_id], {
      onSuccess: (conversation) =>
        void navigate(paths.conversation(workspace.slug, conversation.id)),
      onError: (error) => {
        notify({
          tone: 'error',
          title: t('shell.locked.askFailed'),
          description: errorMessage(error),
        })
        window.location.href = `mailto:${admin.email}`
      },
    })
  const text = t(invite ? 'shell.locked.askInvite' : 'shell.locked.ask', { name: first })
  if (link) {
    return (
      <button
        type="button"
        disabled={open.isPending}
        onClick={ask}
        className="cursor-pointer rounded-xs font-semibold text-secondary-text underline-offset-3 hover:underline"
      >
        {text}
      </button>
    )
  }
  return (
    <Button variant="secondary" size="sm" loading={open.isPending} onClick={ask}>
      <MessageCircle aria-hidden />
      {text}
    </Button>
  )
}

export function ReadOnlyBadge() {
  const { t } = useTranslation('settings')
  return (
    <span className="inline-flex shrink-0 items-center gap-1.5 text-sm font-medium text-fg-subtle">
      <Eye aria-hidden className="size-4" />
      {t('shell.readOnly')}
    </span>
  )
}

/** The workspaces of the person, as Settings names them. */
export function useNamedWorkspaces(): { workspace: Workspace; name: string }[] {
  const label = useWorkspaceLabel()
  return useWorkspaces().map((workspace) => ({ workspace, name: label(workspace) }))
}
