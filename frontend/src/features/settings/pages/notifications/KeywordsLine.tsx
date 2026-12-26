import { X } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input } from '@/components/ui/Input'
import { useUpdateSettings } from '@/features/notifications/api'
import type { Settings } from '@/features/notifications/api'
import { useSaveLine } from '../../lines/context'
import { Help } from '../../lines/controls'
import { Line } from '../../lines/Line'
import { joinNames } from '../../lines/names'
import { touch } from '../pieces'

const MOST = 50
const good = (word: string) => word.length >= 2 && word.length <= 60 && /[\p{L}\p{N}]/u.test(word)

/** The words that notify the person when someone writes them in one of their conversations. */
export function KeywordsLine({ settings }: { settings: Settings }) {
  const { t, i18n } = useTranslation('settings')
  const { save, saving } = useSaveLine('you.keywords')
  const { mutateAsync } = useUpdateSettings()
  const [text, setText] = useState('')
  const [problem, setProblem] = useState(false)
  const words = settings.keywords
  const change = (keywords: string[]) =>
    save(() => mutateAsync({ keywords }), {
      undo: () => mutateAsync({ keywords: words }),
      keepOpen: true,
    })
  const value = words.length
    ? words.length > 6
      ? `${words.slice(0, 5).join(', ')}, +${words.length - 5}`
      : joinNames(words, i18n.language)
    : t('youNotifications.keywords.none')

  return (
    <Line id="you.keywords" value={value}>
      <div className="grid gap-3">
        {words.length ? (
          <ul aria-label={t('youNotifications.keywords.list')} className="flex flex-wrap gap-1.5">
            {words.map((word) => (
              <li
                key={word}
                className="flex min-h-7 max-w-full items-center rounded-md border border-border bg-raised pl-2.5 text-sm max-[760px]:min-h-11"
              >
                <span className="truncate">{word}</span>
                <button
                  type="button"
                  disabled={saving}
                  aria-label={t('youNotifications.keywords.remove', { word })}
                  className="grid size-7 shrink-0 cursor-pointer place-items-center rounded-md text-fg-muted outline-none hover:text-fg focus-visible:shadow-focus disabled:cursor-default max-[760px]:size-11"
                  onClick={() => void change(words.filter((other) => other !== word))}
                >
                  <X aria-hidden className="size-3.5" />
                </button>
              </li>
            ))}
          </ul>
        ) : null}
        {words.length >= MOST ? (
          <Help>{t('youNotifications.keywords.full', { count: words.length })}</Help>
        ) : (
          <form
            noValidate
            className="max-w-110"
            onSubmit={(event) => {
              event.preventDefault()
              const word = text.trim().replace(/\s+/g, ' ')
              setProblem(!good(word))
              if (good(word))
                void change([...words, word]).then((saved) => {
                  if (saved) setText('')
                })
            }}
          >
            <FormField
              label={t('youNotifications.keywords.add')}
              error={problem ? t('youNotifications.keywords.problem') : undefined}
            >
              <span className="flex items-center gap-2">
                <Input
                  aria-label={t('youNotifications.keywords.add')}
                  value={text}
                  maxLength={60}
                  autoComplete="off"
                  className="max-[760px]:h-11"
                  onChange={(event) => {
                    setText(event.target.value)
                    setProblem(false)
                  }}
                />
                <Button type="submit" variant="primary" className={touch} loading={saving}>
                  {t('youNotifications.keywords.addButton')}
                </Button>
              </span>
            </FormField>
          </form>
        )}
        <Help>{t('youNotifications.keywords.help')}</Help>
      </div>
    </Line>
  )
}
