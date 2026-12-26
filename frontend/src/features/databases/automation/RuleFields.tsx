import { useQuery } from '@tanstack/react-query'
import { Plus, X } from 'lucide-react'
import { useState } from 'react'
import { useTranslation } from 'react-i18next'
import { api, unwrap } from '@/api/client'
import { isAdminRole } from '@/api/hooks'
import type { Workspace } from '@/api/hooks'
import { Checkbox } from '@/components/ui/Checkbox'
import { Button, IconButton } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Input, Select } from '@/components/ui/Input'
import { ChannelPicker } from '@/features/automations/pickers'
import { ROW_WEBHOOK_FIELDS, useWebhookReach, useWebhooks } from '@/features/automations/webhooks'
import { useMembers } from '@/features/people/api'
import { memberLabel } from '@/features/people/rules'
import { hasCapability, sourceKeys, useConnections } from '@/features/sources/api'
import { useDatabase, useWorkspaceDatabases } from '../api'
import { InvitedOptions } from '../components/InvitedOptions'
import { optionsOf } from '../model/types'
import type { Database, DateValue, Property } from '../model/types'
import {
  newStep,
  newTrigger,
  stepTypes,
  triggerProperties,
  triggers,
  webhookProperties,
  writableProperties,
} from './rules'
import type { RowStep, RowValue, Trigger } from './rules'

export function PropertySelect({
  properties,
  value,
  onChange,
  label,
}: {
  properties: Property[]
  value: string
  onChange: (id: string) => void
  label: string
}) {
  const { t } = useTranslation('databases')
  return (
    <FormField label={label} className="min-w-0">
      <Select value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="">{t('automation.choose')}</option>
        {properties.map((prop) => (
          <option key={prop.id} value={prop.id}>
            {prop.name}
          </option>
        ))}
      </Select>
    </FormField>
  )
}

function ValueField({
  property,
  value,
  onChange,
  workspaceId,
  label,
}: {
  property: Property
  value: unknown
  onChange: (value: unknown) => void
  workspaceId: string
  label: string
}) {
  const { t } = useTranslation('databases')
  const people = useMembers(workspaceId, property.type === 'person')
  const options = optionsOf(property)
  return (
    <FormField label={label} className="min-w-0">
      {property.type === 'person' || property.type === 'multi_select' ? (
        <Select
          multiple
          className="h-auto"
          value={Array.isArray(value) ? value : []}
          onChange={(event) =>
            onChange(Array.from(event.target.selectedOptions, (option) => option.value))
          }
        >
          {property.type === 'person' ? <InvitedOptions held={value} /> : null}
          {property.type === 'person'
            ? people.data?.map((person) => (
                <option key={person.user_id} value={person.user_id}>
                  {person.name}
                </option>
              ))
            : options.map((option) => (
                <option key={option.id} value={option.id}>
                  {option.name}
                </option>
              ))}
        </Select>
      ) : property.type === 'select' || property.type === 'status' ? (
        <Select
          value={String(value ?? '')}
          onChange={(event) => onChange(event.target.value || null)}
        >
          <option value="">{t('automation.emptyValue')}</option>
          {options.map((option) => (
            <option key={option.id} value={option.id}>
              {option.name}
            </option>
          ))}
        </Select>
      ) : property.type === 'checkbox' ? (
        <Select
          value={value == null ? '' : String(value)}
          onChange={(event) => onChange(event.target.value ? event.target.value === 'true' : null)}
        >
          <option value="">{t('automation.emptyValue')}</option>
          <option value="true">{t('automation.checked')}</option>
          <option value="false">{t('automation.unchecked')}</option>
        </Select>
      ) : property.type === 'date' ? (
        <Input
          type="date"
          value={(value as DateValue | null)?.start?.slice(0, 10) ?? ''}
          onChange={(event) =>
            onChange(event.target.value ? { start: event.target.value, end: null } : null)
          }
        />
      ) : (
        <Input
          type={property.type === 'number' ? 'number' : 'text'}
          step={property.type === 'number' ? 'any' : undefined}
          value={String(value ?? '')}
          onChange={(event) => {
            const text = event.target.value
            onChange(text ? (property.type === 'number' ? Number(text) : text) : null)
          }}
        />
      )}
    </FormField>
  )
}

