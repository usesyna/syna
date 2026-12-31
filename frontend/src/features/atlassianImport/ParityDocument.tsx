import { Download } from 'lucide-react'
import { useTranslation } from 'react-i18next'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { Spinner } from '@/components/ui/Spinner'
import { parityUrl, useMakeParity } from './api'
import type { AtlassianImport } from './api'
import { headingClasses } from './model'
import { atlassianErrorMessage } from './words'

/** The signed document that counts again what came in: made after the import, unless whoever
 * ran it chose to do without. */
export function ParityDocument({ row }: { row: AtlassianImport }) {
  const { t } = useTranslation('atlassianImport')
  const make = useMakeParity(row.id)
  if (row.parity === 'none') return null
  return (
    <section aria-labelledby="parity" className="grid justify-items-start gap-3">
      <h2 id="parity" className={headingClasses}>
        {t('parity.title')}
      </h2>
      <p className="max-w-(--measure) text-sm text-fg-muted">{t('parity.help')}</p>
      {row.parity === 'ready' ? (
        <Button asChild>
          <a href={parityUrl(row.id)} download>
            <Download aria-hidden />
            {t('parity.download')}
          </a>
        </Button>
      ) : row.parity === 'making' ? (
        <p role="status" className="inline-flex items-center gap-2 text-sm text-fg-muted">
          <Spinner className="size-3.5" />
          {t('parity.making')}
        </p>
      ) : (
        <>
          <FormAlert>
            {make.error ? atlassianErrorMessage(make.error) : t('parity.failed')}
          </FormAlert>
          <Button loading={make.isPending} onClick={() => make.mutate()}>
            {t('parity.again')}
          </Button>
        </>
      )}
    </section>
  )
}
