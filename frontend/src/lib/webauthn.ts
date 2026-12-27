import { inApp } from './server'
/*
 * Passkeys in the browser. The API speaks JSON with byte values as base64url; the browser wants
 * buffers and answers with buffers. Everything here is that translation and the two calls to
 * `navigator.credentials`, with their refusals told apart.
 */

type Json = Record<string, unknown>

/** What `navigator.credentials.create()` answered, as the API takes it. */
export interface PasskeyRegistrationAnswer {
  credential_id: string
  client_data: string
  attestation_object: string
  transports: string[]
}

/** What `navigator.credentials.get()` answered, as the API takes it. */
export interface PasskeySignInAnswer {
  credential_id: string
  client_data: string
  authenticator_data: string
  signature: string
  user_handle: string | null
}

export function toBase64Url(bytes: ArrayBuffer | Uint8Array): string {
  const view = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes)
  let binary = ''
  for (const byte of view) binary += String.fromCharCode(byte)
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

export function fromBase64Url(value: string): Uint8Array<ArrayBuffer> {
  const base64 = value.replace(/-/g, '+').replace(/_/g, '/')
  const binary = atob(base64.padEnd(Math.ceil(base64.length / 4) * 4, '='))
  const bytes = new Uint8Array(new ArrayBuffer(binary.length))
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index)
  return bytes
}

/** Whether this browser can make and use passkeys at all. The app has no address they fit. */
export function passkeysSupported(): boolean {
  return (
    !inApp &&
    typeof window !== 'undefined' &&
    typeof window.PublicKeyCredential === 'function' &&
    typeof navigator.credentials?.create === 'function'
  )
}

function descriptors(value: unknown): PublicKeyCredentialDescriptor[] {
  if (!Array.isArray(value)) return []
  return (value as Json[]).map((item) => ({
    type: 'public-key',
    id: fromBase64Url(String(item.id)),
    ...(Array.isArray(item.transports)
      ? { transports: item.transports as AuthenticatorTransport[] }
      : {}),
  }))
}

/** The options of `POST /auth/passkeys/registration/begin`, as the browser wants them. */
export function creationOptions(json: Json): PublicKeyCredentialCreationOptions {
  const user = json.user as Json
  return {
    ...(json as unknown as PublicKeyCredentialCreationOptions),
    challenge: fromBase64Url(String(json.challenge)),
    user: {
      id: fromBase64Url(String(user.id)),
      name: String(user.name),
      displayName: String(user.displayName),
    },
    excludeCredentials: descriptors(json.excludeCredentials),
  }
}

/** The options of `POST /auth/login/passkey/begin`, as the browser wants them. */
export function requestOptions(json: Json): PublicKeyCredentialRequestOptions {
  return {
    ...(json as unknown as PublicKeyCredentialRequestOptions),
    challenge: fromBase64Url(String(json.challenge)),
    allowCredentials: descriptors(json.allowCredentials),
  }
}

/** Asks the browser for a new passkey. Rejects as the browser does: see `passkeyFailure`. */
export async function createPasskey(options: Json): Promise<PasskeyRegistrationAnswer> {
  const credential = (await navigator.credentials.create({
    publicKey: creationOptions(options),
  })) as PublicKeyCredential | null
  if (!credential) throw new DOMException('No passkey was made', 'NotAllowedError')
  const response = credential.response as AuthenticatorAttestationResponse
  return {
    credential_id: toBase64Url(credential.rawId),
    client_data: toBase64Url(response.clientDataJSON),
    attestation_object: toBase64Url(response.attestationObject),
    transports: typeof response.getTransports === 'function' ? response.getTransports() : [],
  }
}

/** Asks the browser for an answer of a passkey it holds for this site. */
export async function getPasskey(options: Json): Promise<PasskeySignInAnswer> {
  const credential = (await navigator.credentials.get({
    publicKey: requestOptions(options),
  })) as PublicKeyCredential | null
  if (!credential) throw new DOMException('No passkey was chosen', 'NotAllowedError')
  const response = credential.response as AuthenticatorAssertionResponse
  return {
    credential_id: toBase64Url(credential.rawId),
    client_data: toBase64Url(response.clientDataJSON),
    authenticator_data: toBase64Url(response.authenticatorData),
    signature: toBase64Url(response.signature),
    user_handle: response.userHandle?.byteLength ? toBase64Url(response.userHandle) : null,
  }
}

export type PasskeyFailure = 'cancelled' | 'alreadyAdded' | 'unavailable'

/**
 * Why the browser did not answer, or null when the error is not the browser's (an API error,
 * the network). Browsers say the same thing for a dismissed dialog and for one that timed out.
 */
export function passkeyFailure(error: unknown): PasskeyFailure | null {
  if (!(error instanceof DOMException)) return null
  if (error.name === 'NotAllowedError' || error.name === 'AbortError') return 'cancelled'
  // The authenticator already holds one of the excluded passkeys.
  if (error.name === 'InvalidStateError') return 'alreadyAdded'
  return 'unavailable'
}

/** A name for a new passkey that a person would recognise: where they made it. */
export function deviceLabel(userAgent: string): string | null {
  if (/iPhone/.test(userAgent)) return 'iPhone'
  if (/iPad/.test(userAgent)) return 'iPad'
  if (/Android/.test(userAgent)) return 'Android'
  if (/CrOS/.test(userAgent)) return 'Chromebook'
  if (/Macintosh|Mac OS X/.test(userAgent)) return 'Mac'
  if (/Windows/.test(userAgent)) return 'Windows'
  if (/Linux/.test(userAgent)) return 'Linux'
  return null
}
