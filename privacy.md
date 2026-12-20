---
title: Privacy Policy
---

# Privacy Policy

**Effective date:** December 20, 2026

## Overview

`x-carousel-publisher` is a local, open-source command-line tool maintained by Benjamin Frohman. It posts visual carousels and threaded replies solely to the authenticated account owner's own X account via OAuth 2.0. It runs on the user's own machine and has no hosted service, server, or backend operated by the maintainer.

## Access Tokens

- OAuth 2.0 access tokens are read strictly from local environment variables (for example `X_OAUTH2_ACCESS_TOKEN`) or a local secure vault that supplies them as environment variables.
- Tokens are never hardcoded in source code.
- Tokens are never logged, printed, or written to receipts or output files.
- Tokens are never transmitted to any third party other than X's official API endpoints (for example `https://api.x.com`).

## Data Collection and Use

- The tool never collects, stores, sells, or redistributes any third-party user data, analytics, or personal information.
- The only data accessed is the authenticated account owner's own media uploads, posts, and profile information needed to publish.
- The tool itself uses no cookies, tracking, telemetry, or analytics.
- Any local output files, such as publish receipts, stay on the user's machine under the user's control.

## Third Parties

When the tool publishes, requests are sent directly from the user's machine to X. X's handling of that data is governed by X's own privacy policy and developer terms.

## Changes

This policy may be updated as the tool evolves. Updates will be published in this repository with a revised effective date.

## Contact and Repository

Questions about this policy can be raised through the project repository:

[https://github.com/BenFrohman/x-carousel-publisher](https://github.com/BenFrohman/x-carousel-publisher)
