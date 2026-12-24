import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Check } from 'lucide-react'
import type { ReactNode } from 'react'
import { useEffect, useId } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { errorMessage } from '@/api/errors'
import { queryKeys, useInstance } from '@/api/hooks'
import type { InstanceInfo } from '@/api/hooks'
import { ListLoading } from '@/components/ListLoading'
import { LoadError } from '@/components/LoadError'
import { SegmentedControl } from '@/components/ui/SegmentedControl'
import { rowPageLayouts, useDisplayName } from '@/features/pages/page/display'
import type { RowPageLayout } from '@/features/pages/page/display'
import { databaseKeys } from '@/features/databases/api'
import { pageKeys } from '@/features/pages/api'
import { cn } from '@/lib/cn'
import { applyFontPair, FONT_PAIRS, loadFontPair } from '@/lib/fontPair'
import type { FontPair } from '@/lib/fontPair'
import { applyPalette, PALETTES } from '@/lib/palette'
import type { Palette } from '@/lib/palette'
import { useToast } from '@/lib/toast'
import { AdminPage } from './AdminPage'

/** How the instance looks for everyone on it, one section per choice. */
export function AppearancePage() {
  const { t } = useTranslation('admin')
  return (
    <AdminPage title={t('appearance.title')} lead={t('appearance.lead')}>
      <div className="grid gap-10">
        <Section title={t('appearance.colour.title')} lead={t('appearance.colour.lead')}>
          <PalettePicker />
        </Section>
        <Section title={t('appearance.font.title')} lead={t('appearance.font.lead')}>
          <FontPicker />
        </Section>
        <Section title={t('appearance.rows.title')} lead={t('appearance.rows.lead')}>
          <RowLayoutPicker />
        </Section>
      </div>
    </AdminPage>
  )
}

function Section({ title, lead, children }: { title: string; lead: string; children: ReactNode }) {
  const id = useId()
  return (
    <section aria-labelledby={id}>
      <h2 id={id} className="font-display text-xl font-semibold tracking-heading">
        {title}
      </h2>
      <p className="mt-1 mb-4 text-fg-muted">{lead}</p>
      {children}
    </section>
  )
}

function PalettePicker() {
  const { t } = useTranslation('admin')
  const instance = useInstance()
  const queryClient = useQueryClient()
  const notify = useToast()
  const name = useId()
  const save = useMutation({
    mutationFn: (palette: Palette) =>
      unwrap(api.PATCH('/api/v1/instance/settings', { body: { palette } })),
    onSuccess: ({ palette }) => {
      queryClient.setQueryData<InstanceInfo>(queryKeys.instance, (current) =>
        current ? { ...current, palette } : current,
      )
      applyPalette(palette)
      notify({ title: t('appearance.colour.saved', { name: t(`appearance.palettes.${palette}`) }) })
    },
    onError: (error) => notify({ tone: 'error', title: errorMessage(error) }),
  })

  if (instance.isPending) return <ListLoading rows={2} />
  if (instance.isError) return <LoadError error={instance.error} onRetry={instance.refetch} />
  const current = save.isPending ? save.variables : instance.data.palette

  return (
    <div
      role="radiogroup"
      aria-label={t('appearance.colour.title')}
      aria-busy={save.isPending}
      className="grid grid-cols-2 gap-3 sm:grid-cols-3"
    >
      {PALETTES.map((palette) => (
        <label
          key={palette}
          className={cn(
            'grid cursor-pointer gap-2 rounded-md border border-border bg-surface p-2',
            'transition-colors duration-(--duration-fast) ease-out hover:border-border-strong',
            'has-checked:border-secondary has-checked:bg-secondary-soft',
            'has-disabled:cursor-progress',
            'has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-focus',
          )}
        >
          <input
            type="radio"
            name={name}
            value={palette}
            checked={current === palette}
            disabled={save.isPending}
            onChange={() => save.mutate(palette)}
            className="sr-only"
          />
          <span aria-hidden className="grid grid-cols-2 overflow-hidden rounded-sm">
            <Swatch palette={palette} theme="light" />
            <Swatch palette={palette} theme="dark" />
          </span>
          <span className="flex items-center justify-between gap-2 px-0.5 text-sm font-medium">
            {t(`appearance.palettes.${palette}`)}
            {current === palette ? (
              <Check aria-hidden className="size-4 text-secondary-text" />
            ) : null}
          </span>
        </label>
      ))}
    </div>
  )
}

