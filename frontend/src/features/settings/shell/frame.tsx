import { Eye, FolderClosed, Lock, MessageCircle, ServerCog, UserRound, Users } from 'lucide-react'
import { createContext, useContext } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { errorMessage } from '@/api/errors'
import { isAdminRole, useMe, useWorkspaces } from '@/api/hooks'
import type { Project, Workspace } from '@/api/hooks'
import { Avatar } from '@/components/ui/Avatar'
import { Button } from '@/components/ui/Button'
import { useOpenDirect } from '@/features/conversations/api'
import { useMembers } from '@/features/people/api'
import type { Member } from '@/features/people/api'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { cn } from '@/lib/cn'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import type { Scope, SettingsPlace } from './registry'

/** What the page of Settings on screen is about, for the pages that render inside it. */
export interface SettingsFrameValue {
  place: SettingsPlace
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

const SCOPE_ICONS = { you: UserRound, workspace: Users, project: FolderClosed, server: ServerCog }
/** The colour of each scope, the same as the dot of the search. */
export const SCOPE_INK: Record<Scope, string> = {
  you: 'text-secondary-text',
  workspace: 'text-info-text',
  project: 'text-identity-3',
  server: 'text-warning-text',
}
export const SCOPE_DOT: Record<Scope, string> = {
  you: 'bg-secondary',
  workspace: 'bg-info',
  project: 'bg-identity-3',
  server: 'bg-warning',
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

function joinNames(names: string[], language: string): string {
  try {
    return new Intl.ListFormat(language, { type: 'conjunction' }).format(names)
  } catch {
    return names.join(', ')
  }
}

/** Who changes the settings of a workspace, in one sentence. */
export function useWorkspaceDeciders(workspace: Workspace): string {
  const { t, i18n } = useTranslation('settings')
  const me = useMe().data?.user.id
  const name = useWorkspaceLabel()(workspace)
  const members = useWorkspaceMembers(workspace).data
  if (workspace.kind === 'personal') return t('shell.scope.bySolo')
  if (isAdminRole(workspace.role)) return t('shell.scope.byYou', { name })
  const managers = managersOf(members, me)
  if (managers.length && managers.length <= 3) {
    return t('shell.scope.byNamed', {
      count: managers.length,
      names: joinNames(
        managers.map((member) => member.name),
        i18n.language,
      ),
      name,
    })
  }
  return t('shell.scope.byAdmins', { name })
}

interface ScopeLineProps {
  scope: Scope
  who: string
  by: string
}

/** Who a setting applies to and who changes it: one line under the lead of every page. */
export function ScopeLine({ scope, who, by }: ScopeLineProps) {
  const Icon = SCOPE_ICONS[scope]
  return (
    <p
      data-scope={scope}
      className="flex flex-wrap items-center gap-x-3 gap-y-1 rounded-md bg-subtle px-3 py-2 text-sm shadow-[inset_0_0_0_1px_var(--color-border)]"
    >
      <span className="inline-flex items-center gap-1.5 font-semibold text-fg">
        <Icon aria-hidden className={cn('size-4', SCOPE_INK[scope])} />
        {who}
      </span>
      <span className="text-fg-muted">{by}</span>
    </p>
  )
}

/** The scope line of a workspace's page. */
export function WorkspaceScopeLine({
  workspace,
  by,
}: {
  workspace: Workspace
  /** Replaces the usual sentence about who changes it. */
  by?: string
}) {
  const { t } = useTranslation('settings')
  const name = useWorkspaceLabel()(workspace)
  const deciders = useWorkspaceDeciders(workspace)
  const members = useWorkspaceMembers(workspace).data
  const count = members?.filter((member) => member.status === 'active').length
  const who =
    workspace.kind === 'personal'
      ? t('shell.scope.workspaceWhoSolo', { name })
      : count
        ? t('shell.scope.workspaceWhoCount', { count, name })
        : t('shell.scope.workspaceWho', { name })
  return <ScopeLine scope="workspace" who={who} by={by ?? deciders} />
}

/** The scope line of a project's settings. */
export function ProjectScopeLine({
  workspace,
  project,
  editable,
}: {
  workspace: Workspace
  project: Project
  editable: boolean
}) {
  const { t } = useTranslation('settings')
  const name = useWorkspaceLabel()(workspace)
  return (
    <ScopeLine
      scope="project"
      who={t('shell.scope.projectWho', { name: project.name })}
      by={t(editable ? 'shell.scope.projectByYou' : 'shell.scope.projectBy', { workspace: name })}
    />
  )
}

/** The line above a page's title: where the setting lives. */
export function Eyebrow({ scope, children }: { scope: Scope; children: ReactNode }) {
  const Icon = SCOPE_ICONS[scope]
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5 text-xs font-semibold text-fg-subtle">
      <Icon aria-hidden className="size-3.5" />
      <span className="min-w-0 truncate">{children}</span>
    </span>
  )
}

export function WorkspaceEyebrow({
  workspace,
  project,
}: {
  workspace: Workspace
  project?: Project
}) {
  const { t } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const name = useWorkspaceLabel()(workspace)
  return (
    <span className="inline-flex min-w-0 items-center gap-1.5 text-xs font-semibold text-fg-subtle">
      <Avatar name={name} icon={workspace.icon} size="xs" shape="square" decorative />
      <span className="min-w-0 truncate">
        {project
          ? t('shell.eyebrow.project', { workspace: name, project: project.name })
          : t('shell.eyebrow.workspace', { name, role: tCommon(`roles.${workspace.role}`) })}
      </span>
    </span>
  )
}

/**
 * Opens a direct conversation with the first owner or admin of the workspace who can be asked,
 * or an e-mail when the conversation cannot be opened. Nothing for a guest, who cannot list them.
 */
export function AskButton({
  workspace,
  invite = false,
}: {
  workspace: Workspace
  /** Asks to invite someone, from People. */
  invite?: boolean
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
  return (
    <Button
      variant="secondary"
      size="sm"
      loading={open.isPending}
      onClick={() =>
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
      }
    >
      <MessageCircle aria-hidden />
      {t(invite ? 'shell.locked.askInvite' : 'shell.locked.ask', { name: first })}
    </Button>
  )
}

/** The notice of a page the person can see but not change, with who decides and whom to ask. */
export function LockedNotice({
  title,
  readOnly = false,
  deciders,
  action,
}: {
  title: string
  readOnly?: boolean
  deciders?: string
  action?: ReactNode
}) {
  const Icon = readOnly ? Eye : Lock
  return (
    <div
      role="note"
      className="mt-3 flex gap-2.5 rounded-md bg-surface p-3 text-sm text-fg-muted shadow-[inset_0_0_0_1px_var(--color-border-strong)]"
    >
      <Icon aria-hidden className="mt-0.5 size-4 shrink-0 text-fg-subtle" />
      <div className="min-w-0">
        <b className="font-semibold text-fg">{title}</b> {deciders}
        {action ? <div className="mt-2 flex flex-wrap gap-2">{action}</div> : null}
      </div>
    </div>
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
