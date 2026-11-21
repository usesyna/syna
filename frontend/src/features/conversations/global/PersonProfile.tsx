import { Layers, X } from 'lucide-react'
import { HoverCard } from 'radix-ui'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Avatar } from '@/components/ui/Avatar'
import { Button, IconButton } from '@/components/ui/Button'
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
  const showProfile = () => {
    setOpen(false)
    onProfile(person)
  }
  return (
    <HoverCard.Root open={open} onOpenChange={setOpen} openDelay={200} closeDelay={150}>
      <HoverCard.Trigger asChild>
        <button type="button" className={className} onClick={showProfile}>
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

export function PersonProfile({
  person,
  onClose,
}: {
  person: ProfilePerson | null
  onClose: () => void
}) {
  const { t } = useTranslation('conversations')
  const common = useCommonWorkspaces(person?.id)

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
            <SharedWorkspaces workspaces={common.data} />
          </div>
        </>
      )}
    </DockedPanel>
  )
}