/** A small screen in the palette and theme: paper on the canvas, a line of text, a button. */
function Swatch({ palette, theme }: { palette: Palette; theme: 'light' | 'dark' }) {
  return (
    <span
      data-palette-preview={palette}
      data-theme={theme}
      className="grid gap-1.5 bg-canvas p-2 text-fg"
    >
      <span className="grid gap-1 rounded-xs bg-surface p-1.5 shadow-control">
        <span className="h-1 w-4/5 rounded-full bg-fg-muted" />
        <span className="h-1 w-3/5 rounded-full bg-border-strong" />
        <span className="mt-0.5 flex gap-1">
          <span className="h-2.5 w-6 rounded-xs bg-secondary" />
          <span className="h-2.5 w-4 rounded-xs bg-secondary-soft" />
        </span>
      </span>
    </span>
  )
}

function FontPicker() {
  const { t } = useTranslation('admin')
  const instance = useInstance()
  const queryClient = useQueryClient()
  const notify = useToast()
  const name = useId()
  const save = useMutation({
    mutationFn: (fontPair: FontPair) =>
      unwrap(api.PATCH('/api/v1/instance/settings', { body: { font_pair: fontPair } })),
    onSuccess: ({ font_pair }) => {
      queryClient.setQueryData<InstanceInfo>(queryKeys.instance, (current) =>
        current ? { ...current, font_pair } : current,
      )
      applyFontPair(font_pair)
      notify({
        title: t('appearance.font.saved', { name: t(`appearance.fonts.${font_pair}.name`) }),
      })
    },
    onError: (error) => notify({ tone: 'error', title: errorMessage(error) }),
  })

  // The previews need every pair, so this page, and only this page, fetches them all.
  useEffect(() => {
    for (const pair of FONT_PAIRS) void loadFontPair(pair).catch(() => undefined)
  }, [])

  if (instance.isPending) return <ListLoading rows={2} />
  if (instance.isError) return <LoadError error={instance.error} onRetry={instance.refetch} />
  const current = save.isPending ? save.variables : instance.data.font_pair

  return (
    <div
      role="radiogroup"
      aria-label={t('appearance.font.title')}
      aria-busy={save.isPending}
      className="grid gap-3 sm:grid-cols-2"
    >
      {FONT_PAIRS.map((pair) => (
        <label
          key={pair}
          className={cn(
            'grid cursor-pointer content-start gap-2 rounded-md border border-border bg-surface p-3',
            'transition-colors duration-(--duration-fast) ease-out hover:border-border-strong',
            'has-checked:border-secondary has-checked:bg-secondary-soft',
            'has-disabled:cursor-progress',
            'has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-focus',
          )}
        >
          <input
            type="radio"
            name={name}
            value={pair}
            checked={current === pair}
            disabled={save.isPending}
            onChange={() => save.mutate(pair)}
            className="sr-only"
          />
          <span className="flex items-center justify-between gap-2 text-sm font-medium">
            <span>
              {t(`appearance.fonts.${pair}.name`)}
              <span className="ml-2 font-normal text-fg-muted">
                {t(`appearance.fonts.${pair}.families`)}
              </span>
            </span>
            {current === pair ? <Check aria-hidden className="size-4 text-secondary-text" /> : null}
          </span>
          <span data-font-preview={pair} className="grid gap-1 text-fg">
            <span className="font-display text-2xl leading-tight font-semibold tracking-heading">
              {t('appearance.font.sampleHeading')}
            </span>
            <span className="text-md text-fg-muted">{t('appearance.font.sampleText')}</span>
          </span>
        </label>
      ))}
    </div>
  )
}

function RowLayoutPicker() {
  const { t } = useTranslation('admin')
  const nameOf = useDisplayName()
  const instance = useInstance()
  const queryClient = useQueryClient()
  const notify = useToast()
  const save = useMutation({
    mutationFn: (layout: RowPageLayout) =>
      unwrap(api.PATCH('/api/v1/instance/settings', { body: { page_layout: layout } })),
    onSuccess: ({ page_layout }) => {
      queryClient.setQueryData<InstanceInfo>(queryKeys.instance, (current) =>
        current ? { ...current, page_layout } : current,
      )
      // The pages and databases read so far say what they follow.
      void queryClient.invalidateQueries({ queryKey: pageKeys.all })
      void queryClient.invalidateQueries({ queryKey: databaseKeys.all })
      notify({ title: t('appearance.rows.saved') })
    },
    onError: (error) => notify({ tone: 'error', title: errorMessage(error) }),
  })

  if (instance.isPending) return <ListLoading rows={1} />
  if (instance.isError) return <LoadError error={instance.error} onRetry={instance.refetch} />

  return (
    <SegmentedControl
      className="w-fit max-w-full"
      label={t('appearance.rows.title')}
      options={rowPageLayouts.map((layout) => ({
        value: layout,
        label: nameOf('page_layout', layout),
      }))}
      value={save.isPending ? save.variables : instance.data.page_layout}
      disabled={save.isPending}
      onValueChange={(layout) => save.mutate(layout)}
    />
  )
}
