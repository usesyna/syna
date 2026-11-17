import { useTranslation } from 'react-i18next'
import { Dialog, DialogBody, DialogContent, DialogHeader } from '@/components/ui/Dialog'
import { Kbd } from '@/components/ui/Kbd'

export interface ShortcutGroup {
  title: string
  keys: { keys: string[]; label: string }[]
}

interface ShortcutsDialogProps {
  open: boolean
  onOpenChange: (open: boolean) => void
  groups: ShortcutGroup[]
}

/** The "?" sheet: every shortcut of the view, grouped. */
export function ShortcutsDialog({ open, onOpenChange, groups }: ShortcutsDialogProps) {
  const { t } = useTranslation('memories')
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="w-110" aria-describedby={undefined}>
        <DialogHeader title={t('shortcuts.title')} />
        <DialogBody className="grid gap-5 pb-6">
          {groups.map((group) => (
            <section key={group.title}>
              <h3 className="mb-1.5 text-xs font-semibold text-fg-subtle">{group.title}</h3>
              <dl className="grid gap-1 text-sm">
                {group.keys.map((shortcut) => (
                  <div key={shortcut.label} className="flex items-center justify-between gap-4">
                    <dt className="text-fg">{shortcut.label}</dt>
                    <dd className="flex shrink-0 items-center gap-1">
                      {shortcut.keys.map((key) => (
                        <Kbd key={key}>{key}</Kbd>
                      ))}
                    </dd>
                  </div>
                ))}
              </dl>
            </section>
          ))}
        </DialogBody>
      </DialogContent>
    </Dialog>
  )
}
