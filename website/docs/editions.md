---
title: Editions
description: What is settled about editions and licensing today, and what is not.
---

## The community core

Everything this documentation describes is the community core of Syna. It is complete on its own and never checks a licence.

## What is not decided

- **The licence.** The licence of the project is not chosen yet. Its dependencies are kept compatible with both permissive and copyleft licences in the meantime.
- **Other editions.** A separate edition built on top of the core is possible. Whether there will be one, and what it would contain, is not decided.
- **Pricing and a hosted offering.** Not decided.

This page will change when these decisions are made.

## How the core stays open to extensions

The core has a few extension points and nothing more. An extension is a Python package registered in the `syna.extensions` entry point group; at startup it can add routes, background jobs, sign-in providers, audit destinations, access policies and steps around model calls. Access policies can only narrow what the base rule allows. The core never imports extension code, and `GET /api/v1/instance` reports the edition and the capabilities of a running instance, which is how the web interface knows which screens to show.
