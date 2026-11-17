import { Check, Copy, Download } from 'lucide-react'
import { useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { Checkbox } from '@/components/ui/Checkbox'
import { downloadText, recoveryFileText } from './twoStep'

interface RecoveryCodesProps {
  codes: string[]
  email: string
  /** The button that leaves the step. It stays disabled until the person says they saved the codes. */
  doneLabel: ReactNode
  onDone: () => void
}

/**
 * The recovery codes, shown once. They can be copied or saved as a text file, and the way out is
 * a checkbox the person has to tick themselves: closing by accident would lose the codes.
 */
export function RecoveryCodes({ codes, email, doneLabel, onDone }: RecoveryCodesProps) {
  const { t, i18n } = useTranslation('account')
  const [saved, setSaved] = useState(false)
  const [copied, setCopied] = useState<'idle' | 'copied' | 'failed'>('idle')

  async function copy() {
    try {
      await navigator.clipboard.writeText(codes.join('\n'))
      setCopied('copied')
    } catch {
      setCopied('failed')
    }
  }

  function download() {
    downloadText(
      'syna-recovery-codes.txt',
      recoveryFileText({
        title: t('recovery.fileTitle'),
        account: t('recovery.fileAccount', { email }),
        created: t('recovery.fileCreated', {
          date: new Intl.DateTimeFormat(i18n.language, { dateStyle: 'long' }).format(new Date()),
        }),
        note: t('recovery.fileNote'),
        codes,
      }),
    )
  }

  return (
    <div className="grid gap-4">
      <ol
        aria-label={t('recovery.listLabel')}
        className="grid grid-cols-1 gap-x-6 gap-y-1.5 rounded-md border border-border bg-subtle px-4 py-3 font-mono text-md min-[420px]:grid-cols-2"
      >
        {codes.map((code, index) => (
          <li key={code} className="flex items-baseline gap-2 tabular-nums">
            <span aria-hidden className="w-5 text-right text-xs text-fg-subtle">
              {index + 1}
            </span>
            <span className="select-all">{code}</span>
          </li>
        ))}
      </ol>
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => void copy()}>
          {copied === 'copied' ? <Check aria-hidden /> : <Copy aria-hidden />}
          {copied === 'copied' ? t('recovery.copied') : t('recovery.copy')}
        </Button>
        <Button onClick={download}>
          <Download aria-hidden />
          {t('recovery.download')}
        </Button>
      </div>
      <p aria-live="polite" className="-mt-2 text-xs text-danger-text empty:hidden">
        {copied === 'failed' ? t('recovery.copyFailed') : ''}
      </p>
      <p className="text-sm text-fg-muted">{t('recovery.help')}</p>
      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-4">
        <Checkbox
          label={t('recovery.saved')}
          checked={saved}
          onCheckedChange={(checked) => setSaved(checked === true)}
        />
        <Button variant="primary" disabled={!saved} onClick={onDone}>
          {doneLabel}
        </Button>
      </div>
    </div>
  )
}