function TransitionField({
  property,
  value,
  matchEmpty,
  onChange,
  workspaceId,
  label,
}: {
  property: Property
  value: unknown
  matchEmpty: boolean | undefined
  onChange: (value: unknown, matchEmpty: boolean) => void
  workspaceId: string
  label: string
}) {
  const { t } = useTranslation('databases')
  const [specified, setSpecified] = useState(value != null)
  const mode = matchEmpty ? 'empty' : specified || value != null ? 'specific' : 'any'
  return (
    <div className="grid content-start gap-2">
      <FormField label={label}>
        <Select
          value={mode}
          onChange={(event) => {
            setSpecified(event.target.value === 'specific')
            onChange(null, event.target.value === 'empty')
          }}
        >
          <option value="any">{t('automation.anyValue')}</option>
          <option value="empty">{t('automation.emptyValue')}</option>
          <option value="specific">{t('automation.specificValue')}</option>
        </Select>
      </FormField>
      {mode === 'specific' && (
        <ValueField
          property={property}
          value={value}
          onChange={(next) => onChange(next, false)}
          workspaceId={workspaceId}
          label={t('automation.valueFor', { label })}
        />
      )}
    </div>
  )
}

export function TriggerFields({
  trigger,
  database,
  onChange,
}: {
  trigger: Trigger
  database: Database
  onChange: (trigger: Trigger) => void
}) {
  const { t } = useTranslation('databases')
  const properties = triggerProperties(trigger.type, database.properties)
  const property =
    'property' in trigger ? properties.find((prop) => prop.id === trigger.property) : undefined
  return (
    <div className="grid gap-3">
      <FormField label={t('automation.event')}>
        <Select
          value={trigger.type}
          onChange={(event) =>
            onChange(
              newTrigger(event.target.value as (typeof triggers)[number], database.properties),
            )
          }
        >
          {triggers.map((type) => (
            <option
              key={type}
              value={type}
              disabled={
                type !== 'row_created' && triggerProperties(type, database.properties).length === 0
              }
            >
              {t(`automation.trigger.${type}`)}
            </option>
          ))}
        </Select>
      </FormField>
      {'property' in trigger && (
        <PropertySelect
          properties={properties}
          value={trigger.property}
          label={t('automation.property')}
          onChange={(id) => {
            onChange(
              trigger.type === 'property_changed'
                ? { type: trigger.type, property: id }
                : { ...trigger, property: id },
            )
          }}
        />
      )}
      {trigger.type === 'property_changed' && property && (
        <div className="grid gap-3 sm:grid-cols-2">
          <TransitionField
            key={`from/${property.id}`}
            property={property}
            value={trigger.from_value}
            matchEmpty={trigger.match_empty_from}
            onChange={(from_value, match_empty_from) =>
              onChange({ ...trigger, from_value, match_empty_from })
            }
            workspaceId={database.workspace_id}
            label={t('automation.from')}
          />
          <TransitionField
            key={`to/${property.id}`}
            property={property}
            value={trigger.to}
            matchEmpty={trigger.match_empty_to}
            onChange={(to, match_empty_to) => onChange({ ...trigger, to, match_empty_to })}
            workspaceId={database.workspace_id}
            label={t('automation.to')}
          />
        </div>
      )}
      {trigger.type === 'date_reached' && (
        <>
          <div className="grid gap-3 sm:grid-cols-2">
            <FormField label={t('automation.whenDate')}>
              <Select
                value={trigger.overdue ? 'overdue' : 'reached'}
                onChange={(event) =>
                  onChange({ ...trigger, overdue: event.target.value === 'overdue' })
                }
              >
                <option value="reached">{t('automation.reached')}</option>
                <option value="overdue">{t('automation.overdue')}</option>
              </Select>
            </FormField>
            <FormField label={t('automation.offset')} help={t('automation.offsetHelp')}>
              <Input
                type="number"
                min={-365}
                max={365}
                value={trigger.offset_days ?? 0}
                onChange={(event) =>
                  onChange({ ...trigger, offset_days: Number(event.target.value) })
                }
              />
            </FormField>
          </div>
          <p className="text-xs text-fg-subtle">{t('automation.workspaceZone')}</p>
        </>
      )}
    </div>
  )
}

