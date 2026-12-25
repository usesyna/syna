import { Globe } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { useLevels, useProjects } from '@/api/hooks'
import { levelName } from '@/components/LevelTag'
import { Button } from '@/components/ui/Button'
import { pagePaths } from '@/features/pages/paths'
import { shortDate, timeAgo } from '@/features/pages/time'
import {
  usePublicLink,
  useRevokeWorkspacePublicLink,
  useWorkspacePublicLinks,
} from '@/features/sharing/api'
import type { WorkspacePublicLink } from '@/features/sharing/api'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useToast } from '@/lib/toast'
import { Help } from '../../lines/controls'
import { Line, LineList, OutsideSearch, Thing } from '../../lines/Line'
import { Ask, LineFailed, touch } from '../pieces'

/** The clearance of who sees everything. */
const UNLIMITED = 2147483647

/** One line for each page on the web. */
export function PublicPages() {
  const { t } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const links = useWorkspacePublicLinks(workspace.id)
  const revoke = useRevokeWorkspacePublicLink(workspace.id)
  const notify = useToast()
  const [removing, setRemoving] = useState<WorkspacePublicLink | null>(null)
  if (links.isError) return <LineFailed id="ws.publicPages" query={links} />
  if (!links.data?.length)
    return (
      <Line
        id="ws.publicPages"
        name={t('wsSharing.pages.now')}
        value={links.data ? t('wsSharing.pages.none') : undefined}
        fixed
      />
    )

  const { data } = links
  const visits = data.reduce((sum, link) => sum + link.view_count, 0)
  const value = data.every((link) => link.status !== 'active')
    ? t('wsSharing.pages.stopped', { count: data.length })
    : `${t('wsSharing.pages.pages', { count: data.length })}, ${t('wsSharing.pages.visits', { count: visits })}`
  return (
    <LineList id="ws.publicPages" value={value}>
      {data.map((link) => (
        <PublicPage key={link.id} link={link} onRemove={() => setRemoving(link)} />
      ))}
      {workspace.clearance_rank < UNLIMITED ? (
        <OutsideSearch>
          <Help className="mt-2">{t('wsSharing.pages.scope')}</Help>
        </OutsideSearch>
      ) : null}
      <Ask
        open={removing !== null}
        onOpenChange={(open) => {
          if (open) return
          setRemoving(null)
          revoke.reset()
        }}
        title={
          removing?.page_title
            ? t('wsSharing.pages.askTitle', { title: removing.page_title })
            : t('wsSharing.pages.askTitleHidden')
        }
        confirmLabel={t('wsSharing.pages.remove')}
        destructive
        pending={revoke.isPending}
        error={revoke.error}
        onConfirm={() =>
          removing &&
          revoke.mutate(removing.id, {
            onSuccess: () => {
              setRemoving(null)
              notify({ title: t('wsSharing.pages.removed') })
            },
          })
        }
      >
        <p>{t('wsSharing.pages.askBody')}</p>
      </Ask>
    </LineList>
  )
}

/** Why nobody can open the link now, or null while they can. */
function useStopped() {
  const { t, i18n } = useTranslation('settings')
  return (link: WorkspacePublicLink): string | null => {
    if (link.status === 'active') return null
    if (link.status === 'expired')
      return link.expires_at
        ? t('wsSharing.pages.expired', { date: shortDate(link.expires_at, i18n.language) })
        : t('wsSharing.pages.still')
    if (link.status === 'unavailable') return t('wsSharing.pages.reason.server')
    if (!link.suspended_reason) return t('wsSharing.pages.still')
    // Whoever answered for it is no longer among the accounts.
    if (link.suspended_reason === 'cannot_publish' && !link.confirmed_by)
      return t('wsSharing.pages.reason.left')
    return t(`wsSharing.pages.reason.${link.suspended_reason}`)
  }
}

function PublicPage({ link, onRemove }: { link: WorkspacePublicLink; onRemove: () => void }) {
  const { t, i18n } = useTranslation('settings')
  const { t: tSharing } = useTranslation('sharing')
  const title =
    link.page_title === null ? t('wsSharing.pages.hidden') : link.page_title || tSharing('untitled')
  const stopped = useStopped()(link)
  return (
    <Thing
      id={`page:${link.id}`}
      icon={<Globe aria-hidden className="size-4 text-fg-subtle" />}
      name={title}
      value={
        stopped ?? (
          <>
            {t('wsSharing.pages.visits', { count: link.view_count })}
            <span className="font-normal text-fg-muted">
              {', '}
              {link.expires_at
                ? t('wsSharing.pages.until', { date: shortDate(link.expires_at, i18n.language) })
                : t('wsSharing.pages.forever')}
            </span>
          </>
        )
      }
    >
      <PublicPageBody link={link} onRemove={onRemove} />
    </Thing>
  )
}

function PublicPageBody({ link, onRemove }: { link: WorkspacePublicLink; onRemove: () => void }) {
  const { t, i18n } = useTranslation('settings')
  const { t: tCommon } = useTranslation()
  const workspace = useCurrentWorkspace()
  const projects = useProjects(workspace.id).data
  const level = useLevels(workspace.id).data?.find((item) => item.rank === link.level_rank)
  const slug = projects?.find((project) => project.id === link.project_id)?.slug
  const opens = link.page_title !== null
  const date = shortDate(link.created_at, i18n.language)
  const confirmed =
    link.confirmed_by && link.confirmed_by.id !== link.created_by?.id ? link.confirmed_by : null
  const said = [
    link.created_by
      ? t('wsSharing.pages.by', { name: link.created_by.name, date })
      : t('wsSharing.pages.on', { date }),
    confirmed && t('wsSharing.pages.confirmed', { name: confirmed.name }),
    link.last_viewed_at
      ? t('wsSharing.pages.last', { when: timeAgo(link.last_viewed_at, i18n.language) })
      : t('wsSharing.pages.never'),
    link.include_subpages && t('wsSharing.pages.subpages'),
    level && t('wsSharing.pages.level', { level: levelName(level, tCommon) }),
  ]
  return (
    <div className="grid gap-3">
      <Help>{said.filter(Boolean).join(' ')}</Help>
      <div className="flex flex-wrap gap-2">
        {opens && link.status === 'active' ? <Look pageId={link.page_id} /> : null}
        {opens && slug ? (
          <Button asChild className={touch}>
            <Link to={pagePaths.page(workspace.slug, slug, link.page_id)}>
              {t('wsSharing.pages.openHere')}
            </Link>
          </Button>
        ) : null}
        <Button variant="ghost" className="text-danger-text max-[760px]:h-11" onClick={onRemove}>
          {t('wsSharing.pages.remove')}
        </Button>
      </div>
    </div>
  )
}

/** The page as the web sees it. Its address is given only to who may manage the link. */
function Look({ pageId }: { pageId: string }) {
  const { t } = useTranslation('settings')
  const url = usePublicLink(pageId).data?.link?.url
  if (!url) return null
  return (
    <Button asChild className={touch}>
      <a href={url} target="_blank" rel="noreferrer">
        {t('wsSharing.pages.look')}
      </a>
    </Button>
  )
}
