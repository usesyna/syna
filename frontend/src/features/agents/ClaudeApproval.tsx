import { useMutation } from '@tanstack/react-query'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Page } from '@/components/Page'
import { Button } from '@/components/ui/Button'
import { isCancelled, useConfirmed } from '@/features/account/confirmation'
import { paths } from '@/lib/paths'

export function ClaudeApproval({ request }: { request: string }) {
  const { t } = useTranslation('agents')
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

  return (
    <Page className="max-w-160" title={t('claude.approval.title')}>
      <div className="grid gap-4">
        {approval.isSuccess ? (
          <p role="status">{t('claude.approval.done')}</p>
        ) : challenge ? (
          <>
            <p className="text-fg-muted">{t('claude.approval.instructions')}</p>
            <p className="flex flex-wrap items-baseline gap-2">
              {t('claude.approval.code')}
              <code className="rounded-sm bg-subtle px-2 py-1 font-semibold">
                {challenge.slice(0, 12).toUpperCase()}
              </code>
            </p>
            {approval.error && !isCancelled(approval.error) ? (
              <FormAlert>{errorMessage(approval.error)}</FormAlert>
            ) : null}
            <Button
              variant="primary"
              className="justify-self-start"
              loading={approval.isPending}
              onClick={() => approval.mutate()}
            >
              {t('claude.approval.approve')}
            </Button>
          </>
        ) : (
          <FormAlert>{t('claude.approval.invalid')}</FormAlert>
        )}
        <Button variant="ghost" className="justify-self-start" asChild>
          <Link to={paths.tokens}>{t('claude.approval.back')}</Link>
        </Button>
      </div>
    </Page>
  )
}
