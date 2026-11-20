import { CaptureTokensSection } from '@/features/capture/CapturePage'
import { TokensPage } from './TokensPage'

/**
 * Tokens and agents: what acts for the person, never with more access than theirs. Access
 * tokens with the guided setup of an agent, then the capture tokens, which only add.
 */
export function TokensAndAgentsPage() {
  return (
    <div>
      <div className="pb-8">
        <TokensPage />
      </div>
      <CaptureTokensSection />
    </div>
  )
}
