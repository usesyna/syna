import L from 'leaflet'
import 'leaflet/dist/leaflet.css'
import './map.css'
import { useMutation } from '@tanstack/react-query'
import { MapPinOff } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useTranslation } from 'react-i18next'
import { errorMessage } from '@/api/errors'
import { useInstance } from '@/api/hooks'
import { Button } from '@/components/ui/Button'
import { EmptyState } from '@/components/ui/EmptyState'
import { Skeleton } from '@/components/ui/Skeleton'
import { useToast } from '@/lib/toast'
import { CellDisplay } from '../components/CellDisplay'
import { useDatabaseContext } from '../context'
import { parsePlace, placeText } from '../model/places'
import type { Row } from '../model/types'
import { cellValue, isEmptyValue } from '../model/values'
import { useViewControls } from '../viewContext'
import { searchPlaces } from './api'
import { groupPoints } from './groupPoints'
import { MAP_LIMIT, useMapRows } from './useMapRows'

const NEAR = 34
const CLOSEST = 18

interface Pin {
  row: Row
  lat: number
  lng: number
}

/** The map layout: the rows where their place is; those too close to tell apart share a pin. */
export function MapView() {
  const { t, i18n } = useTranslation('databases')
  const { database, canEdit, actions, openRow, cells } = useDatabaseContext()
  const { config, visible } = useViewControls()
  const maps = useInstance().data?.maps
  const notify = useToast()
  const prop =
    database.properties.find((item) => item.id === config.place_property) ??
    database.properties.find((item) => item.type === 'place')
  const { rows, loading, truncated } = useMapRows(prop)
  const { pins, lost } = useMemo(() => {
    const pins: Pin[] = []
    const lost: { row: Row; name: string }[] = []
    for (const row of prop ? rows : []) {
      const place = parsePlace(row.values[prop!.id])
      if (!place) continue
      if (place.lat === null || place.lng === null) lost.push({ row, name: place.name })
      else pins.push({ row, lat: place.lat, lng: place.lng })
    }
    return { pins, lost }
  }, [rows, prop])
  // The rows of the pin that was pressed, listed beside the map.
  const [chosen, setChosen] = useState<string[]>([])
  const shown = pins.filter((pin) => chosen.includes(pin.row.id))

  const locate = useMutation({
    mutationFn: async () => {
      let missed = 0
      for (const { row, name } of lost) {
        const [found] = await searchPlaces(database.id, name, i18n.language)
        if (found) await actions.editCell(row, prop!, placeText(name, found.lat, found.lng))
        else missed += 1
      }
      return missed
    },
    onSuccess: (missed) => {
      if (missed) notify({ title: t('map.missed', { count: missed }) })
    },
    onError: (error) => notify({ title: errorMessage(error), tone: 'error' }),
  })

  const pinLabel = useCallback(
    (group: Pin[]) =>
      group.length === 1
        ? group[0]!.row.title || t('untitled')
        : t('map.group', { count: group.length }),
    [t],
  )

  if (!prop || !maps)
    return (
      <div className="px-4 py-10 sm:px-0">
        <EmptyState
          titleAs="h2"
          title={t(maps ? 'map.setupTitle' : 'map.offTitle')}
          description={t(maps ? 'map.setup' : 'map.off')}
        />
      </div>
    )

  const details = visible.filter((item) => item.type !== 'title' && item.id !== prop.id)
  return (
    <div className="px-4 pt-1 pb-6 sm:px-0">
      {lost.length || truncated ? (
        <div className="mb-2 flex flex-wrap items-center gap-2 text-sm text-fg-muted">
          {truncated ? <span>{t('calendar.truncated', { count: MAP_LIMIT })}</span> : null}
          {lost.length ? (
            <>
              <MapPinOff aria-hidden className="size-3.5" />
              <span>{t('map.lost', { count: lost.length })}</span>
              {canEdit && maps.search ? (
                <Button
                  size="sm"
                  variant="secondary"
                  loading={locate.isPending}
                  onClick={() => locate.mutate()}
                >
                  {t('map.locate')}
                </Button>
              ) : null}
            </>
          ) : null}
        </div>
      ) : null}
      <div className="relative isolate overflow-hidden rounded-md border border-border">
        {loading ? (
          <Skeleton className="h-[65vh] min-h-80 rounded-none" />
        ) : (
          <Canvas
            label={t('map.label', { name: prop.name })}
            tiles={maps.tiles_url}
            attribution={maps.attribution}
            pins={pins}
            chosen={chosen}
            onChoose={setChosen}
            pinLabel={pinLabel}
          />
        )}
        {shown.length ? (
          <ul
            aria-label={t('map.chosen')}
            className="absolute top-2 right-2 z-[1000] max-h-[calc(100%-1rem)] w-72 max-w-[calc(100%-1rem)] divide-y divide-border overflow-y-auto rounded-md border border-border bg-raised shadow-pop"
          >
            {shown.map(({ row }) => (
              <li key={row.id} className="grid gap-1.5 p-3">
                <button
                  type="button"
                  data-database-row-id={row.id}
                  onClick={() => openRow(row)}
                  className="cursor-pointer text-left text-sm font-semibold break-words hover:underline"
                >
                  {row.icon ? <span aria-hidden>{row.icon} </span> : null}
                  {row.title || t('untitled')}
                </button>
                {[prop, ...details]
                  .filter((item) => !isEmptyValue(cellValue(row, item)))
                  .slice(0, 5)
                  .map((item) => (
                    <div key={item.id} className="min-w-0 text-sm">
                      <CellDisplay prop={item} value={cellValue(row, item)} ctx={cells} wrap />
                    </div>
                  ))}
              </li>
            ))}
          </ul>
        ) : null}
      </div>
    </div>
  )
}

