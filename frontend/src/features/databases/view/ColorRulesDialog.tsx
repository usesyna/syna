import { ArrowUp, Plus } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { Button, IconButton } from '@/components/ui/Button'
import {
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
} from '@/components/ui/Dialog'
import { Select } from '@/components/ui/Input'
import { cn } from '@/lib/cn'
import { OPTION_SWATCH } from '../components/look'
import { useDatabaseContext } from '../context'
import { defaultLeaf, leafFits, OPERATORS } from '../model/filters'
import { OPTION_COLORS } from '../model/types'
import type { ColorRule, FilterLeaf, OptionColor, Property } from '../model/types'
import { useViewControls } from '../viewContext'
import { Condition } from './FilterBuilder'

const MAX_RULES = 20
const ROW_COLORS = OPTION_COLORS.filter((color) => color !== 'default')

/** Colors never name related rows: conditions on them only ask whether there are any. */
function colorOperators(prop: Property): readonly string[] {
  return ['relation', 'page', 'mention', 'rollup'].includes(prop.type)
    ? ['is_empty', 'is_not_empty']
    : OPERATORS[prop.type]
}

function usable(prop: Property | undefined, leaf: FilterLeaf): FilterLeaf {
  return prop && !colorOperators(prop).includes(leaf.operator)
    ? { property: leaf.property, operator: 'is_empty', value: null }
    : leaf
}

/** The conditional colors of a view: the first condition a row meets decides. */
export function ColorRulesDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation('databases')
  const { database } = useDatabaseContext()
  const controls = useViewControls()
  const [rules, setRules] = useState<ColorRule[]>(controls.saved.colors)
  const properties = database.properties.filter((prop) => colorOperators(prop).length)
  const propOf = (id: string) => properties.find((prop) => prop.id === id)
  const update = (index: number, patch: Partial<ColorRule>) =>
    setRules(rules.map((rule, i) => (i === index ? { ...rule, ...patch } : rule)))
  const add = () => {
    const prop = properties.find((item) => item.type !== 'title') ?? properties[0]
    if (!prop) return
    const leaf = usable(prop, defaultLeaf(prop))
    setRules([...rules, { ...leaf, color: 'yellow', target: null }])
  }
  const complete = rules.every((rule) => leafFits(propOf(rule.property), rule))
  return (
    <Dialog open onOpenChange={(open) => (open ? null : onClose())}>
      <DialogContent className="flex max-h-[calc(var(--screen)-2rem)] w-160 flex-col">
        <DialogHeader title={t('coloring.title')} />
        <DialogBody className="min-h-0 overflow-y-auto">
          <DialogDescription>{t('coloring.help')}</DialogDescription>
          <ol className="grid gap-3">
            {rules.map((rule, index) => (
              <li
                key={index}
                aria-label={t('coloring.rule', { number: index + 1 })}
                className="grid gap-2 rounded-md border border-border p-2.5"
              >
                <Condition
                  leaf={rule}
                  properties={properties}
                  operatorsOf={colorOperators}
                  onChange={(leaf) => {
                    const { property, operator, value } = usable(propOf(leaf.property), leaf)
                    update(index, { property, operator, value })
                  }}
                  onRemove={() => setRules(rules.filter((_, i) => i !== index))}
                />
                <div className="flex flex-wrap items-center gap-1.5">
                  <div role="radiogroup" aria-label={t('property.color')} className="flex gap-1">
                    {ROW_COLORS.map((color) => (
                      <button
                        key={color}
                        type="button"
                        role="radio"
                        aria-checked={rule.color === color}
                        aria-label={t(`colors.${color}`)}
                        title={t(`colors.${color}`)}
                        onClick={() => update(index, { color: color as OptionColor })}
                        className={cn(
                          'size-6 cursor-pointer rounded-xs border',
                          OPTION_SWATCH[color],
                          rule.color === color && 'ring-2 ring-focus',
                        )}
                      />
                    ))}
                  </div>
                  <Select
                    aria-label={t('coloring.target')}
                    value={rule.target ?? ''}
                    onChange={(event) => update(index, { target: event.target.value || null })}
                    className="ml-auto w-44 [&_select]:h-(--control-sm) [&_select]:text-sm"
                  >
                    <option value="">{t('coloring.wholeRow')}</option>
                    {database.properties.map((prop) => (
                      <option key={prop.id} value={prop.id}>
                        {t('coloring.cellOf', { name: prop.name })}
                      </option>
                    ))}
                  </Select>
                  <IconButton
                    size="sm"
                    label={t('coloring.moveUp')}
                    disabled={index === 0}
                    icon={<ArrowUp aria-hidden className="size-3.5" />}
                    onClick={() => {
                      const next = [...rules]
                      next.splice(index - 1, 0, ...next.splice(index, 1))
                      setRules(next)
                    }}
                  />
                </div>
              </li>
            ))}
          </ol>
          <Button
            size="sm"
            variant="ghost"
            className="justify-self-start"
            disabled={rules.length >= MAX_RULES || !properties.length}
            onClick={add}
          >
            <Plus aria-hidden className="size-3.5" />
            {t('coloring.add')}
          </Button>
        </DialogBody>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            {t('coloring.cancel')}
          </Button>
          <Button
            variant="primary"
            disabled={!complete}
            onClick={() => {
              controls.saveConfig({ colors: rules })
              onClose()
            }}
          >
            {t('coloring.save')}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
