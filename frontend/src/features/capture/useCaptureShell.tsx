import { Bookmark, BookmarkPlus } from 'lucide-react'
import { Suspense, useEffect, useState } from 'react'
import { LazyLoadError, lazyWithRecovery } from '@/components/LazyLoad'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { Dialog, DialogContent, DialogHeader } from '@/components/ui/Dialog'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import type { PaletteCommand } from '@/features/shell/CommandPalette'
import { isCaptureShortcut, onOpenQuickCapture, openQuickCapture } from './events'
import type { Begin } from './events'
import { capturePaths } from './paths'

function QuickCaptureLoadError({
  error,
  open,
  onOpenChange,
}: {
  error: unknown
  open: boolean
  onOpenChange: (open: boolean) => void
}) {
  const { t } = useTranslation('capture')
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined}>
        <DialogHeader title={t('dialog.title')} />
        <LazyLoadError error={error} />
      </DialogContent>
    </Dialog>
  )
}

const QuickCaptureDialog = lazyWithRecovery(
  () =>
    import('./QuickCaptureDialog').then(({ QuickCaptureDialog }) => ({
      default: QuickCaptureDialog,
    })),
  QuickCaptureLoadError,
)

/**
 * What the shell shows of quick capture: palette
 * command and ⌘⇧K to capture from anywhere, and the dialog itself.
 */
export function useCaptureShell() {
  const { t } = useTranslation('capture')
  const navigate = useNavigate()
  const [open, setOpen] = useState<boolean | null>(null)
  const [begin, setBegin] = useState<Begin | null>(null)

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (!isCaptureShortcut(event)) return
      event.preventDefault()
      openQuickCapture()
    }
    document.addEventListener('keydown', onKeyDown)
    const stopListening = onOpenQuickCapture((begin) => {
      setBegin(begin)
      setOpen(true)
    })
    return () => {
      document.removeEventListener('keydown', onKeyDown)
      stopListening()
    }
  }, [])

  const commands: PaletteCommand[] = [
    {
      id: 'capture-new',
      label: t('palette.new'),
      group: t('palette.group'),
      icon: <BookmarkPlus aria-hidden />,
      keywords: ['capture', 'clip', 'save', 'link', 'bookmark', 'salva', 'cattura', 'segnalibro'],
      hint: <Kbd>{`${modKeyLabel()}⇧K`}</Kbd>,
      onSelect: () => openQuickCapture(),
    },
    {
      id: 'capture-inbox',
      label: t('palette.inbox'),
      group: t('palette.group'),
      icon: <Bookmark aria-hidden />,
      keywords: ['capture', 'inbox', 'catture', 'posta'],
      href: capturePaths.inbox,
      onSelect: () => void navigate(capturePaths.inbox),
    },
  ]
  const dialog = open !== null && (
    <Suspense fallback={null}>
      <QuickCaptureDialog open={open} onOpenChange={setOpen} begin={begin} />
    </Suspense>
  )
  return { commands, dialog }
}
