import { useSyncExternalStore } from 'react'
import { useTranslation } from 'react-i18next'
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
import { CopyText } from './WaitingMessages'

// Only in memory: here nothing may be written to the phone.
let words: string | null = null
const listeners = new Set<() => void>()
function set(next: string | null) {
  words = next
  for (const listener of listeners) listener()
}

/** Gives the person what they had written in a page that closed by itself, to copy it. */
export const offerWords = (text: string) => set(words ? `${words}\n\n${text}` : text)

export function ClosedWords() {
  const { t } = useTranslation('app')
  const text = useSyncExternalStore(
    (listener) => {
      listeners.add(listener)
      return () => listeners.delete(listener)
    },
    () => words,
  )
  return (
    <Dialog open={text !== null} onOpenChange={(open) => !open && set(null)}>
      <DialogContent className="w-120">
        <DialogHeader title={t('typed.taken')} />
        <DialogBody>
          <DialogDescription>{t('typed.takenBody')}</DialogDescription>
          <p className="max-h-60 overflow-y-auto break-words whitespace-pre-line">{text}</p>
        </DialogBody>
        <DialogFooter>
          <CopyText text={text ?? ''} />
          <DialogClose asChild>
            <Button variant="primary">{t('typed.done')}</Button>
          </DialogClose>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
