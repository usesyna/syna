import { useQueryClient } from '@tanstack/react-query'
import { X } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useLocation, useNavigate } from 'react-router'
import { queryKeys } from '@/api/hooks'
import { Button, IconButton } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { cn } from '@/lib/cn'
import { BESIDE_FRAME, frameUrl } from '@/lib/frame'
import { onHalves } from './actions'
import type { HalfAction } from './actions'
import { focusHere, rememberFocus } from './focus'
import { listenForClicks } from './open'
import {
  besideReady,
  MIN_HALF,
  onTold,
  otherHalf,
  placeBeside,
  readBeside,
  removeBeside,
  saveShare,
  setBesideReady,
  setMode,
  swapHalves,
  tell,
  useBeside,
} from './store'
import type { Beside } from './store'
import { settled } from './unsaved'

/** A proxy that forbids frames answers with a page of its own, or with nothing. */
const START_MS = 20_000
const STEP = 0.03

interface BesidePaneProps {
  userId: string
  share: number
  onShare: (share: number) => void
  /** Hidden, not removed, while there is room for one half: nothing in it is lost. */
  visible: boolean
}

/** Marks the addresses that follow the half that is alone, from those a person goes to. */
const FOLLOWS = { besideAlone: true }
const follows = (state: unknown) => (state as Partial<typeof FOLLOWS> | null)?.besideAlone === true

/** The clicks and keys of the first half, and the half beside when there is one. */
export function BesidePane({ userId, ...props }: BesidePaneProps) {
  const beside = useBeside()
  useEffect(() => listenForClicks(userId), [userId])
  useEffect(() => rememberFocus(), [])
  // A narrow screen starts with one half; the other waits for room.
  const [started, setStarted] = useState(false)
  if (props.visible && beside && !started) setStarted(true)
  if (!beside && started) setStarted(false)
  return beside && started ? <Half key={beside.run} beside={beside} {...props} /> : null
}

