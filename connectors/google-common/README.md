# Syna Google common

Sign-in and API requests shared by the Google connectors of Syna (`connectors/google-drive` and `connectors/gmail`). It is a library, not a connector: it registers no entry point.

## What it provides

- `GoogleAuthConfig` and `GoogleAuthSecrets`: the sign-in fields a Google connector adds to its configuration and secrets models, so every Google connection is set up the same way.
- `GoogleAuth`: exchanges the credentials of a connection for an access token and keeps the token in memory until a minute before it expires. Tokens are keyed by a digest of the credentials, the user acted as and the scopes.
- `GoogleClient`: sends a request to a Google REST API through the SDK context with the access token, renews a refused token once, and turns the refusals Google explains in the response body into SDK errors written for the admin.
- `syna_connector_google_common.testing`: a throwaway service account key, a mocked token endpoint and a JWT reader for tests.

## Sign-in methods

The `auth` setting chooses one of two methods.

`service_account`: the secret `service_account_json` holds the whole JSON key file of a Google Cloud service account. The connector signs a JWT with the private key (RS256) and exchanges it at `https://oauth2.googleapis.com/token`. The optional setting `impersonate` (shown as "Act as user") makes the service account act as a user of a Google Workspace domain, which needs domain-wide delegation; Gmail always needs it.

`oauth`: the setting `client_id` and the secrets `client_secret` and `refresh_token` of an OAuth client. The connector uses the refresh-token grant. These field names are fixed, so a guided "Connect with Google" flow can fill `refresh_token` once it obtains one.

## How refusals are explained

| Google says                                          | Error raised                | What the admin is told                                    |
| ---------------------------------------------------- | --------------------------- | --------------------------------------------------------- |
| Token: `invalid_grant` (OAuth)                       | `AuthenticationError`       | The authorization was revoked or expired: authorize again. |
| Token: `invalid_grant` (service account)             | `AuthenticationError`       | Create a new key, or fix the user to act as.              |
| Token: `unauthorized_client` (service account)       | `AuthenticationError`       | Where to set up domain-wide delegation, with the client ID and scopes. |
| Token: `invalid_client`, `invalid_scope`, `admin_policy_enforced` | `AuthenticationError` | Which credentials or policy to check.                |
| API: 401 twice                                       | `AuthenticationError`       | Authorize again or check the key.                         |
| API: 403 `SERVICE_DISABLED` / `accessNotConfigured`  | `InvalidConfigurationError` | Enable the named API in the Google Cloud console.         |
| API: 403 `ACCESS_TOKEN_SCOPE_INSUFFICIENT`           | `AuthenticationError`       | Authorize again with every scope, or extend the delegation. |
| API: 403 `rateLimitExceeded` and similar             | waits 1, 2, 4 seconds, then `RateLimitedError` | Nothing: the sync resumes on its own. |
| API: other 403                                       | `PermissionLostError`       | The account cannot open the resource.                     |

A 429, a 5xx answer and network failures are handled by the SDK context as usual. A connector that wants to explain a particular 403 itself passes `allow=(403,)` and reads `error_reasons(response)`; quota refusals are still retried first.

## Tests

From the repository root:

```bash
uv run --package syna-connector-google-common pytest connectors/google-common
```