function Assignments({
  values,
  onChange,
  source,
  target,
  min = 0,
}: {
  values: RowValue[]
  onChange: (values: RowValue[]) => void
  source: Database
  target: Database
  min?: number
}) {
  const { t } = useTranslation('databases')
  const props = writableProperties(target.properties)
  const inputs = writableProperties(source.properties)
  const available = props.filter((prop) => !values.some((item) => item.property === prop.id))
  const change = (index: number, value: RowValue) =>
    onChange(values.map((item, i) => (i === index ? value : item)))
  return (
    <div className="grid gap-3">
      {values.map((value, index) => {
        const prop = props.find((item) => item.id === value.property)
        const mode = value.source ?? 'value'
        return (
          <div key={index} className="grid gap-2 border-t border-border pt-3">
            <div className="flex items-end gap-2">
              <div className="grid flex-1 gap-2 sm:grid-cols-2">
                <PropertySelect
                  label={t('automation.property')}
                  properties={props.filter(
                    (item) => item.id === value.property || available.includes(item),
                  )}
                  value={value.property}
                  onChange={(property) => change(index, { property, source: 'value', value: null })}
                />
                <FormField label={t('automation.sourceLabel')}>
                  <Select
                    value={mode}
                    onChange={(event) =>
                      change(index, {
                        ...value,
                        source: event.target.value as RowValue['source'],
                        value: null,
                      })
                    }
                  >
                    <option value="value">{t('automation.source.value')}</option>
                    {prop?.type === 'date' && (
                      <option value="today">{t('automation.source.today')}</option>
                    )}
                    {prop?.type === 'person' && (
                      <>
                        <option value="actor">{t('automation.source.actor')}</option>
                        <option value="creator">{t('automation.source.creator')}</option>
                      </>
                    )}
                    <option value="property">{t('automation.source.property')}</option>
                    <option value="formula">{t('automation.source.formula')}</option>
                  </Select>
                </FormField>
              </div>
              <IconButton
                label={t('automation.removeProperty')}
                icon={<X aria-hidden />}
                disabled={values.length <= min}
                onClick={() => onChange(values.filter((_, i) => i !== index))}
              />
            </div>
            {prop && mode === 'value' && (
              <ValueField
                property={prop}
                label={t('automation.newValue')}
                value={value.value}
                workspaceId={source.workspace_id}
                onChange={(next) => change(index, { ...value, value: next })}
              />
            )}
            {mode === 'property' && (
              <PropertySelect
                label={t('automation.sourceProperty')}
                properties={inputs.filter(
                  (item) =>
                    item.type === prop?.type ||
                    (item.type === 'text' && prop?.type === 'title') ||
                    (item.type === 'title' && prop?.type === 'text'),
                )}
                value={String(value.value ?? '')}
                onChange={(next) => change(index, { ...value, value: next })}
              />
            )}
            {mode === 'formula' && (
              <FormField label={t('automation.source.formula')} help={t('automation.formulaHelp')}>
                <Input
                  value={String(value.value ?? '')}
                  maxLength={1000}
                  onChange={(event) => change(index, { ...value, value: event.target.value })}
                />
              </FormField>
            )}
          </div>
        )
      })}
      <Button
        variant="ghost"
        size="sm"
        className="justify-self-start"
        disabled={!available.length || values.length >= 20}
        onClick={() =>
          onChange([...values, { property: available[0]!.id, source: 'value', value: null }])
        }
      >
        <Plus aria-hidden className="size-4" />
        {t('automation.addProperty')}
      </Button>
    </div>
  )
}

function CreateFields({
  database,
  step,
  onChange,
}: {
  database: Database
  step: Extract<RowStep, { type: 'create_row' }>
  onChange: (step: RowStep) => void
}) {
  const { t } = useTranslation('databases')
  const choices = useWorkspaceDatabases(database.workspace_id)
  const target = useDatabase(step.target_database_id || undefined).data
  const relations =
    target?.properties.filter(
      (prop) =>
        prop.type === 'relation' && prop.config.database_id === database.id && !prop.config.two_way,
    ) ?? []
  return (
    <div className="grid gap-3">
      <FormField label={t('automation.destination')}>
        <Select
          value={step.target_database_id}
          onChange={(event) =>
            onChange({
              ...step,
              target_database_id: event.target.value,
              relation_property: '',
              values: [],
            })
          }
        >
          <option value="">{t('automation.choose')}</option>
          {choices.data
            ?.filter((choice) => choice.id !== database.id)
            .map((choice) => (
              <option key={choice.id} value={choice.id}>
                {choice.title || t('untitled')}
              </option>
            ))}
        </Select>
      </FormField>
      {target && (
        <>
          <PropertySelect
            properties={relations}
            value={step.relation_property}
            onChange={(id) => onChange({ ...step, relation_property: id })}
            label={t('automation.linkBack')}
          />
          {!relations.length && (
            <p className="text-sm text-fg-subtle">{t('automation.relationHelp')}</p>
          )}
          <Assignments
            source={database}
            target={target}
            values={step.values ?? []}
            onChange={(values) => onChange({ ...step, values })}
          />
        </>
      )}
    </div>
  )
}

