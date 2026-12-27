import { useQuery, useQueryClient } from '@tanstack/react-query'
import { FileUp, TriangleAlert } from 'lucide-react'
import { useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, ApiError, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { FormAlert } from '@/components/FormAlert'
import { Button } from '@/components/ui/Button'
import { Switch } from '@/components/ui/Checkbox'
import {
  Dialog,
  DialogBody,
  DialogClose,
  DialogContent,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { Select } from '@/components/ui/Input'
import { Skeleton } from '@/components/ui/Skeleton'
import { invalidateDatabase, invalidateRows } from '../api'
import { markIndexing } from '../live'
import { TypeIcon } from '../components/look'
import { useDatabaseContext } from '../context'
import { invalidatePages } from '@/features/pages/api'
import { useToast } from '@/lib/toast'

const SKIP = '__skip'
const MAX_BYTES = 5_000_000
// Unique across mounts: a preview still running for a closed dialog must not be reused.
let selections = 0

/**
 * Rows from a CSV file: pick the file, see how each column maps to a
 * property and what cannot be read, adjust, then import.
 */
export default function ImportDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation('databases')
  const { database, members } = useDatabaseContext()
  const queryClient = useQueryClient()
  const notify = useToast()
  const input = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<{ id: number; name: string; text: string } | null>(null)
  const [mapping, setMapping] = useState<Record<string, string | null>>({})
  // A name several members share, to the member it means.
  const [people, setPeople] = useState<Record<string, string>>({})
  const [createMissing, setCreateMissing] = useState(true)
  const [importing, setImporting] = useState(false)
  const [error, setError] = useState<unknown>(null)

  async function run(dryRun: boolean) {
    if (!file) return null
    return unwrap(
      api.POST('/api/v1/databases/{database_id}/import', {
        params: { path: { database_id: database.id } },
        body: { csv: file.text, mapping, create_missing: createMissing, people, dry_run: dryRun },
      }),
    )
  }

  const check = useQuery({
    queryKey: [
      'databases',
      database.id,
      'import-preview',
      file?.id,
      mapping,
      createMissing,
      people,
    ],
    queryFn: () => run(true),
    enabled: Boolean(file),
    gcTime: 0,
    staleTime: Infinity,
    retry: false,
    placeholderData: (previous) => previous,
  })
  const preview = file ? (check.data ?? null) : null
  const checking = check.isFetching

  async function choose(list: FileList | null) {
    const chosen = list?.[0]
    if (!chosen) return
    if (chosen.size > MAX_BYTES) {
      setError(new Error(t('csv.tooLarge')))
      return
    }
    setMapping({})
    setPeople({})
    setError(null)
    setFile({ id: ++selections, name: chosen.name, text: await chosen.text() })
  }

  async function submit() {
    setImporting(true)
    setError(null)
    try {
      const outcome = await run(false)
      void invalidateDatabase(queryClient, database.id)
      void invalidateRows(queryClient, database.id)
      void invalidatePages(queryClient)
      const created = outcome?.created ?? 0
      if (created > 0) markIndexing(database.id)
      notify({
        title: t('csv.imported', { count: created }),
        ...(created > 0 ? { description: t('csv.indexing') } : {}),
      })
      onClose()
    } catch (failure) {
      setError(failure)
      // Someone changed since the preview: read the file again, so the choice is offered anew.
      if (failure instanceof ApiError && String(failure.code).startsWith('database_property.')) {
        void check.refetch()
      }
    } finally {
      setImporting(false)
    }
  }

  const blocked = preview?.columns.some((column) => column.blocking_reason)
  // The members the server says a name can mean, as the people list knows them.
  const namesakes = (userIds: string[]) =>
    members.filter((member) => userIds.includes(member.user_id))
  const problems = preview?.columns.filter((column) => column.invalid > 0) ?? []

  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-160 flex-col">
        <DialogHeader title={t('csv.title')} />
        <DialogBody className="min-h-0 space-y-4 overflow-y-auto">
          <p>{t('csv.lead')}</p>
          <input
            ref={input}
            type="file"
            accept=".csv,text/csv"
            className="sr-only"
            aria-label={t('csv.choose')}
            onChange={(event) => void choose(event.target.files)}
          />
          <Button onClick={() => input.current?.click()}>
            <FileUp aria-hidden className="size-4" />
            {file ? t('csv.chooseAnother') : t('csv.choose')}
          </Button>
          {file ? <p className="text-sm text-fg-subtle">{file.name}</p> : null}
          {check.error ? <FormAlert>{errorMessage(check.error)}</FormAlert> : null}
          {error ? (
            <FormAlert>
              {error instanceof Error && !('status' in error) ? error.message : errorMessage(error)}
            </FormAlert>
          ) : null}
          {checking && !preview ? (
            <div aria-busy className="grid gap-2">
              <span className="sr-only">{t('csv.checking')}</span>
              <Skeleton className="w-2/3" />
              <Skeleton className="w-1/2" />
            </div>
          ) : null}
          {preview ? (
            <>
              <p className="font-medium text-fg" aria-live="polite">
                {t('csv.rows', { count: preview.rows })}
              </p>
              <Switch
                checked={createMissing}
                onCheckedChange={setCreateMissing}
                label={t('csv.createMissing')}
                className="text-sm"
              />
              <div className="overflow-x-auto rounded-md border border-border">
                <table className="w-full text-sm">
                  <caption className="sr-only">{t('csv.mapping')}</caption>
                  <thead className="bg-subtle text-xs text-fg-subtle">
                    <tr>
                      <th scope="col" className="px-3 py-2 text-left font-semibold">
                        {t('csv.column')}
                      </th>
                      <th scope="col" className="px-3 py-2 text-left font-semibold">
                        {t('csv.property')}
                      </th>
                      <th scope="col" className="px-3 py-2 text-left font-semibold">
                        {t('csv.notes')}
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {preview.columns.map((column) => (
                      <tr key={column.name} className="border-t border-border align-top">
                        <th scope="row" className="px-3 py-2 text-left font-medium text-fg">
                          {column.name}
                        </th>
                        <td className="px-3 py-1.5">
                          <Select
                            aria-label={t('csv.mapColumn', { name: column.name })}
                            value={
                              mapping[column.name] === null
                                ? SKIP
                                : (mapping[column.name] ??
                                  column.property_id ??
                                  (column.action === 'create' ? '' : SKIP))
                            }
                            onChange={(event) =>
                              setMapping((current) => ({
                                ...current,
                                [column.name]:
                                  event.target.value === SKIP
                                    ? null
                                    : event.target.value || undefined!,
                              }))
                            }
                            className="min-w-44 [&_select]:h-(--control-sm) [&_select]:text-sm"
                          >
                            {column.action === 'create' ? (
                              <option value="">
                                {t('csv.newProperty', {
                                  name: column.property_name ?? column.name,
                                })}
                              </option>
                            ) : null}
                            {database.properties
                              .filter(
                                (prop) =>
                                  ![
                                    'formula',
                                    'rollup',
                                    'created_time',
                                    'created_by',
                                    'last_edited_time',
                                    'last_edited_by',
                                    'unique_id',
                                  ].includes(prop.type),
                              )
                              .map((prop) => (
                                <option key={prop.id} value={prop.id}>
                                  {prop.name}
                                </option>
                              ))}
                            <option value={SKIP}>{t('csv.skip')}</option>
                          </Select>
                        </td>
                        <td className="px-3 py-2 text-xs text-fg-muted">
                          {column.type && column.action !== 'skip' ? (
                            <span className="mr-2 inline-flex items-center gap-1">
                              <TypeIcon type={column.type} />
                              {t(`types.${column.type}`)}
                            </span>
                          ) : null}
                          {column.blocking_reason ? (
                            <span className="block text-warning-text">
                              {errorMessage(new ApiError(422, column.blocking_reason))}{' '}
                              {column.ambiguous_people.some(
                                (entry) => namesakes(entry.user_ids).length,
                              )
                                ? t('csv.chooseFixOrSkip')
                                : t('csv.fixOrSkip')}
                            </span>
                          ) : null}
                          {column.ambiguous_people.map(({ name, user_ids }) => {
                            const choices = namesakes(user_ids)
                            return choices.length ? (
                              <Select
                                key={name}
                                aria-label={t('csv.choosePerson', { name })}
                                value={
                                  choices.some((member) => member.user_id === people[name])
                                    ? people[name]
                                    : ''
                                }
                                onChange={(event) =>
                                  setPeople((current) => ({
                                    ...current,
                                    [name]: event.target.value,
                                  }))
                                }
                                className="mt-1.5 min-w-44 [&_select]:h-(--control-sm) [&_select]:text-sm"
                              >
                                <option value="" disabled>
                                  {t('csv.choosePerson', { name })}
                                </option>
                                {choices.map((member) => (
                                  <option key={member.user_id} value={member.user_id}>
                                    {member.name} ({member.email})
                                  </option>
                                ))}
                              </Select>
                            ) : null
                          })}
                          {column.blocking_reason ? null : column.invalid ? (
                            <span className="inline-flex items-center gap-1 text-warning-text">
                              <TriangleAlert aria-hidden className="size-3" />
                              {t('csv.invalid', { count: column.invalid })}
                            </span>
                          ) : null}
                          {column.new_options.length ? (
                            <span className="block">
                              {t('csv.newOptions', {
                                names: column.new_options.slice(0, 5).join(', '),
                                count: column.new_options.length,
                              })}
                            </span>
                          ) : null}
                          {column.action === 'skip' && column.reason ? (
                            <span className="block">{t('csv.unsupported')}</span>
                          ) : null}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              {!blocked && problems.length ? (
                <p className="text-sm text-warning-text">
                  {t('csv.problems', { count: problems.length })}
                </p>
              ) : null}
            </>
          ) : null}
        </DialogBody>
        <DialogFooter>
          <DialogClose asChild>
            <Button>{t('cancel')}</Button>
          </DialogClose>
          <Button
            variant="primary"
            loading={importing}
            disabled={!preview || !preview.rows || checking || blocked}
            onClick={() => void submit()}
          >
            {preview ? t('csv.importRows', { count: preview.rows }) : t('csv.import')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
