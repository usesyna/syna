import { Command } from 'cmdk'
import { useContext, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { TypeIcon } from '../components/look'
import { useCanEditView, useDatabaseContext } from '../context'
import { PICKABLE_TYPES } from '../model/types'
import type { Property, PropertyType } from '../model/types'
import { ViewControlsContext } from '../viewContext'
import { NEEDS_SETUP } from './PropertyDialog'

/** Where a property new in the database goes in a view that keeps its own order. */
export function usePlaceInView() {
  const { actions } = useDatabaseContext()
  const canEditView = useCanEditView()
  const controls = useContext(ViewControlsContext)
  return (prop: Property, viewBeforeId: string | null) => {
    // A view its reader cannot change shows the property where the database puts it.
    if (!controls || !canEditView) return
    void actions.updateView(controls.view.id, {
      set_property_visibility: { property_id: prop.id, visible: true, before_id: viewBeforeId },
    })
  }
}

export interface PropertySetup {
  type: PropertyType
  name: string
  beforeId: string | null
  viewBeforeId: string | null
}

interface AddPropertyProps {
  /** The property the new one goes before; null places it last. */
  beforeId?: string | null
  /** Where it goes in the order of the view, if the view has its own. */
  viewBeforeId?: string | null
  onDone: (prop: Property | null) => void
  /** Relations, rollups and formulas continue in the settings dialog. */
  onSetup: (setup: PropertySetup) => void
}

/** Name a property and pick its type; types that need settings continue in a dialog. */
export function AddProperty({
  beforeId = null,
  viewBeforeId = null,
  onDone,
  onSetup,
}: AddPropertyProps) {
  const { t } = useTranslation('databases')
  const { actions, database } = useDatabaseContext()
  const placeInView = usePlaceInView()
  const [name, setName] = useState('')

  function uniqueName(base: string): string {
    const taken = new Set(database.properties.map((prop) => prop.name.toLocaleLowerCase()))
    if (!taken.has(base.toLocaleLowerCase())) return base
    for (let index = 2; ; index += 1) {
      const candidate = `${base} ${index}`
      if (!taken.has(candidate.toLocaleLowerCase())) return candidate
    }
  }

  async function choose(type: PropertyType) {
    const chosen = uniqueName(name.trim() || t(`types.${type}`))
    if (NEEDS_SETUP.has(type)) {
      onSetup({ type, name: chosen, beforeId, viewBeforeId })
      return
    }
    const prop = await actions.addProperty({
      name: chosen,
      type,
      config: {},
      before_id: beforeId,
    })
    if (prop) placeInView(prop, viewBeforeId)
    onDone(prop)
  }

  return (
    <Command label={t('property.add')} loop className="w-64">
      <div className="border-b border-border p-1.5">
        <input
          autoFocus
          aria-label={t('property.name')}
          value={name}
          maxLength={100}
          placeholder={t('property.namePlaceholder')}
          onChange={(event) => setName(event.target.value)}
          className="h-(--control-sm) w-full rounded-sm border border-border-control bg-surface px-2 text-sm caret-accent outline-none focus-visible:border-focus"
        />
      </div>
      <p className="px-3 pt-2 pb-1 text-xs font-semibold text-fg-subtle">{t('property.type')}</p>
      <Command.List className="max-h-72 overflow-y-auto px-1 pb-1">
        {PICKABLE_TYPES.filter(
          (type) => type !== 'sub_pages' || !database.properties.some((prop) => prop.type === type),
        ).map((type) => (
          <Command.Item
            key={type}
            value={type}
            aria-label={t(`types.${type}`)}
            keywords={[t(`types.${type}`)]}
            onSelect={() => void choose(type)}
            className="flex min-h-(--row-height) cursor-pointer items-center gap-2 rounded-md px-2 py-1 text-sm font-medium select-none data-[selected=true]:bg-glass-accent [&>svg]:shrink-0 [&>svg]:text-fg-subtle"
          >
            <TypeIcon type={type} />
            <span>
              {t(`types.${type}`)}
              {type === 'sub_pages' || type === 'page' ? (
                <span className="block text-xs font-normal text-fg-subtle">
                  {t(type === 'page' ? 'pageType.description' : 'subpages.description')}
                </span>
              ) : null}
            </span>
          </Command.Item>
        ))}
      </Command.List>
    </Command>
  )
}
