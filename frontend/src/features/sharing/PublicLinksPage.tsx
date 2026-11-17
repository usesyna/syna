import { CircleSlash, Globe } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { hasCapability, useInstance, useLevels, useProjects } from '@/api/hooks'
import { ChoiceList } from '@/components/ChoiceList'
import { ConfirmDialog } from '@/components/ConfirmDialog'
import { FormAlert } from '@/components/FormAlert'
import { LevelTag } from '@/components/LevelTag'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { Button } from '@/components/ui/Button'
import { Callout } from '@/components/ui/Callout'
import { Switch } from '@/components/ui/Checkbox'
import { EmptyState } from '@/components/ui/EmptyState'
import { iconSm } from '@/components/ui/icon'
import { pagePaths } from '@/features/pages/paths'
import { fullDate, shortDate, timeAgo } from '@/features/pages/time'
import { useWorkspaceSettings } from '@/features/settings/api'
import { SettingsPage } from '@/features/settings/SettingsPage'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { cn } from '@/lib/cn'
import { useToast } from '@/lib/toast'
import {
  useRevokeWorkspacePublicLink,
  useUpdateSharingSettings,
  useWorkspacePublicLinks,
} from './api'
import type { PublicLinksMode, WorkspacePublicLink } from './api'

/** Settings › Sharing: who may publish pages, and every public link of the workspace. */
export function PublicLinksPage() {
  const { t } = useTranslation('sharing')
  return (
    <SettingsPage title={t('admin.title')} lead={t('admin.lead')}>
      <div className="grid gap-12">
        <SharingSettings />
        <LinkList />
      </div>
    </SettingsPage>
  )
}

function SharingSettings() {
  const { t } = useTranslation('sharing')
  const workspace = useCurrentWorkspace()
  const notify = useToast()
  const instance = useInstance()
  const settings = useWorkspaceSettings(workspace.id)
  const links = useWorkspacePublicLinks(workspace.id)
  const update = useUpdateSharingSettings(workspace.id)
  const [confirmOff, setConfirmOff] = useState(false)
  const offOnInstance = instance.data !== undefined && !hasCapability(instance.data, 'public_links')
  const live = links.data?.filter((link) => link.status === 'active').length ?? 0

  function choose(mode: PublicLinksMode) {
    if (mode === 'off' && live > 0) {
      setConfirmOff(true)
      return
    }
    save(mode)
  }

  function save(mode: PublicLinksMode) {
    update.mutate(
      { public_links: mode },
      {
        onSuccess: () => {
          setConfirmOff(false)
          notify({ title: t(`admin.saved.${mode}`) })
        },
      },
    )
  }

  if (settings.isPending) return <ListLoading rows={3} />
  if (settings.isError) return <LoadError error={settings.error} onRetry={settings.refetch} />

  return (
    <section aria-labelledby="sharing-who" className="grid max-w-140 gap-5">
      <h2 id="sharing-who" className="sr-only">
        {t('admin.who')}
      </h2>
      {offOnInstance ? <Callout tone="warning">{t('admin.instanceOff')}</Callout> : null}
      {update.isError ? <FormAlert>{errorMessage(update.error)}</FormAlert> : null}
      <ChoiceList<PublicLinksMode>
        legend={t('admin.who')}
        help={t('admin.whoHelp')}
        value={settings.data.public_links}
        onValueChange={choose}
        choices={(['off', 'admins', 'editors'] as const).map((mode) => ({
          value: mode,
          label: t(`admin.modes.${mode}`),
          description: t(`admin.modes.${mode}Help`),
        }))}
      />
      <Switch
        checked={settings.data.public_links_show_workspace}
        onCheckedChange={(checked) =>
          update.mutate(
            { public_links_show_workspace: checked },
            { onSuccess: () => notify({ title: t('admin.nameSaved') }) },
          )
        }
        label={
          <span className="grid leading-snug">
            <span className="font-medium text-fg">{t('admin.showName')}</span>
            <span className="text-sm text-fg-subtle">
              {t('admin.showNameHelp', { name: workspace.name })}
            </span>
          </span>
        }
        className="items-start [&>button]:mt-0.5"
      />
      <ConfirmDialog
        open={confirmOff}
        onOpenChange={setConfirmOff}
        title={t('admin.offTitle')}
        confirmLabel={t('admin.offConfirm')}
        destructive
        pending={update.isPending}
        onConfirm={() => save('off')}
      >
        <p>{t('admin.offBody', { count: live })}</p>
      </ConfirmDialog>
    </section>
  )
}

