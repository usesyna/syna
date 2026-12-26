import { ChevronDown, ChevronRight, Lock } from 'lucide-react'
import { useContext, useEffect, useId, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { errorMessage } from '@/api/errors'
import { Switch as SwitchPrimitive } from 'radix-ui'
import { LoadError } from '@/components/LoadError'
import { Skeleton } from '@/components/ui/Skeleton'
import { cn } from '@/lib/cn'
import { LineBodyContext, PageStateContext, usePageState } from './context'
import type { SaveState } from './context'
import { useLineName, useDeciders, usePageHref } from './names'
import { LINE_LIST, isLineId, lineAccess, lineDef } from './registry'
import type { LineId } from './registry'

/*
 * A page of Settings is a list of lines: the name of a setting on the left, how it is now on
 * the right. A line opens in place, one at a time. `Line`, `SwitchLine` and `ActionLine` are
 * the settings of the registry; `Thing` is a person, an app or a page listed under one.
 */

const rowClasses = cn(
  'relative isolate grid w-full items-center gap-x-4 py-2 text-left',
  'min-h-14.5 grid-cols-[minmax(0,1fr)_auto] min-[761px]:min-h-12 min-[761px]:grid-cols-[var(--line-name)_minmax(0,1fr)_auto]',
  // The hover paints a little wider than the text, so names and titles stay aligned.
  "before:absolute before:inset-y-0 before:-inset-x-2.5 before:-z-1 before:rounded-md before:bg-subtle before:opacity-0 before:transition-opacity before:duration-(--duration-fast) before:content-[''] min-[761px]:before:-inset-x-3.5",
)
const pressable =
  'cursor-pointer outline-none hover:before:opacity-100 focus-visible:before:opacity-100 focus-visible:before:shadow-focus group-data-open/line:before:bg-transparent'

function Name({
  children,
  icon,
  thing,
}: {
  children: ReactNode
  icon?: ReactNode
  thing?: boolean
}) {
  return (
    <span
      className={cn(
        'col-start-1 flex min-w-0 items-center gap-2.5 text-sm text-fg-muted min-[761px]:text-base',
        'group-data-open/line:font-semibold group-data-open/line:text-fg',
        thing && 'text-md font-semibold text-fg min-[761px]:font-regular min-[761px]:text-fg',
      )}
    >
      {icon ? <span className="grid size-6 shrink-0 place-items-center">{icon}</span> : null}
      <span className="min-w-0 wrap-anywhere">{children}</span>
    </span>
  )
}

function Value({
  children,
  why,
  save,
  indent,
}: {
  children?: ReactNode
  why?: ReactNode
  save?: SaveState
  indent?: boolean
}) {
  return (
    <span
      className={cn(
        'col-start-1 min-w-0 text-[1rem] leading-snug font-[550] text-fg wrap-anywhere min-[761px]:col-start-2 min-[761px]:text-[0.9375rem]',
        indent && 'pl-8.5 text-md font-regular text-fg-muted min-[761px]:pl-0 min-[761px]:text-fg',
      )}
    >
      {children ?? <Skeleton className="my-1 w-36" />}
      {why ? <span className="block text-sm font-regular text-fg-subtle">{why}</span> : null}
      {save?.status === 'failed' ? (
        <span className="sr-only">{errorMessage(save.error)}</span>
      ) : null}
    </span>
  )
}

function End({ children }: { children: ReactNode }) {
  return (
    <span className="col-start-2 row-span-2 row-start-1 flex min-h-7 items-center gap-3 text-fg-subtle min-[761px]:col-start-3 min-[761px]:row-span-1">
      {children}
    </span>
  )
}

function Chevron({ open }: { open: boolean }) {
  return (
    <ChevronDown
      aria-hidden
      className={cn(
        'size-4 opacity-45 transition-[rotate,opacity] duration-(--duration-base) ease-spring group-hover/line:opacity-100 max-[760px]:opacity-100',
        open && 'rotate-180 opacity-100',
      )}
    />
  )
}

/** "Saved" and "Undo" beside the line for a few seconds; a failure with its reason below. */
function SaveNote({ save, right }: { save?: SaveState; right: string }) {
  const { t } = useTranslation('settings')
  return (
    <>
      <span role="status" className="contents">
        {save?.status === 'saved' ? (
          <span
            className={cn(
              'absolute top-0 z-1 flex h-14.5 items-center gap-2 bg-linear-to-r from-transparent to-surface to-25% pl-8 text-sm font-semibold text-secondary-text anim-fade group-data-open/line:to-raised min-[761px]:h-12',
              right,
            )}
          >
            {t('page.saved')}
            {save.undo ? (
              <button
                type="button"
                onClick={save.undo}
                className="cursor-pointer rounded-xs font-semibold text-fg-muted underline decoration-border-strong underline-offset-3 hover:text-fg"
              >
                {t('page.undo')}
              </button>
            ) : null}
          </span>
        ) : null}
      </span>
      {save?.status === 'failed' ? (
        <p
          role="alert"
          className="pb-3 text-sm text-danger-text min-[761px]:pl-[calc(var(--line-name)+1rem)]"
        >
          {t('page.notSaved', { reason: errorMessage(save.error) })}{' '}
          <button
            type="button"
            onClick={save.retry}
            className="cursor-pointer font-semibold underline underline-offset-3"
          >
            {t('page.retry')}
          </button>
        </p>
      ) : null}
    </>
  )
}

type Body = ReactNode | ((close: () => void) => ReactNode)

interface RowProps {
  id: string
  name: ReactNode
  value?: ReactNode
  why?: ReactNode
  icon?: ReactNode
  /** A person, an app, a page: its name is what matters, not a label. */
  thing?: boolean
  /** The body uses the whole width: tables, long texts. */
  full?: boolean
  /** Before the chevron: a badge, a small button that is not part of the line. */
  end?: ReactNode
  /** Who decides, when the person can only read it. */
  lockedBy?: string
  children?: Body
}

/** How long a line asked by a link is kept in view while the rest of the page arrives. */
const SETTLING = 2500

/**
 * Brings a line to the top of the page, and again while the lines above it load and push it
 * down. The first touch of the person ends it.
 */
function keepInView(line: HTMLElement): () => void {
  const show = () => line.scrollIntoView?.({ block: 'start' })
  show()
  const again = setInterval(show, 100)
  const hands = ['wheel', 'touchstart', 'pointerdown', 'keydown'] as const
  const stop = () => {
    clearInterval(again)
    clearTimeout(timer)
    for (const hand of hands) window.removeEventListener(hand, stop)
  }
  const timer = setTimeout(stop, SETTLING)
  for (const hand of hands) window.addEventListener(hand, stop, { passive: true })
  return stop
}

function Row({ id, name, value, why, icon, thing, full, end, lockedBy, children }: RowProps) {
  const state = usePageState()
  const ref = useRef<HTMLDivElement>(null)
  const bodyId = useId()
  const opens = children != null && !lockedBy
  const open = opens && state.open === id
  const asked = state.asked === id
  const save = state.saves[id]
  const close = () => state.setOpen(null)

  useEffect(() => {
    const line = ref.current
    if (!asked || !line) return
    line.querySelector<HTMLElement>('button')?.focus({ preventScroll: true })
    return keepInView(line)
  }, [asked])

  const inside = (
    <>
      <Name icon={icon} thing={thing}>
        {name}
      </Name>
      <Value why={why} save={save} indent={thing && Boolean(icon)}>
        {value}
      </Value>
      {opens || lockedBy ? (
        <End>
          {opens ? <Chevron open={open} /> : null}
          {lockedBy ? (
            <span title={lockedBy} className="opacity-60">
              <Lock aria-hidden className="size-3.5" />
              <span className="sr-only">{lockedBy}</span>
            </span>
          ) : null}
        </End>
      ) : null}
    </>
  )

  return (
    <div
      ref={ref}
      data-line={id}
      data-open={open || undefined}
      className={cn(
        'group/line relative scroll-m-4 border-t border-border last:border-b',
        open &&
          'z-1 -mx-2.5 rounded-[10px] border-transparent bg-raised px-2.5 shadow-[0_0_0_1px_var(--color-border-strong),var(--shadow-lifted)] last:border-transparent min-[761px]:-mx-3.5 min-[761px]:px-3.5 [&+[data-line]]:border-transparent',
      )}
    >
      <div className={cn('relative', end && 'flex items-center gap-3')}>
        {opens ? (
          <button
            type="button"
            aria-expanded={open}
            aria-controls={open ? bodyId : undefined}
            onClick={() => state.setOpen(open ? null : id)}
            className={cn(rowClasses, pressable, end && 'min-w-0 flex-1')}
          >
            {inside}
          </button>
        ) : (
          <div className={cn(rowClasses, end && 'min-w-0 flex-1')}>{inside}</div>
        )}
        {end}
        <SaveNote save={save} right={opens || end ? 'right-7' : 'right-0'} />
      </div>
      {open ? (
        <div
          id={bodyId}
          className={cn(
            'pt-0.5 pb-4.5 anim-fade',
            !full && 'min-[761px]:@min-[701px]/settings:pl-[calc(var(--line-name)+1rem)]',
          )}
        >
          <LineBodyContext.Provider value={true}>
            {typeof children === 'function' ? children(close) : children}
          </LineBodyContext.Provider>
        </div>
      ) : null}
    </div>
  )
}

/** Whether a line is drawn, and whether it can be changed, for the person looking. */
function useLine(id: LineId) {
  const { viewer, found } = usePageState()
  const access = lineAccess(lineDef(id), viewer)
  const deciders = useDeciders()
  return {
    shown: access !== 'hidden' && (!found || found.has(id)),
    lockedBy: access === 'read' ? deciders : undefined,
  }
}

interface LineProps extends Omit<RowProps, 'id' | 'name' | 'lockedBy' | 'thing'> {
  id: LineId
  /** When the name changes with the device or the workspace. */
  name?: ReactNode
  /** The person cannot change it here, whoever they are: no chevron, no lock. */
  fixed?: boolean
  /** Opens also for who can only read it. */
  readable?: boolean
}

/** A setting that opens in place. Without children, or for who only reads it, it just says. */
export function Line({ id, name, fixed, readable, children, ...row }: LineProps) {
  const label = useLineName()
  const { shown, lockedBy } = useLine(id)
  if (!shown) return null
  return (
    <Row id={id} name={name ?? label(id)} lockedBy={readable ? undefined : lockedBy} {...row}>
      {fixed ? undefined : children}
    </Row>
  )
}

interface SwitchLineProps extends Omit<LineProps, 'children' | 'fixed' | 'readable' | 'end'> {
  checked: boolean
  onCheckedChange: (checked: boolean) => void
  disabled?: boolean
  /** What opens beside the switch, for the few that hold more. */
  children?: Body
}

/** A setting that is on or off: the whole line flips it. */
export function SwitchLine({
  id,
  name,
  value,
  why,
  icon,
  checked,
  onCheckedChange,
  disabled,
  full,
  children,
}: SwitchLineProps) {
  const label = useLineName()
  const state = usePageState()
  const { shown, lockedBy } = useLine(id)
  const bodyId = useId()
  const nameId = useId()
  if (!shown) return null
  if (lockedBy)
    return <Row id={id} name={name ?? label(id)} value={value} why={why} lockedBy={lockedBy} />
  const open = children != null && state.open === id
  const save = state.saves[id]
  return (
    <div
      data-line={id}
      data-open={open || undefined}
      className={cn(
        'group/line relative scroll-m-4 border-t border-border last:border-b',
        open &&
          'z-1 -mx-2.5 rounded-[10px] border-transparent bg-raised px-2.5 shadow-[0_0_0_1px_var(--color-border-strong),var(--shadow-lifted)] last:border-transparent min-[761px]:-mx-3.5 min-[761px]:px-3.5 [&+[data-line]]:border-transparent',
      )}
    >
      <div className="relative flex items-center gap-3">
        <SwitchPrimitive.Root
          checked={checked}
          disabled={disabled || save?.status === 'saving'}
          onCheckedChange={onCheckedChange}
          aria-labelledby={nameId}
          className={cn(
            rowClasses,
            pressable,
            'group/switch min-w-0 flex-1 disabled:cursor-default',
          )}
        >
          <Name icon={icon}>
            <span id={nameId}>{name ?? label(id)}</span>
          </Name>
          <Value why={why} save={save}>
            {value}
          </Value>
          <End>
            <span
              aria-hidden
              className="relative h-4.5 w-7.5 rounded-full bg-border-control transition-colors duration-(--duration-base) group-disabled/switch:opacity-60 group-data-[state=checked]/switch:bg-secondary"
            >
              <span className="absolute top-0.5 left-0.5 size-3.5 rounded-full bg-on-secondary shadow-control transition-[translate] duration-(--duration-base) ease-spring group-data-[state=checked]/switch:translate-x-3" />
            </span>
          </End>
        </SwitchPrimitive.Root>
        {children != null ? (
          <button
            type="button"
            aria-expanded={open}
            aria-controls={open ? bodyId : undefined}
            aria-label={typeof name === 'string' ? name : label(id)}
            onClick={() => state.setOpen(open ? null : id)}
            className="grid size-7 cursor-pointer place-items-center rounded-sm text-fg-subtle outline-none focus-visible:shadow-focus"
          >
            <Chevron open={open} />
          </button>
        ) : null}
        <SaveNote save={save} right={children != null ? 'right-20' : 'right-10'} />
      </div>
      {open ? (
        <div
          id={bodyId}
          className={cn(
            'pt-0.5 pb-4.5 anim-fade',
            !full && 'min-[761px]:@min-[701px]/settings:pl-[calc(var(--line-name)+1rem)]',
          )}
        >
          <LineBodyContext.Provider value={true}>
            {typeof children === 'function' ? children(() => state.setOpen(null)) : children}
          </LineBodyContext.Provider>
        </div>
      ) : null}
    </div>
  )
}

/** A setting that starts something, usually a dialog: one button with one verb. */
export function ActionLine({
  id,
  name,
  value,
  why,
  action,
}: Pick<LineProps, 'id' | 'name' | 'value' | 'why'> & { action: ReactNode }) {
  const label = useLineName()
  const { shown, lockedBy } = useLine(id)
  if (!shown) return null
  return (
    <Row
      id={id}
      name={name ?? label(id)}
      value={value}
      why={why}
      lockedBy={lockedBy}
      end={lockedBy ? undefined : action}
    />
  )
}

/**
 * The things a line of the registry stands for: people, apps, pages on the web. On its page the
 * children are drawn; in the search one line says how many there are and leads to the page.
 */
export function LineList({
  id,
  value,
  children,
}: {
  id: LineId
  /** What the search says, such as "3 people". */
  value: ReactNode
  children: ReactNode
}) {
  const label = useLineName()
  const href = usePageHref()
  const { page, found } = usePageState()
  const { shown } = useLine(id)
  if (!shown) return null
  if (!found) return <>{children}</>
  return (
    <div data-line={id} className="group/line relative border-t border-border last:border-b">
      <Link to={href(page, id)} className={cn(rowClasses, pressable)}>
        <Name>{label(id)}</Name>
        <Value>{value}</Value>
        <End>
          <ChevronRight aria-hidden className="size-4 opacity-60" />
        </End>
      </Link>
    </div>
  )
}

/** One thing of a list: a person, an app, an invite. `id` is `<kind>:<id>`. */
export function Thing(props: Omit<RowProps, 'thing'>) {
  return <Row thing {...props} />
}

/** A setting of one thing, such as an agent, which is not in the registry nor in the search. */
export function OwnLine(props: Omit<RowProps, 'thing'>) {
  return <Row {...props} />
}

/** Lines under a title. In the search only the lines are drawn. */
export function Section({
  title,
  actions,
  children,
}: {
  title?: ReactNode
  /** Beside the title: a choice of view, a small button. */
  actions?: ReactNode
  children: ReactNode
}) {
  const { found } = usePageState()
  if (found) return <>{children}</>
  return (
    <section className="mt-7.5 first:mt-0">
      {title ? (
        <div className="mb-1 flex min-h-7 flex-wrap items-center justify-between gap-3">
          <h2 className="text-md font-[650]">{title}</h2>
          {actions}
        </div>
      ) : null}
      <div>{children}</div>
    </section>
  )
}

/** The rare lines of a page, closed at every visit, with the names of what is inside. */
export function Advanced({
  summary,
  children,
}: {
  /** In place of the names of the lines, when they are many. */
  summary?: string
  children: ReactNode
}) {
  const { t, i18n } = useTranslation('settings')
  const { page, viewer, found, open } = usePageState()
  const short = useLineName('short')
  const inside = LINE_LIST.filter(
    (line) => line.pageId === page && line.advanced && lineAccess(line, viewer) !== 'hidden',
  )
  const holds = Boolean(
    open && isLineId(open) && lineDef(open).advanced && lineDef(open).pageId === page,
  )
  const [shown, setShown] = useState(holds)
  const [held, setHeld] = useState(holds)
  if (holds !== held) {
    setHeld(holds)
    if (holds) setShown(true)
  }
  if (found) return <>{children}</>
  if (!inside.length) return null
  const names = inside.map((line) => short(line.id))
  const listed = names.length > 7 ? names.slice(0, 6) : names
  const joined =
    names.length > 7
      ? t('page.andMore', { names: listed.join(', '), count: names.length - 6 })
      : new Intl.ListFormat(i18n.language, { type: 'conjunction' }).format(listed)
  const text = summary ?? joined
  return (
    <section className="mt-8.5">
      <button
        type="button"
        aria-expanded={shown}
        onClick={() => setShown(!shown)}
        className="group/advanced grid min-h-11 w-full cursor-pointer items-center gap-x-4 gap-y-0.5 rounded-md text-left outline-none focus-visible:shadow-focus min-[761px]:grid-cols-[var(--line-name)_minmax(0,1fr)]"
      >
        <span className="flex items-center gap-1.5 font-[650] group-hover/advanced:text-secondary-text">
          <ChevronRight
            aria-hidden
            className={cn(
              'size-4 text-fg-subtle transition-[rotate] duration-(--duration-base) ease-spring',
              shown && 'rotate-90',
            )}
          />
          {t('page.advanced')}
        </span>
        {shown ? null : (
          <span className="text-sm text-pretty text-fg-subtle first-letter:uppercase">{text}</span>
        )}
      </button>
      {shown ? <div className="anim-fade">{children}</div> : null}
    </section>
  )
}

/** A small title inside "Advanced", where a page has many rare lines. */
export function AdvancedGroup({ title, children }: { title: string; children: ReactNode }) {
  const { found } = usePageState()
  if (found) return <>{children}</>
  return (
    <div className="mt-5 first:mt-1.5">
      <h3 className="mb-1.5 text-sm font-[650]">{title}</h3>
      <div>{children}</div>
    </div>
  )
}

/** What a page shows and is not a line: nothing of it appears in the search. */
export function OutsideSearch({ children }: { children: ReactNode }) {
  return useContext(PageStateContext)?.found ? null : <>{children}</>
}

/** The data of a line could not be read: the rest of the page works. */
export function LineError({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  return (
    <div data-line="error" className="border-t border-border last:border-b">
      <LoadError error={error} onRetry={onRetry} className="p-0 py-3 sm:p-0 sm:py-3" />
    </div>
  )
}
