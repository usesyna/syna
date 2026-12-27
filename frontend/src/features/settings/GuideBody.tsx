import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useMe } from '@/api/hooks'
import { FormAlert } from '@/components/FormAlert'
import { LoadError } from '@/components/LoadError'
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
import { cn } from '@/lib/cn'
import { formatDate, formatNumber } from '@/lib/format'
import { useBaseGuide } from './AgentGuideParts'
import { useAgentGuide } from './AgentGuideSection'
import type { AgentGuide, DraftCount, GuideScope } from './AgentGuideSection'
import { Help } from './lines/controls'

const OUTLINE = ['places', 'naming', 'untouchable', 'people'] as const
const button = 'phone:h-11'

interface GuideBodyProps {
  scope: GuideScope
  guide: AgentGuide
  editor: ReactNode
  titleId: string
  unsaved: boolean
  justSaved: boolean
  /** The characters of the text as it stands, null while they are counted. */
  length: number | null
  tooLong: boolean
  counted: DraftCount
  /** The text as an assistant would read it now, null while it is counted. */
  own: string | null
  error: unknown
  saving: boolean
  starting: boolean
  onSave: () => void
  onDiscard: () => void
  /** Only while there is no text. */
  onOutline?: () => void
}

/** The instructions for assistants inside a line of the settings: the text and its buttons. */
export function GuideBody({
  scope,
  guide,
  editor,
  titleId,
  unsaved,
  justSaved,
  length,
  tooLong,
  counted,
  own,
  error,
  saving,
  starting,
  onSave,
  onDiscard,
  onOutline,
}: GuideBodyProps) {
  const { t, i18n } = useTranslation('settings')
  const me = useMe().data?.user
  const [looking, setLooking] = useState(false)
  const number = (value: number) => formatNumber(value, i18n.language)
  const max = number(guide.max_length)
  const by = guide.edited_by?.name
  const date = guide.edited_at ? formatDate(guide.edited_at, i18n.language) : null
  const state = unsaved
    ? t('serverAgents.guide.unsaved')
    : justSaved && by === me?.name
      ? t('serverAgents.guide.changedByYou')
      : !date
        ? null
        : by
          ? t('serverAgents.guide.changedBy', { name: by, date })
          : t('serverAgents.guide.changedOn', { date })
  const uncounted = unsaved && Boolean(counted.error)
  return (
    <div className="grid grid-cols-[minmax(0,1fr)] gap-3">
      <span id={titleId} className="sr-only">
        {t('serverAgents.guide.label')}
      </span>
      <Help>
        {t(
          scope.kind === 'instance' ? 'serverAgents.guide.help' : 'serverAgents.guide.projectHelp',
        )}
      </Help>
      <div className="min-h-32 rounded-md bg-surface px-4 py-3 shadow-[inset_0_0_0_1px_var(--color-border-strong)] focus-within:shadow-focus">
        {editor}
      </div>
      <div className="flex flex-wrap justify-between gap-x-4 gap-y-1 text-sm text-fg-muted">
        <span role="status">{state}</span>
        <span aria-live="polite" className={cn('tabular-nums', tooLong && 'text-danger-text')}>
          {uncounted
            ? t('serverAgents.guide.countFailed')
            : length !== null
              ? t('serverAgents.guide.count', { length: number(length), max })
              : tooLong
                ? t('serverAgents.guide.over', { max })
                : t('serverAgents.guide.counting')}
          {tooLong ? t('serverAgents.guide.shorten') : null}
        </span>
      </div>
      {onOutline ? (
        <ul className="grid list-disc gap-0.5 pl-5 text-sm text-fg-muted">
          {OUTLINE.map((part) => (
            <li key={part}>
              <span className="font-semibold">{t(`serverAgents.guide.${part}`)}</span>:{' '}
              {t(`serverAgents.guide.${part}Hint`)}
            </li>
          ))}
        </ul>
      ) : null}
      {error ? <FormAlert>{errorMessage(error)}</FormAlert> : null}
      <div className="flex flex-wrap items-center gap-2">
        <Button
          size="sm"
          variant="primary"
          className={button}
          disabled={!unsaved || length === null || tooLong}
          loading={saving}
          onClick={onSave}
        >
          {t('page.save')}
        </Button>
        {uncounted ? (
          <Button size="sm" className={button} onClick={counted.retry}>
            {t('serverAgents.guide.countAgain')}
          </Button>
        ) : null}
        {unsaved ? (
          <Button
            size="sm"
            variant="ghost"
            className={button}
            disabled={saving}
            onClick={onDiscard}
          >
            {t('serverAgents.guide.discard')}
          </Button>
        ) : null}
        {onOutline ? (
          <Button size="sm" className={button} loading={starting} onClick={onOutline}>
            {t('serverAgents.guide.outline')}
          </Button>
        ) : null}
        <Button size="sm" variant="ghost" className={button} onClick={() => setLooking(true)}>
          {t('serverAgents.guide.look')}
        </Button>
      </div>
      <Dialog open={looking} onOpenChange={setLooking}>
        <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-160 flex-col">
          <DialogHeader title={t('serverAgents.guide.dialog')} />
          <Received scope={scope} own={own} counted={counted} tooLong={unsaved && tooLong} />
          <DialogFooter>
            <DialogClose asChild>
              <Button className={button}>{t('page.close')}</Button>
            </DialogClose>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}

/** All an assistant reads before it starts, in order, with this text as it stands. */
function Received({
  scope,
  own,
  counted,
  tooLong,
}: {
  scope: GuideScope
  own: string | null
  counted: DraftCount
  tooLong: boolean
}) {
  const { t } = useTranslation('settings')
  const base = useBaseGuide()
  const server = useAgentGuide({ kind: 'instance' })
  const project = scope.kind === 'project'
  const mine = { text: own, error: counted.error, retry: counted.retry, tooLong }
  const other = (query: typeof base | typeof server) => ({
    text: query.data?.markdown ?? null,
    error: query.error,
    retry: () => void query.refetch(),
    tooLong: false,
  })
  return (
    <DialogBody className="min-h-0 space-y-5 overflow-y-auto">
      <DialogDescription>{t('serverAgents.guide.dialogHelp')}</DialogDescription>
      <Part
        title={t('serverAgents.guide.base')}
        help={t('serverAgents.guide.baseHelp')}
        // Written in English, whatever the language of the interface.
        lang="en"
        {...other(base)}
      />
      <Part title={t('serverAgents.guide.server')} {...(project ? other(server) : mine)} />
      {project ? (
        <Part title={t('serverAgents.guide.project')} {...mine} />
      ) : (
        <Part
          title={t('serverAgents.guide.project')}
          help={t('serverAgents.guide.projectOnly')}
          text={undefined}
        />
      )}
    </DialogBody>
  )
}

function Part({
  title,
  help,
  text,
  error,
  retry,
  tooLong,
  lang,
}: {
  title: string
  help?: string
  /** Null while it loads; undefined when there is only something to say about it. */
  text: string | null | undefined
  error?: unknown
  retry?: () => void
  tooLong?: boolean
  lang?: string
}) {
  const { t } = useTranslation('settings')
  return (
    <section className="grid gap-1.5">
      <h3 className="font-semibold text-fg">{title}</h3>
      {help ? <Help>{help}</Help> : null}
      {text === undefined ? null : text ? (
        <pre
          lang={lang}
          tabIndex={0}
          className="max-h-64 overflow-auto rounded-sm bg-subtle px-3 py-2 font-mono text-xs leading-relaxed whitespace-pre-wrap text-fg-muted outline-none focus-visible:shadow-focus"
        >
          {text}
        </pre>
      ) : text === '' ? (
        <Help>{t('serverAgents.guide.nothing')}</Help>
      ) : tooLong ? (
        <Help>{t('serverAgents.guide.tooLong')}</Help>
      ) : error ? (
        <LoadError error={error} onRetry={retry} className="p-0 sm:p-0" />
      ) : (
        <Skeleton className="h-16" />
      )}
    </section>
  )
}