function LinkList() {
  const { t } = useTranslation('sharing')
  const workspace = useCurrentWorkspace()
  const links = useWorkspacePublicLinks(workspace.id)
  const [stopping, setStopping] = useState<WorkspacePublicLink | null>(null)
  const revoke = useRevokeWorkspacePublicLink(workspace.id)
  const notify = useToast()

  return (
    <section aria-labelledby="sharing-links" className="grid gap-3">
      <div>
        <h2 id="sharing-links" className="font-display text-xl font-semibold tracking-heading">
          {t('admin.links')}
        </h2>
        <p className="mt-1 text-sm text-fg-subtle">{t('admin.scopeNote')}</p>
      </div>
      {links.isPending ? (
        <ListLoading rows={3} />
      ) : links.isError ? (
        <LoadError error={links.error} onRetry={links.refetch} />
      ) : links.data.length === 0 ? (
        <EmptyState icon={Globe} title={t('admin.empty')} description={t('admin.emptyHint')} />
      ) : (
        <ul className="border-y border-border">
          {links.data.map((link) => (
            <LinkRow key={link.id} link={link} onStop={() => setStopping(link)} />
          ))}
        </ul>
      )}
      <ConfirmDialog
        open={stopping !== null}
        onOpenChange={(open) => {
          if (!open) setStopping(null)
        }}
        title={t('stop.title')}
        confirmLabel={t('stop.confirm')}
        destructive
        pending={revoke.isPending}
        error={revoke.error}
        onConfirm={() =>
          stopping &&
          revoke.mutate(stopping.id, {
            onSuccess: () => {
              setStopping(null)
              notify({ title: t('manage.stopped') })
            },
          })
        }
      >
        <p>{t('stop.body')}</p>
      </ConfirmDialog>
    </section>
  )
}

function LinkRow({ link, onStop }: { link: WorkspacePublicLink; onStop: () => void }) {
  const { t, i18n } = useTranslation('sharing')
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id).data
  const levels = useLevels(workspace.id).data
  const level = levels?.find((item) => item.rank === link.level_rank)
  const slug = projects?.find((project) => project.id === link.project_id)?.slug
  const title = link.page_title === null ? t('admin.hiddenPage') : link.page_title || t('untitled')
  const meta = [
    link.created_by
      ? t('admin.sharedBy', {
          name: link.created_by.name,
          date: shortDate(link.created_at, i18n.language),
        })
      : t('admin.sharedOn', { date: shortDate(link.created_at, i18n.language) }),
    link.expires_at
      ? t('admin.expires', { date: shortDate(link.expires_at, i18n.language) })
      : t('admin.noExpiry'),
    link.last_viewed_at
      ? t('admin.viewed', {
          count: link.view_count,
          time: timeAgo(link.last_viewed_at, i18n.language),
        })
      : t('admin.notViewed'),
  ]

  return (
    <li className="flex flex-wrap items-start gap-x-4 gap-y-2 border-b border-border py-3.5 last:border-b-0">
      <div className="min-w-0 flex-1 basis-72">
        <div className="flex flex-wrap items-center gap-2">
          {link.page_title !== null && slug ? (
            <Link
              to={pagePaths.page(workspace.slug, slug, link.page_id)}
              className="font-semibold text-fg hover:underline"
            >
              {title}
            </Link>
          ) : (
            <span className={cn('font-semibold', link.page_title === null && 'text-fg-subtle')}>
              {title}
            </span>
          )}
          {level ? <LevelTag level={level} /> : null}
          <span
            className={cn(
              'inline-flex items-center gap-1.5 text-xs font-medium',
              link.status === 'active' ? 'text-success-text' : 'text-warning-text',
            )}
          >
            <span
              aria-hidden
              className={cn(
                'size-1.5 rounded-full',
                link.status === 'active' ? 'bg-success' : 'bg-warning',
              )}
            />
            {t(`admin.status.${link.status}`)}
            {link.include_subpages ? ` · ${t('admin.withSubpages')}` : ''}
          </span>
        </div>
        <p
          className="mt-1 text-sm text-fg-subtle"
          title={link.last_viewed_at ? fullDate(link.last_viewed_at, i18n.language) : undefined}
        >
          {meta.join(' · ')}
        </p>
      </div>
      <Button size="sm" onClick={onStop} className="text-danger-text">
        <CircleSlash aria-hidden className={iconSm} />
        {t('manage.stop')}
      </Button>
    </li>
  )
}
