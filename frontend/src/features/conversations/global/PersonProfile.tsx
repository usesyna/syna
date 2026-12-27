import { Ban, Flag, Layers, X } from 'lucide-react'
import { HoverCard } from 'radix-ui'
import { useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Avatar } from '@/components/ui/Avatar'
import { Button, IconButton } from '@/components/ui/Button'
import { useIsBlocked } from '@/features/blocks/api'
import { BlockDialog, useUnblock } from '@/features/blocks/Blocking'
import { ReportDialog } from '@/features/reports/ReportDialog'
import { DockedPanel } from '@/features/shell/DockedPanel'
import { useCommonWorkspaces } from './api'
import type { CommonWorkspace } from './api'

export type ProfilePerson = { id: string; name: string }

function SharedWorkspaces({ workspaces }: { workspaces?: CommonWorkspace[] }) {
  const { t } = useTranslation('conversations')
  return (
    <div className="grid gap-2">
      <h3 className="text-xs font-semibold text-fg-muted">{t('global.sharedSpaces')}</h3>
      {workspaces?.length ? (
        <ul className="grid gap-2">
          {workspaces.map((space) => (
            <li key={space.id} className="flex items-center gap-2 text-sm">
              <Layers aria-hidden className="size-4 shrink-0 text-fg-subtle" />
              <span className="min-w-0 flex-1 truncate">{space.name}</span>
              <span className="text-xs text-fg-muted">{t(`global.roles.${space.role}`)}</span>
            </li>
          ))}
        </ul>
      ) : workspaces ? (
        <p className="text-sm text-fg-muted">{t('global.noCommon')}</p>
      ) : null}
    </div>
  )
}

export function PersonProfileTrigger({
  person,
  children,
  onProfile,
  className,
}: {
  person: ProfilePerson
  children: ReactNode
  onProfile: (person: ProfilePerson) => void
  className?: string
}) {
  const { t } = useTranslation('conversations')
  const [open, setOpen] = useState(false)
  const common = useCommonWorkspaces(person.id, open)
  // The hover that ends in a click would open the card over the profile a moment later.
  const chosen = useRef(false)
  const showProfile = () => {
    chosen.current = true
    setOpen(false)
    onProfile(person)
  }
  return (
    <HoverCard.Root
      open={open}
      onOpenChange={(next) => setOpen(next && !chosen.current)}
      openDelay={200}
      closeDelay={150}
    >
      <HoverCard.Trigger asChild>
        <button
          type="button"
          className={className}
          onClick={showProfile}
          onPointerEnter={() => {
            chosen.current = false
          }}
        >
          {children}
        </button>
      </HoverCard.Trigger>
      <HoverCard.Portal>
        <HoverCard.Content
          sideOffset={6}
          className="glass z-(--z-float) grid w-72 gap-3 rounded-lg p-3 text-fg shadow-pop"
        >
          <div className="flex items-center gap-2">
            <Avatar name={person.name} userId={person.id} decorative />
            <strong className="min-w-0 truncate text-sm">{person.name}</strong>
          </div>
          <SharedWorkspaces workspaces={common.data} />
          <Button size="sm" className="justify-self-start" onClick={showProfile}>
            {t('global.profile')}
          </Button>
        </HoverCard.Content>
      </HoverCard.Portal>
    </HoverCard.Root>
  )
}

/** Of somebody one still meets: reporting them, and blocking or unblocking them. */
function PersonActions({ person, workspaceId }: { person: ProfilePerson; workspaceId: string }) {
  const { t } = useTranslation('blocks')
  const { t: tReports } = useTranslation('reports')
  const blocked = useIsBlocked()(person.id)
  const { unblock, isPending } = useUnblock()
  const [asking, setAsking] = useState<'block' | 'report' | null>(null)
  return (
    <div className="grid gap-3 border-t border-border pt-4">
      {blocked ? (
        <p className="text-sm text-fg-muted">
          {t('youBlocked', { name: person.name })} {t('effect')}
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2">
        <Button
          loading={isPending}
          onClick={() => (blocked ? unblock(person) : setAsking('block'))}
        >
          <Ban aria-hidden />
          {t(blocked ? 'unblock' : 'block')}
        </Button>
        <Button onClick={() => setAsking('report')}>
          <Flag aria-hidden />
          {tReports('report')}
        </Button>
      </div>
      {asking === 'block' ? <BlockDialog person={person} onClose={() => setAsking(null)} /> : null}
      {asking === 'report' ? (
        <ReportDialog
          target={{ kind: 'person', id: person.id, workspaceId }}
          name={person.name}
          onClose={() => setAsking(null)}
        />
      ) : null}
    </div>
  )
}

export function PersonProfile({
  person,
  workspaceId,
  onClose,
}: {
  person: ProfilePerson | null
  /** Of the conversation: who manages it is told, when the person is in it too. */
  workspaceId: string
  onClose: () => void
}) {
  const { t } = useTranslation('conversations')
  const common = useCommonWorkspaces(person?.id).data
  const met = common?.find((space) => space.id === workspaceId) ?? common?.[0]

  return (
    <DockedPanel
      label={t('global.profile')}
      open={Boolean(person)}
      onOpenChange={(open) => {
        if (!open) onClose()
      }}
    >
      {person && (
        <>
          <header className="flex h-(--topbar-height) shrink-0 items-center justify-between border-b border-glass-divider px-3">
            <h2 className="font-display text-lg font-semibold">{t('global.profile')}</h2>
            <IconButton label={t('thread.close')} icon={<X />} onClick={onClose} />
          </header>
          <div className="grid gap-4 p-4">
            <div className="flex items-center gap-3">
              <Avatar name={person.name} userId={person.id} size="lg" decorative />
              <strong className="text-lg">{person.name}</strong>
            </div>
            <SharedWorkspaces workspaces={common} />
            {met ? <PersonActions key={person.id} person={person} workspaceId={met.id} /> : null}
          </div>
        </>
      )}
    </DockedPanel>
  )
}
