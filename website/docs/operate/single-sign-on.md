---
title: Single sign-on
description: Let people sign in with your identity provider over OpenID Connect, create accounts for allowed email domains, and link existing accounts safely.
---

Syna signs people in with local accounts (email and password) and with OpenID Connect identity providers such as Keycloak, Entra ID, Google Workspace or Okta. The instance admin manages the providers. Both methods can be used side by side.

## Register Syna with the provider

Create an OpenID Connect client (a confidential web application) at your provider with:

- the redirect URI `<SYNA_PUBLIC_BASE_URL>/api/v1/auth/oidc/callback`, for example `https://syna.example.com/api/v1/auth/oidc/callback`;
- the authorization code flow; Syna uses PKCE;
- the scopes `openid`, `email` and `profile`.

The provider must tell Syna that the email address is verified. Sign-in is refused otherwise.

## Add the provider in Syna

The instance admin opens **Settings, Accounts and sign-in**. Three lines set it up:

- **Technical details**, under **Advanced**, adds a provider, changes it, and tries it with **Test the sign-in**.
- **With the company account** is the switch that offers it on the sign-in page.
- **Who can get in this way** is **Only who has an invite**, or anyone with an email of the domains you write.

| Field of the API | In Settings | Meaning |
| --- | --- | --- |
| `name` | **Name on the button** | What people see on the sign-in screen. |
| `issuer` | **Address (issuer)** | The issuer URL of the provider, https. |
| `client_id`, `client_secret` | **Client ID**, **Client secret** | The client registered above. The secret is stored encrypted and never shown again. |
| `scopes` | **Scopes** | Default `openid email profile`. `openid` and `email` are required. |
| `allowed_domains` | **Who can get in this way** | Email domains whose people may get an account through this provider, and whose existing accounts it may sign in to. |
| `enabled` | **With the company account** | Whether the provider is offered. |

Adding or changing a provider needs a second step of two-step verification confirmed in the last ten minutes, when the admin uses it. The API routes are `GET` and `POST /api/v1/instance/identity-providers` and `PATCH` and `DELETE /api/v1/instance/identity-providers/{id}`. Deleting a provider keeps the accounts it created and their sessions.

The issuer must use https; the only exception is `http://localhost` or `http://127.0.0.1`, for trying things out. A provider on a private network must also be listed in `SYNA_OIDC_ALLOWED_HOSTS`, for example `keycloak.internal,10.0.0.0/8`: the list lets Syna reach a private address, it does not make plain http acceptable for the issuer. So run a provider such as Keycloak behind https, even inside your network.

## Who gets in

When someone signs in through a provider for the first time, Syna identifies them by the provider's issuer and their subject, then:

- **An account with the same email exists.** It is linked only when the provider's allowed domains include that email. Any other provider could claim the address and take the account over, so the link is refused.
- **No account exists, and the email's domain is allowed** (or a pending invitation is waiting for that email). An account is created on the spot. It gets a personal workspace and no password; a pending invitation for its email is accepted, and its other workspaces come from invitations.
- **Otherwise** sign-in is refused and the person is told an invitation is needed.

An account created this way can set a password later, from a session opened in the last ten minutes.

A workspace that requires two-step verification accepts a single sign-on session as satisfying it: the provider is trusted to have checked the person.

## When sign-in fails

Failures send the person back to the sign-in page with a reason, for example:

| Code | Meaning |
| --- | --- |
| `oidc.invitation_required` | The email's domain is not allowed by this provider and no invitation is waiting. |
| `oidc.email_missing` | The provider did not share an email address. Check the `email` scope. |
| `oidc.email_not_verified` | The provider did not confirm the email address. |
| `oidc.link_refused` | An account with this email exists and this provider may not sign in to it. |
| `oidc.provider_unavailable` | The provider is disabled or no longer exists. |
| `oidc.provider_unreachable` | Syna could not reach the provider. Check the issuer URL. |
| `oidc.provider_blocked` | The provider's address is private or plain http. List it in `SYNA_OIDC_ALLOWED_HOSTS`. |
| `oidc.token_exchange_failed` | The provider refused to complete the sign-in. Check the client id and secret. |
| `oidc.provider_error` | The provider sent the person back without completing the sign-in (they cancelled, or the provider reported an error). |
| `oidc.invalid_id_token` | The provider's answer did not pass Syna's checks (signature, issuer, audience, expiry). Check the issuer URL and the client id. |
| `auth.account_deactivated` | The account this sign-in leads to is deactivated. An instance admin can reactivate it. |
| `oidc.invalid_state` | The sign-in expired or was started in another browser. Start again. |
