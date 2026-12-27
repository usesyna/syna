import { useContext } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { TwoStepConfirmProvider } from '@/features/account/confirmation'
import { useCurrentWorkspace } from '@/features/shell/WorkspaceContext'
import { useWorkspaceLabel } from '@/features/shell/workspaceLabel'
import { AskButton, useWorkspaceMembers } from '../shell/frame'
import { FoundContext, PageStateProvider, usePageState } from './context'
import { joinNames, useManagers, usePageHref, usePageName } from './names'
import { hiddenCount, pageEditable } from './registry'
import type { LineId, PageId } from './registry'

/** Who the page is about and, for who cannot change it, who decides. */
export function PageSentence({ page }: { page: PageId }) {
  const { t, i18n } = useTranslation('settings')
  const workspace = useCurrentWorkspace()
  const name = useWorkspaceLabel()(workspace)
  const { viewer } = usePageState()
  const people = useWorkspaceMembers(page.startsWith('ws.') ? workspace : undefined).data
  const managers = useManagers(workspace)
  if (page.startsWith('you.')) return <>{t('page.forYou')}</>
  if (page.startsWith('server.')) return <>{t('page.forServer')}</>
  if (workspace.kind === 'personal') return <>{t('page.forPersonal')}</>
  if (pageEditable(page, viewer)) {
    if (page === 'project.project') return <>{t('page.forProject')}</>
    const count = people?.filter((member) => member.status === 'active').length
    return (
      <>
        {count
          ? t('page.forPeople', { count, workspace: name })
          : t('page.forAll', { workspace: name })}
      </>
    )
  }
  return (
    <>
      {page === 'project.project' ? t('page.forProject') : t('page.forAll', { workspace: name })}{' '}
      {managers.length && managers.length <= 3
        ? t('page.theyDecide', {
            count: managers.length,
            names: joinNames(managers, i18n.language),
          })
        : t('page.managersDecide')}{' '}
      <AskButton workspace={workspace} link />
    </>
  )
}

interface SettingsPageProps {
  page: PageId
  /** The button beside the title. */
  actions?: ReactNode
  /** The line open when the page opens. */
  start?: LineId
  title?: ReactNode
  /** In place of who the page is for, on the page of one thing. */
  sentence?: ReactNode
  /** Above the title: the way back to the list a page belongs to. */
  above?: ReactNode
  children: ReactNode
}

/**
 * One page of Settings: its title, a sentence, its lines, and how many more only the people
 * who manage it see. Drawn inside the search it is only its name and the lines found.
 */
export function SettingsPage({
  page,
  actions,
  start,
  title,
  sentence,
  above,
  children,
}: SettingsPageProps) {
  const found = useContext(FoundContext)
  return (
    <PageStateProvider page={page} start={start}>
      <TwoStepConfirmProvider>
        {found ? (
          <FoundGroup page={page}>{children}</FoundGroup>
        ) : (
          <SettingsSheet>
            {above}
            <SheetHead
              title={title ?? <PageTitle page={page} />}
              sentence={sentence ?? <PageSentence page={page} />}
              actions={actions}
            />
            {children}
            <HiddenLines page={page} />
          </SettingsSheet>
        )}
      </TwoStepConfirmProvider>
    </PageStateProvider>
  )
}

function PageTitle({ page }: { page: PageId }) {
  return <>{usePageName()(page)}</>
}

/** The surface of every page of Settings; the column of names follows its width. */
export function SettingsSheet({ children }: { children: ReactNode }) {
  return (
    <div className="@container/settings mx-auto w-full max-w-225 px-5 pt-6 pb-20 sm:px-10 sm:pt-8 narrow:max-md:px-6">
      <div className="[--line-name:10.5rem] @min-[701px]/settings:[--line-name:15.375rem]">
        {children}
      </div>
    </div>
  )
}

/** A title and one sentence; `actions` stands beside them, under them on a phone. */
export function SheetHead({
  title,
  sentence,
  actions,
}: {
  title: ReactNode
  sentence?: ReactNode
  actions?: ReactNode
}) {
  return (
    <header className="mb-7 flex flex-col items-stretch gap-3 sm:flex-row sm:items-start sm:gap-4">
      <div className="min-w-0 flex-1">
        <h1 className="font-display text-3xl leading-tight font-bold tracking-display text-balance">
          {title}
        </h1>
        {sentence ? <p className="mt-1.5 max-w-(--measure) text-fg-muted">{sentence}</p> : null}
      </div>
      {actions}
    </header>
  )
}

function FoundGroup({ page, children }: { page: PageId; children: ReactNode }) {
  const name = usePageName()
  const href = usePageHref()
  return (
    // A page whose lines turn out not to apply here (Google on a server without it) is not shown.
    <section className="mt-7.5 hidden first:mt-0 has-[[data-line]]:block">
      <h2 className="mb-1 flex min-h-7 items-center text-md font-[650]">
        <Link to={href(page)} className="rounded-xs hover:text-secondary-text">
          {name(page)}
        </Link>
      </h2>
      <div>{children}</div>
    </section>
  )
}

function HiddenLines({ page }: { page: PageId }) {
  const { t } = useTranslation('settings')
  const { viewer } = usePageState()
  const count = hiddenCount(page, viewer)
  if (!count || pageEditable(page, viewer)) return null
  return (
    <p className="mt-8.5 text-sm text-fg-subtle">
      {t(page === 'project.project' ? 'page.moreInProject' : 'page.more', { count })}
    </p>
  )
}
