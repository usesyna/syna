import { useTranslation } from 'react-i18next'
import { ChoiceList } from '@/components/ChoiceList'
import { Button } from '@/components/ui/Button'
import { FormField } from '@/components/ui/FormField'
import { Select } from '@/components/ui/Input'
import { SecretShownOnce } from '@/features/account/CreateTokenDialog'
import { TokenForm } from '@/features/account/TokenForm'
import type { CreatedToken } from '@/features/account/TokenForm'
import { TokenReach } from '@/features/account/TokenReach'
import { isExpired } from '@/features/account/tokens'
import type { Token } from '@/features/account/tokens'
import { TOKEN_PLACEHOLDER } from './snippets'

export type TokenMode = 'new' | 'existing'

export interface TokenChoice {
  mode: TokenMode
  /** The token made on this screen, with its secret: the only moment anyone holds it. */
  created: CreatedToken | null
  existingId: string | null
}

interface TokenStepProps {
  choice: TokenChoice
  onChange: (choice: TokenChoice) => void
  tokens: Token[]
  workspaceId?: string
  defaultName?: string
}

/** Make a token for the agent, or name one the person already has. */
export function TokenStep({ choice, onChange, tokens, workspaceId, defaultName }: TokenStepProps) {
  const { t } = useTranslation('agents')
  // An app connected with OAuth renews its own access: its token can't be given to another.
  const usable = tokens.filter((token) => !isExpired(token) && !token.oauth)
  const existing = usable.find((token) => token.id === choice.existingId)

  if (choice.created) {
    return (
      <div className="grid gap-4">
        <div className="paper rounded-lg px-4 py-3.5">
          <h3 className="font-semibold">
            {t('token.createdTitle', { name: choice.created.name })}
          </h3>
          <p className="mt-1 text-sm text-fg-muted">
            <TokenReach token={choice.created} />
          </p>
        </div>
        <SecretShownOnce token={choice.created} />
        <div>
          <Button variant="ghost" size="sm" onClick={() => onChange({ ...choice, created: null })}>
            {t('token.another')}
          </Button>
        </div>
      </div>
    )
  }

  return (
    <div className="grid gap-5">
      {usable.length > 0 ? (
        <ChoiceList<TokenMode>
          legend={t('token.mode')}
          value={choice.mode}
          onValueChange={(mode) =>
            onChange({
              ...choice,
              mode,
              existingId: mode === 'existing' ? (usable[0]?.id ?? null) : null,
            })
          }
          choices={[
            { value: 'new', label: t('token.new'), description: t('token.newHelp') },
            { value: 'existing', label: t('token.existing'), description: t('token.existingHelp') },
          ]}
        />
      ) : null}

      {choice.mode === 'new' || usable.length === 0 ? (
        <div>
          <TokenForm
            layout="page"
            workspaceId={workspaceId}
            defaultName={defaultName ?? t('token.defaultName')}
            onCreated={(created) => onChange({ ...choice, created })}
          />
        </div>
      ) : (
        <div className="grid gap-3">
          <FormField label={t('token.pick')}>
            <Select
              value={choice.existingId ?? ''}
              onChange={(event) => onChange({ ...choice, existingId: event.target.value })}
            >
              {usable.map((token) => (
                <option key={token.id} value={token.id}>
                  {token.name}
                </option>
              ))}
            </Select>
          </FormField>
          {existing ? (
            <p className="max-w-(--measure) text-sm text-fg-muted">
              <TokenReach token={existing} />
            </p>
          ) : null}
          <p className="max-w-(--measure) text-sm text-fg-subtle">
            {t('token.existingNote', { placeholder: TOKEN_PLACEHOLDER })}
          </p>
          <div>
            <Button
              size="sm"
              onClick={() => onChange({ mode: 'new', existingId: null, created: null })}
            >
              {t('token.createInstead')}
            </Button>
          </div>
        </div>
      )}
    </div>
  )
}