function Half({
  beside,
  share,
  onShare,
  visible,
}: Omit<BesidePaneProps, 'userId'> & { beside: Beside }) {
  const { t } = useTranslation('beside')
  const client = useQueryClient()
  const navigate = useNavigate()
  const location = useLocation()
  const alone = beside.mode === 'alone'
  const [src] = useState(() => frameUrl(beside.path))
  const [title, setTitle] = useState('')
  const [state, setState] = useState<'starting' | 'ready' | 'failed'>('starting')
  // How many times its document started: one that loads again knows nothing of the last.
  const [starts, setStarts] = useState(0)
  const [closing, setClosing] = useState<'first' | 'beside' | null>(null)
  // Where the first half was when it closed: leaving that place is going elsewhere.
  const leftFrom = useRef<unknown>(null)
  const [dragging, setDragging] = useState(false)
  const pane = useRef<HTMLDivElement>(null)
  const greeted = useRef(false)

  const remove = useCallback(
    (which: 'first' | 'beside') => {
      const now = readBeside()
      setClosing(null)
      if (which === 'first' && now && besideReady()) {
        // The other half is not touched: it fills the window with all it holds.
        leftFrom.current = location
        setMode('alone')
        return
      }
      setBesideReady(false)
      removeBeside()
      if (which === 'first' && now) void navigate(now.path)
      if (now?.mode !== 'leaving') setTimeout(() => focusHere(which === 'first'))
    },
    [location, navigate],
  )
  const close = useCallback(
    async (which: 'first' | 'beside') => {
      // What is being written in the one that goes has the time to be saved.
      const half = which === 'first' ? window : otherHalf()
      if (half && besideReady() && !(await settled(half))) setClosing(which)
      else remove(which)
    },
    [remove],
  )
  const act = useCallback(
    (action: HalfAction) => {
      if (typeof action === 'object') {
        setMode(undefined)
        void navigate(action.open)
      } else if (readBeside()?.mode) return
      else if (action === 'swap') swapHalves()
      else if (action === 'closeFirst') void close('first')
      else if (action === 'closeBeside') void close('beside')
      else if (besideReady()) {
        pane.current?.querySelector('iframe')?.focus()
        tell({ type: 'focus' })
      }
    },
    [close, navigate],
  )

  useEffect(() => onHalves(act), [act])
  // The first half is gone from the page by now, with whatever would hold it back.
  useEffect(() => {
    if (!alone) return
    void navigate(readBeside()!.path, { state: FOLLOWS })
    pane.current?.querySelector('iframe')?.focus()
    tell({ type: 'focus' })
  }, [alone, navigate])
  useEffect(() => {
    if (alone && location !== leftFrom.current && !follows(location.state)) setMode('leaving')
  }, [alone, location])
  const leaving = beside.mode === 'leaving'
  useEffect(() => {
    const half = otherHalf()
    if (!leaving || !half) return
    void settled(half).then((saved) => {
      if (readBeside()?.mode !== 'leaving') return
      if (saved) remove('beside')
      else setClosing('beside')
    })
    // Once for each time the person goes elsewhere.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [leaving])
  useEffect(() => {
    if (alone && title) document.title = `${title} · ${t('app.name', { ns: 'common' })}`
  }, [alone, title, t])
  useEffect(
    () =>
      onTold((message) => {
        if (message.type === 'ready') {
          setBesideReady(true)
          setState('ready')
          setStarts((count) => count + 1)
          // Opened just now, and not brought back by a reload: the keyboard goes there.
          if (beside.run > 0 && !greeted.current) act('cross')
          greeted.current = true
        } else if (message.type === 'at') {
          const moved = readBeside()?.path !== message.path
          placeBeside(message.path)
          setTitle(message.title)
          if (moved && readBeside()?.mode === 'alone')
            void navigate(message.path, { replace: true, state: FOLLOWS })
        } else if (message.type === 'open') {
          setMode(undefined)
          void navigate(message.path)
          focusHere(true)
        } else if (message.type === 'swap') act('swap')
        else if (message.type === 'close') act('closeBeside')
        else if (message.type === 'cross' && !readBeside()?.mode) focusHere()
        else if (message.type === 'signedOut')
          void client.invalidateQueries({ queryKey: queryKeys.me })
      }),
    [act, beside.run, client, navigate],
  )
  useEffect(() => {
    if (!visible) return
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'F6' || event.defaultPrevented || !besideReady()) return
      event.preventDefault()
      act('cross')
    }
    document.addEventListener('keydown', onKeyDown)
    return () => document.removeEventListener('keydown', onKeyDown)
  }, [act, visible])
  useEffect(() => {
    if (state !== 'starting') return
    const timer = setTimeout(() => setState('failed'), START_MS)
    return () => clearTimeout(timer)
  }, [state])

  useEffect(() => {
    if (starts > 0) tell({ type: 'shown', shown: visible, alone })
  }, [starts, visible, alone])

  /** Back to what is not saved yet. */
  const keep = () => {
    setClosing(null)
    if (!leaving) return
    leftFrom.current = location
    setMode('alone')
  }

  /** The share of the first half with the line at `x`, within what each half needs. */
  const shareAt = (x: number) => {
    const sheet = document.querySelector('[data-shell-sheet]')?.getBoundingClientRect()
    const half = pane.current?.getBoundingClientRect()
    if (!sheet || !half) return share
    const left = Math.min(sheet.left, half.left)
    const width = Math.max(sheet.right, half.right) - left
    const least = Math.min(0.5, MIN_HALF / width)
    const before = Math.min(1 - least, Math.max(least, (x - left) / width))
    return Number((beside.first ? 1 - before : before).toFixed(3))
  }
  const edge = () => {
    const half = pane.current?.getBoundingClientRect()
    return half ? (beside.first ? half.right : half.left) : 0
  }

  return (
    <div
      ref={pane}
      data-beside
      hidden={!visible}
      className={cn(
        'relative min-h-0 min-w-0',
        visible && 'flex',
        beside.first && !alone && '-order-1',
      )}
    >
      <div
        role="separator"
        hidden={alone}
        aria-orientation="vertical"
        aria-label={t('resize')}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(share * 100)}
        tabIndex={0}
        data-dragging={dragging || undefined}
        className={cn(
          'absolute inset-y-0 z-10 w-[calc(var(--shell-gap)+var(--space-1))] touch-none cursor-col-resize after:absolute after:inset-y-3 after:left-1/2 after:w-0.5 after:rounded-full after:bg-secondary after:opacity-0 hover:after:opacity-100 focus-visible:after:opacity-100 data-[dragging]:after:opacity-100',
          beside.first ? '-right-(--shell-gap)' : '-left-(--shell-gap)',
        )}
        onDoubleClick={() => {
          onShare(0.5)
          saveShare(0.5)
        }}
        onPointerDown={(event) => {
          if (event.button !== 0) return
          event.preventDefault()
          event.currentTarget.setPointerCapture(event.pointerId)
          setDragging(true)
        }}
        onPointerMove={(event) => dragging && onShare(shareAt(event.clientX))}
        onLostPointerCapture={() => {
          setDragging(false)
          saveShare(share)
        }}
        onKeyDown={(event) => {
          if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return
          event.preventDefault()
          const width = window.innerWidth * STEP
          const next = shareAt(edge() + (event.key === 'ArrowLeft' ? -width : width))
          onShare(next)
          saveShare(next)
        }}
      />
      <div className="paper relative min-w-0 flex-1 overflow-hidden rounded-lg">
        {state === 'failed' ? (
          <div className="grid h-full content-center justify-items-start gap-3 p-8">
            <p className="max-w-(--measure) text-sm text-fg-muted">{t('failed')}</p>
            <div className="flex gap-2">
              <Button onClick={() => remove('first')}>{t('openHere')}</Button>
              <IconButton
                label={t('close')}
                icon={<X aria-hidden />}
                onClick={() => remove('beside')}
              />
            </div>
          </div>
        ) : (
          <iframe
            name={BESIDE_FRAME}
            src={src}
            title={title ? t('titled', { title }) : t('title')}
            className={cn('block size-full border-0', dragging && 'pointer-events-none')}
          />
        )}
      </div>
      <Dialog open={closing !== null} onOpenChange={(open) => !open && keep()}>
        <DialogContent>
          <DialogHeader title={t('unsaved.title')} />
          <DialogBody>
            <DialogDescription>{t('unsaved.text')}</DialogDescription>
          </DialogBody>
          <DialogFooter>
            <Button onClick={keep}>{t('unsaved.keep')}</Button>
            <Button variant="destructive" onClick={() => closing && remove(closing)}>
              {t('unsaved.close')}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  )
}
