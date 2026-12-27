import { useQueries, useQueryClient } from '@tanstack/react-query'
import { CheckCheck } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { useToast } from '@/lib/toast'
import { skillKeys, skillReviewQuery } from './api'
import type { SkillSummary } from './api'
import { useSkillError } from './parts'

type Waiting = SkillSummary & { open_proposal: NonNullable<SkillSummary['open_proposal']> }

/** The skills of a project waiting for an approval, approved together. */
export function ApproveSkills({
  skills,
  href,
}: {
  skills: SkillSummary[]
  /** The review of one of them. */
  href: (skillId: string) => string
}) {
  const { t } = useTranslation('skills')
  const [open, setOpen] = useState(false)
  const waiting = skills.filter(
    (skill): skill is Waiting => skill.open_proposal?.state === 'in_review',
  )
  if (waiting.length === 0) return null
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <Button onClick={() => setOpen(true)}>
        <CheckCheck aria-hidden />
        {t('approveAll.action', { count: waiting.length })}
      </Button>
      <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-130 flex-col">
        {open ? <ApproveForm waiting={waiting} href={href} onClose={() => setOpen(false)} /> : null}
      </DialogContent>
    </Dialog>
  )
}

function ApproveForm({
  waiting: opened,
  href,
  onClose,
}: {
  waiting: Waiting[]
  href: (skillId: string) => string
  onClose: () => void
}) {
  const { t } = useTranslation('skills')
  const client = useQueryClient()
  const toast = useToast()
  const skillError = useSkillError()
  // What the person chooses among stays what they were shown, also while it is approved.
  const [waiting] = useState(opened)
  const [left, setLeft] = useState<string[]>([])
  const [pending, setPending] = useState(false)
  const [failed, setFailed] = useState<Record<string, string>>({})
  const [done, setDone] = useState<string[]>([])
  const reviews = useQueries({
    queries: waiting.map((skill) => skillReviewQuery(skill.open_proposal.id)),
  })
  const rows = waiting.map((skill, index) => {
    const review = reviews[index]!
    // Its authors sent another content since this was opened: it is not what was chosen here.
    const changed =
      review.data !== undefined &&
      review.data.version.content_hash !== skill.open_proposal.content_hash
    return { skill, review, changed }
  })
  const chosen = rows.filter(
    ({ skill, review, changed }) =>
      !left.includes(skill.id) && !done.includes(skill.id) && review.data?.can_approve && !changed,
  )
  const loading = reviews.some((review) => review.isPending)
  const broken = reviews.find((review) => review.isError)

  async function approve() {
    setPending(true)
    setFailed({})
    const errors: Record<string, string> = {}
    const approved: string[] = []
    // One at a time: each is its own decision, for the exact content that was read here.
    for (const { skill } of chosen) {
      const version = skill.open_proposal
      try {
        await unwrap(
          api.POST('/api/v1/skill-versions/{version_id}/approve', {
            params: { path: { version_id: version.id } },
            body: { content_hash: version.content_hash, note: '' },
          }),
        )
        approved.push(skill.id)
      } catch (error) {
        errors[skill.id] = skillError(error)
      }
    }
    setDone((before) => [...before, ...approved])
    setFailed(errors)
    setPending(false)
    if (approved.length > 0) {
      toast({
        title: t('approveAll.done', { count: approved.length }),
        description: t('review.approvedBody'),
      })
    }
    if (Object.keys(errors).length === 0) onClose()
    await client.invalidateQueries({ queryKey: skillKeys.all })
  }

  return (
    <>
      <DialogHeader title={t('approveAll.title')} />
      <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
        <DialogDescription>{t('approveAll.lead')}</DialogDescription>
        {broken ? <LoadError error={broken.error} onRetry={broken.refetch} /> : null}
        <ul className="divide-y divide-border border-y border-border">
          {rows.map(({ skill, review, changed }) => {
            const scripts = review.data?.files.filter(
              (file) => file.script && file.status !== 'removed',
            ).length
            const approved = done.includes(skill.id)
            return (
              <li key={skill.id} className="grid gap-0.5 py-2.5">
                <div className="flex items-center justify-between gap-3">
                  <Checkbox
                    label={review.data?.name ?? skill.name}
                    checked={approved || (!left.includes(skill.id) && !changed)}
                    disabled={
                      pending ||
                      approved ||
                      changed ||
                      (review.isSuccess && !review.data.can_approve)
                    }
                    onCheckedChange={(checked) =>
                      setLeft((before) =>
                        checked === true
                          ? before.filter((id) => id !== skill.id)
                          : [...before, skill.id],
                      )
                    }
                  />
                  <Link
                    to={href(skill.id)}
                    className="shrink-0 text-sm text-fg-muted underline underline-offset-4 hover:text-fg"
                  >
                    {t('approveAll.read')}
                  </Link>
                </div>
                <p className="pl-6 text-xs text-fg-subtle">
                  {approved
                    ? t('approveAll.approved')
                    : [
                        t('state.version', { number: skill.open_proposal.number }),
                        review.data
                          ? t('review.changed', { count: review.data.files.length })
                          : null,
                        scripts ? t('review.scriptCount', { count: scripts }) : null,
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                </p>
                {changed && !approved ? (
                  <p className="pl-6 text-xs text-warning-text">{t('approveAll.changed')}</p>
                ) : null}
                {failed[skill.id] ? (
                  <p role="alert" className="pl-6 text-xs text-danger-text">
                    {failed[skill.id]}
                  </p>
                ) : null}
              </li>
            )
          })}
        </ul>
        <p className="text-sm text-fg-muted">{t('approveAll.scripts')}</p>
      </DialogBody>
      <DialogFooter>
        <DialogClose asChild>
          <Button disabled={pending}>{t('approveAll.cancel')}</Button>
        </DialogClose>
        <Button
          variant="primary"
          loading={pending}
          disabled={loading || chosen.length === 0}
          onClick={() => void approve()}
        >
          {t('approveAll.confirm', { count: chosen.length })}
        </Button>
      </DialogFooter>
    </>
  )
}
