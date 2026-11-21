import { Bookmark, BookmarkPlus } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { useNavigate } from 'react-router'
import { Kbd, modKeyLabel } from '@/components/ui/Kbd'
import type { PaletteCommand } from '@/features/shell/CommandPalette'
import { isCaptureShortcut, onOpenQuickCapture, openQuickCapture } from './events'
import { capturePaths } from './paths'
import { QuickCaptureDialog } from './QuickCaptureDialog'

/**
 * What the shell shows of quick capture: palette
 * command and ⌘⇧K to capture from anywhere, and the dialog itself.
 */
export function useCaptureShell() {
  const { t } = useTranslation('capture')
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)

  useEffect(() => {
    function onKeyDown(event: KeyboardEvent) {
      if (!isCaptureShortcut(event)) return
      event.preventDefault()
      setOpen(true)
    }
    document.addEventListener('keydown', onKeyDown)
    const stopListening = onOpenQuickCapture(() => setOpen(true))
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
  const dialog = <QuickCaptureDialog open={open} onOpenChange={setOpen} />
  return { commands, dialog }
}
