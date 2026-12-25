---
title: Two-step verification
description: Require two-step verification from the members of a workspace, what they experience, and how to recover someone who is locked out.
---

Two-step verification protects a local account with a second proof at sign-in: a six digit code from an authenticator app that changes every 30 seconds, or one of the ten recovery codes issued when it was turned on. A workspace can require it from its members. This page covers requiring it, what happens to people who have not turned it on, and what to do when someone loses their device.

Two-step verification applies to local accounts, which sign in with an email and a password. A person who signs in only through single sign-on does not have a password to protect, and their sign-in already counts as satisfying the requirement. See [single sign-on](../operate/single-sign-on.md).

## Require it in a workspace

In the app: turn it on for yourself in **Settings, Security**, **Code from your phone**. Then open **Settings, People and access**, **Code from the phone for everyone** under **Advanced**, and choose **Make it required**. The steps below are the same through the API.

1. Turn it on for your own account first. Start with `POST /api/v1/auth/two-step/setup` and your password, which returns a secret and an `otpauth://` address for the authenticator app. Then send a code from the app to `POST /api/v1/auth/two-step/enable`. The answer lists the recovery codes. They are shown once: store them somewhere safe. An account without a password cannot turn it on.
2. Turn the requirement on in the workspace settings: `PATCH /api/v1/workspaces/{workspace_id}/settings` with `require_two_step: true`.

If you try to require it without having it on yourself, Syna refuses with 409 `settings.two_step_not_set_up`, because you would lose your own access with the next request.

Requiring it is recorded in the audit log as `workspace.change_settings`.

## What members experience

From that moment, a member who has not turned it on cannot reach the workspace with a session or with an access token. Their requests answer 403 `workspace.two_step_required`, which tells them to set it up in **Settings, Security**, and `GET /api/v1/auth/me` lists the workspaces that are waiting for them. They keep access to every other workspace they belong to that does not require it.

What satisfies the requirement:

- A session or an access token of a person who has two-step verification on.
- A session opened through single sign-on.
- An access token of a person whose account has no password.

A passkey does not count: a member who signs in with one still needs two-step verification turned on with an authenticator app. See [Your account](../use/account.md#passkeys).

Nothing is lost while they are held out. When they turn it on, access returns with the same role and clearance.

Background work follows the same rule. When you turn the requirement on, Syna checks the owner of every personal connection in the workspace, and pauses the connections of owners who no longer qualify. See [connections](connections.md).

## Turn the requirement off

`PATCH` the settings with `require_two_step: false`. This needs a signed-in browser session, and a second step confirmed in the last ten minutes. An access token is refused.

## Actions that need a recent second step

For a person with two-step verification on, a few sensitive actions need a second step confirmed in the last ten minutes:

- creating an access token,
- changing the password,
- turning off the requirement of a workspace.

The person confirms with `POST /api/v1/auth/two-step/confirm` and a code. Without a recent confirmation, the action answers 403 `auth.two_step_confirmation_required`, and the confirmation lasts ten minutes.

Turning two-step verification off for one's own account, or replacing the recovery codes, is stricter: it needs the password and a code (or a recovery code) in the same request. These are `POST /api/v1/auth/two-step/disable` and `POST /api/v1/auth/two-step/recovery-codes`. Replacing the codes invalidates every old one, used or not. `GET /api/v1/auth/two-step` shows whether it is on and how many recovery codes are left.

## A member is locked out

A person who has lost their device and their recovery codes cannot sign in. A workspace admin cannot turn off the two-step verification of another person: it is an account recovery, and accounts belong to the instance. Ask an instance admin.

- An instance admin opens **Settings, Accounts and sign-in**, the line of the person, **Lost their phone**, then **Remove the code**. Through the API it is `POST /api/v1/instance/users/{user_id}/two-step/reset`. The admin confirms with their own password, and their own code if they use two-step verification. The person's sessions end, nothing is revealed, and they set it up again. The reset is audited at the instance level as `user.reset_two_step`.
- The operator of the server can do the same from the command line with `syna admin reset-two-step <email>`.

A person who lost a device that held a passkey can still sign in with their password; the operator removes the lost passkeys with `syna admin remove-passkeys <email>`, which also ends the sessions opened with them.

An instance admin cannot reset their own two-step verification this way. See [the instance admin](../operate/instance-admin.md) and [the command line](../reference/cli.md).

Plan for this before you require it: make sure at least two owners have it on and have stored their recovery codes, so that a lost device never leaves the workspace without someone who can manage it.
