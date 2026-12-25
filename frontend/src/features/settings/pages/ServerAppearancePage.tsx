import { useQueryClient } from '@tanstack/react-query'
import { useEffect } from 'react'
import { useTranslation } from 'react-i18next'
import { useInstance } from '@/api/hooks'
import { databaseKeys } from '@/features/databases/api'
import { pageKeys } from '@/features/pages/api'
import { rowPageLayouts } from '@/features/pages/page/display'
import type { RowPageLayout } from '@/features/pages/page/display'
import { applyFontPair, FONT_PAIRS, loadFontPair } from '@/lib/fontPair'
import type { FontPair } from '@/lib/fontPair'
import { applyPalette, PALETTES } from '@/lib/palette'
import type { Palette } from '@/lib/palette'
import { useSaveLine } from '../lines/context'
import { Choices, Help } from '../lines/controls'
import { Advanced, Line, Section } from '../lines/Line'
import { useLineName } from '../lines/names'
import { PictureChoices } from '../lines/pictures'
import { SettingsPage } from '../lines/SettingsPage'
import { useChangeInstance } from './instance'
import { LineFailed } from './pieces'

/** How Syna looks for everyone on the server. */
export default function ServerAppearancePage() {
  return (
    <SettingsPage page="server.appearance" start="server.palette">
      <Section>
        <PaletteLine />
        <FontLine />
      </Section>
      <Advanced>
        <RowFieldsLine />
      </Advanced>
    </SettingsPage>
  )
}

function PaletteLine() {
  const { t } = useTranslation('settings')
  const label = useLineName()('server.palette')
  const instance = useInstance()
  const change = useChangeInstance()
  const { save, saving } = useSaveLine('server.palette')
  if (instance.isError && !instance.data) return <LineFailed id="server.palette" query={instance} />
  const now = instance.data?.palette
  const paint = async (palette: Palette) => {
    applyPalette((await change({ palette })).palette)
  }
  return (
    <Line
      id="server.palette"
      value={
        now && (
          <span className="flex items-center gap-2">
            <span
              aria-hidden
              data-palette-preview={now}
              data-theme="light"
              className="grid h-4.5 w-7.5 grid-cols-2 overflow-hidden rounded-xs shadow-[0_0_0_1px_var(--color-border-strong)]"
            >
              <span className="bg-canvas" />
              <span className="bg-secondary" />
            </span>
            {t(`serverAppearance.palettes.${now}`)}
          </span>
        )
      }
    >
      {now ? (
        <PictureChoices<Palette>
          label={label}
          value={now}
          disabled={saving}
          className="max-w-none grid-cols-3"
          // Open, so that one can try a few before leaving.
          onChoose={(next) =>
            void save(() => paint(next), { undo: () => paint(now), keepOpen: true })
          }
          options={PALETTES.map((value) => ({
            value,
            label: t(`serverAppearance.palettes.${value}`),
            picture: (
              <span className="grid h-full grid-cols-2">
                <Swatch palette={value} theme="light" />
                <Swatch palette={value} theme="dark" />
              </span>
            ),
          }))}
        />
      ) : null}
    </Line>
  )
}

/** A button on paper on the canvas, in the colours of a palette. */
function Swatch({ palette, theme }: { palette: Palette; theme: 'light' | 'dark' }) {
  return (
    <span
      data-palette-preview={palette}
      data-theme={theme}
      className="grid place-items-center bg-canvas"
    >
      <span className="grid h-8 w-3/5 place-items-center rounded-xs bg-surface">
        <span className="h-2.5 w-3/5 rounded-xs bg-secondary" />
      </span>
    </span>
  )
}

function FontLine() {
  const { t } = useTranslation('settings')
  const instance = useInstance()
  const { save, saving } = useSaveLine('server.font')
  const change = useChangeInstance()
  if (instance.isError && !instance.data) return <LineFailed id="server.font" query={instance} />
  const now = instance.data?.font_pair
  const write = async (pair: FontPair) => {
    applyFontPair((await change({ font_pair: pair })).font_pair)
  }
  return (
    <Line id="server.font" value={now && t(`serverAppearance.fonts.${now}`)}>
      {now ? (
        <FontSamples
          value={now}
          disabled={saving}
          onChoose={(next) =>
            void save(() => write(next), { undo: () => write(now), keepOpen: true })
          }
        />
      ) : null}
    </Line>
  )
}

function FontSamples({
  value,
  disabled,
  onChoose,
}: {
  value: FontPair
  disabled: boolean
  onChoose: (value: FontPair) => void
}) {
  const { t } = useTranslation('settings')
  const label = useLineName()('server.font')
  // The samples need every font: they are fetched only here, when the line opens.
  useEffect(() => {
    for (const pair of FONT_PAIRS) void loadFontPair(pair).catch(() => undefined)
  }, [])
  return (
    <Choices<FontPair>
      label={label}
      value={value}
      disabled={disabled}
      onChoose={onChoose}
      options={FONT_PAIRS.map((pair) => ({
        value: pair,
        label: (
          <span data-font-preview={pair}>
            <span className="font-display text-xl leading-none font-semibold">
              {t(`serverAppearance.fonts.${pair}`)}
            </span>
          </span>
        ),
        hint: (
          <span data-font-preview={pair} className="font-sans">
            {t(`serverAppearance.fonts.${pair}Hint`)}
          </span>
        ),
      }))}
    />
  )
}

function RowFieldsLine() {
  const { t } = useTranslation('settings')
  const label = useLineName()('server.rowFields')
  const queryClient = useQueryClient()
  const instance = useInstance()
  const change = useChangeInstance()
  const { save, saving } = useSaveLine('server.rowFields')
  if (instance.isError && !instance.data)
    return <LineFailed id="server.rowFields" query={instance} />
  const now = instance.data?.page_layout
  const place = async (layout: RowPageLayout) => {
    await change({ page_layout: layout })
    // The pages and tables read so far say what they follow.
    void queryClient.invalidateQueries({ queryKey: pageKeys.all })
    void queryClient.invalidateQueries({ queryKey: databaseKeys.all })
  }
  return (
    <Line id="server.rowFields" value={now && t(`serverAppearance.rowFields.${now}`)}>
      {now ? (
        <div className="grid gap-2">
          <Choices<RowPageLayout>
            label={label}
            value={now}
            disabled={saving}
            onChoose={(next) => void save(() => place(next), { undo: () => place(now) })}
            options={rowPageLayouts.map((value) => ({
              value,
              label: t(`serverAppearance.rowFields.${value}`),
            }))}
          />
          <Help>{t('serverAppearance.rowFields.help')}</Help>
        </div>
      ) : null}
    </Line>
  )
}