function NotifyFields({
  workspace,
  database,
  step,
  onChange,
}: {
  workspace: Workspace
  database: Database
  step: Extract<RowStep, { type: 'notify' }>
  onChange: (step: RowStep) => void
}) {
  const { t } = useTranslation('databases')
  const members = useMembers(workspace.id).data ?? []
  return (
    <div className="grid gap-3">
      <PropertySelect
        properties={database.properties.filter((prop) => prop.type === 'person')}
        value={step.recipient_property ?? ''}
        label={t('automation.personProperty')}
        onChange={(id) => onChange({ ...step, recipient_property: id || null })}
      />
      {members.length > 0 && (
        <FormField label={t('automation.people')} optional>
          <Select
            multiple
            className="h-auto"
            value={step.user_ids ?? []}
            onChange={(event) =>
              onChange({
                ...step,
                user_ids: Array.from(event.target.selectedOptions, (option) => option.value),
              })
            }
          >
            {members.map((member) => (
              <option key={member.user_id} value={member.user_id}>
                {memberLabel(member, members)}
              </option>
            ))}
          </Select>
        </FormField>
      )}
      <ChannelPicker
        workspace={workspace}
        projectId={null}
        optional
        label={t('automation.channel')}
        value={step.conversation_id ?? null}
        onChange={(id) => onChange({ ...step, conversation_id: id })}
      />
    </div>
  )
}

function ConnectionFields({
  workspace,
  database,
  step,
  onChange,
}: {
  workspace: Workspace
  database: Database
  step: Extract<RowStep, { type: 'connection_action' }>
  onChange: (step: RowStep) => void
}) {
  const { t } = useTranslation('databases')
  const connections =
    useConnections(workspace.id).data?.filter((connection) =>
      hasCapability(connection, 'actions'),
    ) ?? []
  const specs = useQuery({
    queryKey: sourceKeys.actions(step.connection_id),
    queryFn: () =>
      unwrap(
        api.GET('/api/v1/connections/{connection_id}/actions', {
          params: { path: { connection_id: step.connection_id } },
        }),
      ),
    enabled: Boolean(step.connection_id),
  })
  const selected = specs.data?.find(({ name }) => name === step.action)
  const schema = selected?.input_schema as
    { properties?: Record<string, { title?: string; description?: string }> } | undefined
  const properties = writableProperties(database.properties).filter(
    (prop) => prop.type !== 'person',
  )
  return (
    <div className="grid gap-3">
      <FormField label={t('automation.connection')}>
        <Select
          value={step.connection_id}
          onChange={(event) =>
            onChange({
              ...step,
              connection_id: event.target.value,
              action: '',
              inputs: {},
              property_inputs: {},
            })
          }
        >
          <option value="">{t('automation.choose')}</option>
          {connections.map((connection) => (
            <option key={connection.id} value={connection.id}>
              {connection.name}
            </option>
          ))}
        </Select>
      </FormField>
      <FormField label={t('automation.connectionAction')}>
        <Select
          value={step.action}
          onChange={(event) =>
            onChange({ ...step, action: event.target.value, inputs: {}, property_inputs: {} })
          }
        >
          <option value="">{t('automation.choose')}</option>
          {specs.data?.map((spec) => (
            <option key={spec.name} value={spec.name}>
              {spec.name}
            </option>
          ))}
        </Select>
      </FormField>
      {Object.entries(schema?.properties ?? {}).map(([key, spec]) => (
        <div key={key} className="grid gap-2 border-t border-border pt-3">
          <PropertySelect
            properties={properties}
            value={step.property_inputs?.[key] ?? ''}
            label={t('automation.inputFrom', { input: spec.title || key })}
            onChange={(id) => {
              const property_inputs = { ...step.property_inputs }
              if (id) property_inputs[key] = id
              else delete property_inputs[key]
              onChange({ ...step, property_inputs })
            }}
          />
          {!step.property_inputs?.[key] && (
            <FormField label={spec.title || key} help={spec.description}>
              <Input
                value={step.inputs[key] ?? ''}
                onChange={(event) => {
                  const inputs = { ...step.inputs }
                  if (event.target.value) inputs[key] = event.target.value
                  else delete inputs[key]
                  onChange({ ...step, inputs })
                }}
              />
            </FormField>
          )}
        </div>
      ))}
    </div>
  )
}

