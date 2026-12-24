import { useQuery } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Link } from 'react-router'
import { api, unwrap } from '@/api/client'
import type { Schemas } from '@/api/client'
import { LoadError } from '@/components/LoadError'
import { Checkbox } from '@/components/ui/Checkbox'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { serviceName, sourceName, useItemTypeName } from '@/features/databases/synced'

export type SyncedChoice = {
  connection_id: string
  item_types: string[]
  title: string
  level_rank: number
}
type Source = Schemas['SyncableSource']

/** Which source fills the new database, and with which of its items. */
export function SyncedSourceChoice({
  projectId,
  sourcesPath,
  onChange,
}: {
  projectId: string
  sourcesPath: string
  onChange: (choice: SyncedChoice | null) => void
}) {
  const { t } = useTranslation('pages')
  const typeName = useItemTypeName()
  const [chosen, setChosen] = useState<SyncedChoice | null>(null)
  // Another project or template starts from no choice.
  useEffect(() => () => onChange(null), [onChange])
  const sources = useQuery({
    queryKey: ['syncable-sources', projectId],
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/projects/{project_id}/syncable-sources', {
          params: { path: { project_id: projectId } },
        }),
      ),
  })
  const choose = (source: Source | undefined, types: string[]) => {
    const next = source
      ? {
          connection_id: source.connection_id,
          item_types: types,
          level_rank: source.level_rank ?? 0,
          title: `${serviceName(source)}: ${types.map(typeName).join(', ')}`,
        }
      : null
    setChosen(next)
    onChange(next?.item_types.length ? next : null)
  }
  if (sources.isPending) return <Skeleton className="h-24 w-full" />
  if (sources.isError) return <LoadError error={sources.error} onRetry={sources.refetch} />
  const source = sources.data.find((item) => item.connection_id === chosen?.connection_id)
  return (
    <div className="space-y-4 rounded-md border border-border bg-surface p-4 text-sm">
      <p className="text-fg-muted">{t('templates.synced.help')}</p>
      {sources.data.length === 0 ? (
        <p className="text-fg-muted">
          {t('templates.synced.none')}{' '}
          <Link to={sourcesPath} className="font-medium text-secondary-text underline">
            {t('templates.synced.open')}
          </Link>
        </p>
      ) : (
        <FormField label={t('templates.synced.source')}>
          <Select
            value={source?.connection_id ?? ''}
            onChange={(event) => {
              const next = sources.data.find((item) => item.connection_id === event.target.value)
              const types = Object.entries(next?.item_types ?? {})
              // Types that brought nothing so far do not count, unless there are no others.
              const filled = types.filter(([, count]) => count > 0)
              const likely = filled.length ? filled : types
              choose(next, likely.length === 1 ? likely.map(([type]) => type) : [])
            }}
          >
            <option value="" disabled>
              {t('templates.synced.choose')}
            </option>
            {sources.data.map((item) => (
              <option key={item.connection_id} value={item.connection_id}>
                {sourceName(item)}
              </option>
            ))}
          </Select>
        </FormField>
      )}
      {source ? (
        <fieldset className="space-y-2">
          <legend className="mb-1.5 font-medium">{t('templates.synced.types')}</legend>
          {Object.entries(source.item_types).map(([type, count]) => (
            <label key={type} className="flex cursor-pointer items-center gap-2">
              <Checkbox
                checked={chosen!.item_types.includes(type)}
                onCheckedChange={(checked) =>
                  choose(
                    source,
                    checked === true
                      ? [...chosen!.item_types, type]
                      : chosen!.item_types.filter((item) => item !== type),
                  )
                }
              />
              {typeName(type)}
              <span className="text-xs text-fg-subtle tabular-nums">{count}</span>
            </label>
          ))}
        </fieldset>
      ) : null}
    </div>
  )
}