function drawPin(map: L.Map, group: Pin[], onChoose: (ids: string[]) => void): L.Marker {
  const face = document.createElement('span')
  face.className = 'database-map-pin'
  if (group.length > 1) face.textContent = String(group.length)
  const marker = L.marker([group[0]!.lat, group[0]!.lng], {
    icon: L.divIcon({ html: face, className: 'database-map-marker', iconSize: [28, 28] }),
    riseOnHover: true,
  })
  marker.on('click', () => {
    const bounds = L.latLngBounds(group.map((pin) => [pin.lat, pin.lng]))
    const apart = !bounds.getSouthWest().equals(bounds.getNorthEast())
    if (group.length > 1 && apart && map.getZoom() < CLOSEST)
      map.fitBounds(bounds, { padding: [64, 64], maxZoom: CLOSEST })
    else onChoose(group.map((pin) => pin.row.id))
  })
  return marker
}

function Canvas({
  label,
  tiles,
  attribution,
  pins,
  chosen,
  onChoose,
  pinLabel,
}: {
  label: string
  tiles: string
  attribution: string
  pins: Pin[]
  chosen: string[]
  onChoose: (ids: string[]) => void
  pinLabel: (group: Pin[]) => string
}) {
  const frame = useRef<HTMLDivElement>(null)
  const map = useRef<L.Map | null>(null)
  const markers = useRef<L.LayerGroup | null>(null)
  const drawn = useRef(new Map<string, L.Marker>())
  const fitted = useRef(false)
  const [zoom, setZoom] = useState(2)

  useEffect(() => {
    const element = frame.current!
    // Leaflet focuses the map on every press: the page must not scroll from under the pointer.
    element.focus = (options) =>
      HTMLElement.prototype.focus.call(element, { ...options, preventScroll: true })
    const made = L.map(element, {
      center: [30, 10],
      zoom: 2,
      minZoom: 2,
      maxZoom: CLOSEST,
      worldCopyJump: true,
      // The page scrolls over the map; with Ctrl, a pinch or the buttons it zooms.
      scrollWheelZoom: false,
      attributionControl: false,
    })
    const credit = L.control.attribution({ prefix: false }).addTo(made)
    // Plain text from the operator: never markup.
    const text = document.createElement('span')
    text.textContent = attribution
    credit.addAttribution(text.innerHTML)
    L.tileLayer(tiles, { maxZoom: CLOSEST, referrerPolicy: 'origin' }).addTo(made)
    markers.current = L.layerGroup().addTo(made)
    made.on('zoomend', () => setZoom(made.getZoom()))
    made.on('click', () => onChoose([]))
    const wheel = (event: WheelEvent) => {
      if (!event.ctrlKey && !event.metaKey) return
      event.preventDefault()
      const at = made.mouseEventToContainerPoint(event)
      made.setZoomAround(at, made.getZoom() + (event.deltaY < 0 ? 1 : -1))
    }
    element.addEventListener('wheel', wheel, { passive: false })
    const observer = new ResizeObserver(() => made.invalidateSize())
    observer.observe(element)
    map.current = made
    return () => {
      observer.disconnect()
      element.removeEventListener('wheel', wheel)
      made.remove()
      map.current = null
      drawn.current = new Map()
      fitted.current = false
    }
  }, [tiles, attribution, onChoose])

  useEffect(() => {
    const made = map.current
    if (!made || fitted.current || !pins.length) return
    fitted.current = true
    made.fitBounds(L.latLngBounds(pins.map((pin) => [pin.lat, pin.lng])), {
      padding: [48, 48],
      maxZoom: 14,
      animate: false,
    })
  }, [pins])

  useEffect(() => {
    const made = map.current
    const layer = markers.current
    if (!made || !layer) return
    const placed = pins.map((pin) => {
      const { x, y } = made.project([pin.lat, pin.lng], zoom)
      return { ...pin, x, y }
    })
    // A pin that did not change stays: a press or the focus on it survives fresh rows.
    const kept = new Map<string, L.Marker>()
    for (const group of groupPoints(placed, NEAR)) {
      const first = group[0]!
      const key = group.map((pin) => `${pin.row.id}@${pin.lat},${pin.lng}`).join(' ')
      const marker = drawn.current.get(key) ?? drawPin(made, group, onChoose).addTo(layer)
      kept.set(key, marker)
      const element = marker.getElement()
      const name = pinLabel(group)
      element?.setAttribute('aria-label', name)
      element?.setAttribute('title', name)
      element?.firstElementChild?.classList.toggle('is-active', chosen.includes(first.row.id))
    }
    for (const [key, marker] of drawn.current) if (!kept.has(key)) marker.remove()
    drawn.current = kept
  }, [pins, zoom, chosen, onChoose, pinLabel])

  return (
    <div
      ref={frame}
      role="region"
      aria-label={label}
      className="database-map h-[65vh] min-h-80 bg-subtle"
    />
  )
}
