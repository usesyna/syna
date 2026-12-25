import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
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
import { isCancelled, useConfirmed } from '@/features/account/confirmation'
import { AgentCapabilities } from './AgentCapabilities'
import { AgentLimits } from './AgentLimits'

/** The last step of connecting Claude Code: the terminal opens it with its request. */
export function ClaudeApproval({ request, onClose }: { request: string; onClose: () => void }) {
  const { t } = useTranslation('agents')
  const { t: settings } = useTranslation('settings')
  const confirmed = useConfirmed()
  const match = /^([A-Za-z0-9_-]{43})\.([a-f0-9]{64})$/.exec(request)
  const grant = match?.[1]
  const challenge = match?.[2]
  const approval = useMutation({
    mutationFn: () =>
      confirmed(async () =>
        unwrap(
          api.POST('/api/v1/mcp/claude-code/install/{grant}/approve', {
            params: { path: { grant: grant! } },
            body: { challenge: challenge! },
            redirect: 'error',
          }),
        ),
      ),
  })
  const asking = Boolean(challenge) && !approval.isSuccess

  return (
    <Dialog open onOpenChange={(open) => (open ? undefined : onClose())}>
      <DialogContent className="flex max-h-[calc(100dvh-2rem)] w-140 flex-col">
        <DialogHeader title={t('claude.approval.title')} />
        <DialogBody className="grid min-h-0 gap-4 space-y-0 overflow-y-auto">
          {approval.isSuccess ? (
            <DialogDescription role="status">{t('claude.approval.done')}</DialogDescription>
          ) : challenge ? (
            <>
              <DialogDescription>{t('claude.approval.instructions')}</DialogDescription>
              <p className="flex flex-wrap items-baseline gap-2 text-fg">
                {t('claude.approval.code')}
                <code className="rounded-sm bg-subtle px-2 py-1 font-semibold">
                  {challenge.slice(0, 12).toUpperCase()}
                </code>
              </p>
              <AgentCapabilities />
              <AgentLimits />
            </>
          ) : (
            <DialogDescription asChild>
              <div>
                <FormAlert>{t('claude.approval.invalid')}</FormAlert>
              </div>
            </DialogDescription>
          )}
          {approval.error && !isCancelled(approval.error) ? (
            <FormAlert>{errorMessage(approval.error)}</FormAlert>
          ) : null}
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button className="max-[760px]:h-11" variant={asking ? 'secondary' : 'primary'}>
              {settings(asking ? 'page.cancel' : 'page.close')}
            </Button>
          </DialogClose>
          {asking ? (
            <Button
              variant="primary"
              className="max-[760px]:h-11"
              loading={approval.isPending}
              onClick={() => approval.mutate()}
            >
              {t('claude.approval.approve')}
            </Button>
          ) : null}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
