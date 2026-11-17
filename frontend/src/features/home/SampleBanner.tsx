import { Users } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { personalWorkspace, useWorkspaces } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { Badge } from '@/components/ui/Badge'
import { Button } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { Skeleton } from '@/components/ui/Skeleton'
import { useMembers } from '@/features/people/api'
import { paths } from '@/lib/paths'
import { useToast } from '@/lib/toast'
import { useRemoveSample } from './api'

/** The reserved domain of the demo accounts: they never receive mail. */
const DEMO_DOMAIN = '@demo.example'

/** A quiet reminder that nothing here is real, with the way out for the owner. */
export function SampleBanner({ workspace }: { workspace: Workspace }) {
  const { t } = useTranslation('home')
  const isOwner = workspace.role === 'owner'
  const [asking, setAsking] = useState(false)
  const [listing, setListing] = useState(false)
  const remove = useRemoveSample()
  const notify = useToast()
  const navigate = useNavigate()
  const workspaces = useWorkspaces()

  function confirm() {
    remove.mutate(workspace.id, {
      onSuccess: () => {
        setAsking(false)
        notify({ title: t('sample.removed') })
        const next =
          personalWorkspace(workspaces) ?? workspaces.find((item) => item.id !== workspace.id)
        void navigate(next ? paths.workspace(next.slug) : paths.root)
      },
    })
  }

  return (
    <section
      aria-labelledby="sample-banner"
      className="flex flex-wrap items-center gap-x-4 gap-y-3 rounded-lg border border-border bg-subtle px-4 py-3"
    >
      <div className="min-w-0 flex-1 basis-72">
        <h2 id="sample-banner" className="font-semibold">
          {t('sample.bannerTitle')}
        </h2>
        <p className="mt-0.5 text-sm text-fg-muted">
          {isOwner ? t('sample.bannerBody') : t('sample.bannerBodyMember')}
        </p>
      </div>
      <div className="flex flex-wrap gap-2">
        {isOwner || workspace.role === 'admin' ? (
          <Button size="sm" onClick={() => setListing(true)}>
            <Users aria-hidden />
            {t('sample.who')}
          </Button>
        ) : null}
        {isOwner ? (
          <Button size="sm" onClick={() => setAsking(true)}>
            {t('sample.remove')}
          </Button>
        ) : null}
      </div>

      <ConfirmDialog
        open={asking}
        onOpenChange={(open) => {
          setAsking(open)
          if (!open) remove.reset()
        }}
        title={t('sample.removeTitle')}
        confirmLabel={t('sample.removeConfirm')}
        destructive
        pending={remove.isPending}
        error={remove.error}
        onConfirm={confirm}
      >
        <p>{t('sample.removeBody')}</p>
        <p>{t('sample.removeSafe')}</p>
        {remove.isError ? <p className="text-fg-subtle">{t('sample.removeBusy')}</p> : null}
      </ConfirmDialog>
      <SampleMembers workspace={workspace} open={listing} onOpenChange={setListing} />
    </section>
  )
}

/** Who has an account in the sample: names and roles, nothing that lets anyone sign in. */
function SampleMembers({
  workspace,
  open,
  onOpenChange,
}: {
  workspace: Workspace
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation('home')
  const { t: tCommon } = useTranslation()
  const members = useMembers(workspace.id, open)
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-120">
        <DialogHeader title={t('sample.whoTitle')} />
        <DialogBody className="space-y-4">
          <DialogDescription>{t('sample.whoLead')}</DialogDescription>
          {members.isPending ? (
            <div aria-busy className="grid gap-3">
              <Skeleton className="w-2/3" />
              <Skeleton className="w-1/2" />
            </div>
          ) : members.isError ? (
            <p role="alert" className="text-sm text-danger-text">
              {t('sample.whoFailed')}
            </p>
          ) : (
            <ul className="border-y border-border">
              {members.data.map((member) => (
                <li
                  key={member.user_id}
                  className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-border py-2.5 last:border-b-0"
                >
                  <span className="font-medium">{member.name}</span>
                  <Badge>
                    {member.role === 'guest' ? member.role : tCommon(`roles.${member.role}`)}
                  </Badge>
                  {member.email.endsWith(DEMO_DOMAIN) ? (
                    <Badge tone="info">{t('sample.demo')}</Badge>
                  ) : null}
                </li>
              ))}
            </ul>
          )}
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button variant="primary">{t('sample.close')}</Button>
          </DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