function WebhookFields({
  workspace,
  database,
  step,
  onChange,
}: {
  workspace: Workspace
  database: Database
  step: Extract<RowStep, { type: 'webhook' }>
  onChange: (step: RowStep) => void
}) {
  const { t } = useTranslation('databases')
  const admin = isAdminRole(workspace.role)
  const webhooks = useWebhooks(workspace.id, admin)
  const reach = useWebhookReach(workspace)
  if (!admin) return <p className="text-sm text-fg-subtle">{t('automation.webhookAdminOnly')}</p>
  const list = webhooks.data ?? []
  if (webhooks.isSuccess && !list.length) {
    return <p className="text-sm text-fg-subtle">{t('automation.webhookNone')}</p>
  }
  const chosen = list.find((webhook) => webhook.id === step.webhook_id)
  const fields = step.fields ?? []
  const properties = step.properties ?? []
  const toggle = <T extends string>(all: readonly T[], current: T[], value: T, on: boolean) =>
    all.filter((item) => (item === value ? on : current.includes(item)))
  return (
    <div className="grid gap-3">
      <FormField label={t('automation.webhook')} help={chosen ? reach(chosen) : undefined}>
        <Select
          value={step.webhook_id}
          onChange={(event) => onChange({ ...step, webhook_id: event.target.value })}
        >
          <option value="">{t('automation.choose')}</option>
          {list.map((webhook) => (
            <option key={webhook.id} value={webhook.id}>
              {webhook.name}
            </option>
          ))}
        </Select>
      </FormField>
      <p className="text-xs leading-snug text-fg-subtle">{t('automation.webhookHelp')}</p>
      <fieldset className="grid gap-1.5">
        <legend className="mb-1 text-sm font-semibold">{t('automation.webhookProperties')}</legend>
        {webhookProperties(database.properties).map((prop) => (
          <Checkbox
            key={prop.id}
            label={<span className="text-sm">{prop.name}</span>}
            checked={properties.includes(prop.id)}
            onCheckedChange={(checked) =>
              onChange({
                ...step,
                properties: toggle(
                  webhookProperties(database.properties).map(({ id }) => id),
                  properties,
                  prop.id,
                  checked === true,
                ),
              })
            }
          />
        ))}
      </fieldset>
      <fieldset className="grid gap-1.5">
        <legend className="mb-1 text-sm font-semibold">{t('automation.webhookFields')}</legend>
        {ROW_WEBHOOK_FIELDS.map((field) => (
          <Checkbox
            key={field}
            label={<span className="text-sm">{t(`automation.webhookFieldNames.${field}`)}</span>}
            checked={fields.includes(field)}
            onCheckedChange={(checked) =>
              onChange({
                ...step,
                fields: toggle(ROW_WEBHOOK_FIELDS, fields, field, checked === true),
              })
            }
          />
        ))}
      </fieldset>
    </div>
  )
}

export function StepFields({
  workspace,
  database,
  step,
  onChange,
}: {
  workspace: Workspace
  database: Database
  step: RowStep
  onChange: (step: RowStep) => void
}) {
  const { t } = useTranslation('databases')
  return (
    <div className="grid gap-3">
      <FormField label={t('automation.action')}>
        <Select
          value={step.type}
          onChange={(event) =>
            onChange(newStep(event.target.value as RowStep['type'], database.properties))
          }
        >
          {stepTypes
            .filter(
              (type) =>
                type !== 'webhook' || step.type === 'webhook' || isAdminRole(workspace.role),
            )
            .map((type) => (
              <option key={type} value={type}>
                {t(`automation.step.${type}`)}
              </option>
            ))}
        </Select>
      </FormField>
      {step.type === 'set_properties' && (
        <Assignments
          values={step.values}
          source={database}
          target={database}
          min={1}
          onChange={(values) => onChange({ ...step, values })}
        />
      )}
      {step.type === 'create_row' && (
        <CreateFields database={database} step={step} onChange={onChange} />
      )}
      {step.type === 'notify' && (
        <NotifyFields workspace={workspace} database={database} step={step} onChange={onChange} />
      )}
      {step.type === 'connection_action' && (
        <ConnectionFields
          workspace={workspace}
          database={database}
          step={step}
          onChange={onChange}
        />
      )}
      {step.type === 'webhook' && (
        <WebhookFields workspace={workspace} database={database} step={step} onChange={onChange} />
      )}
      {step.type === 'fill_property' && (
        <>
          <PropertySelect
            properties={writableProperties(database.properties).filter(
              (prop) => prop.type !== 'person',
            )}
            value={step.property}
            onChange={(id) => onChange({ ...step, property: id })}
            label={t('automation.property')}
          />
          <FormField label={t('automation.instruction')} help={t('automation.modelHelp')}>
            <Input
              value={step.instruction}
              maxLength={500}
              onChange={(event) => onChange({ ...step, instruction: event.target.value })}
            />
          </FormField>
        </>
      )}
    </div>
  )
}
