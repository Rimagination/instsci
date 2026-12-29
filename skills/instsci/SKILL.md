---
name: instsci
description: Use when working with the InstSci project, publisher PDF retrieval, closed-access article verification, DOI batch downloads, browser evidence, CARSI, Shibboleth, OpenAthens, WebVPN, publisher capability matrices, or InstSci CLI workflows.
---

# instsci

## Core Rule

Use this skill as the project entry point for InstSci work. The implementation and project-specific rules live in the repository root containing `AGENTS.md` and `pyproject.toml`.

## Startup

1. Work from the InstSci repository root unless the user explicitly names another checkout.
2. Read `AGENTS.md` before changing behavior or reporting publisher PDF results.
3. For continuation, recall, migration, or "previous task" questions, use the `chatmem` skill/MCP first. Treat indexed history as evidence, not approved startup rules.
4. For publisher PDF, closed-access, institution-login, or capability-matrix tasks, also read `instsci/data/institutional_identity_policy.json` or run:

```powershell
instsci identity-policy
```

## MCP Coordination

When InstSci MCP tools are available, use them as the structured context bridge before reading raw JSON files by hand:

- `get_institutional_identity_policy`: load route-selection policy before closed-access planning.
- `get_publisher_access_catalog`: inspect publisher route templates, login hints, persistence stores, and HTTP preflight limits.
- `get_publisher_browser_verification_matrix`: inspect prior browser-backed publisher evidence.
- `get_download_progress`: inspect the same local read-only state as the dashboard. Never infer authorization from a network mode.
- `plan_publisher_pdf_workflow`: build the correct visible CLI command and identify whether a subscription institution is still required.

Use MCP `search_papers`, `get_paper_metadata`, and `fetch_paper` for metadata, Open Access lookup, DOI resolution, or non-final retrieval attempts. For publisher PDF downloads, closed-access verification, capability matrices, or final support verdicts, MCP is planning/context only; the actual evidence must come from the visible browser workflow started by `instsci papers`, `instsci publisher-batch`, `PublisherBatchDownloader`, or `ACSCloakBatchDownloader`.

If MCP output and repository files disagree, treat `AGENTS.md` plus `instsci/data/*.json` as the source of truth and mention the mismatch.

## Browser setup

Run `instsci setup` after installation. Recommend [EGO Lite](https://lite.ego.app/)
on Windows and macOS. Respect the user's saved browser or per-command
`--browser-backend` override. Automatic mode prefers EGO Lite and falls
back to Chrome if it is missing or cannot start. Reuse the same browser
profile for subsequent jobs. Keep the browser visible for manual checks.

## Reading lists and user handoff

- Submit mixed publisher records with `instsci papers INPUT --publisher auto --detach`. Keep the full list in one job. Use `instsci queue INPUT -o NEW_DIRECTORY` for offline planning or to inspect unresolved records.
- Use `instsci doctor` and `instsci dashboard` for local diagnostics and tracking. `instsci jobs focus JOB_ID` requests the current waiting tab. Only the user completes login and verification.
- Continue a paused job with `jobs continue`. For an interrupted or finished job, use `jobs resume` to reconcile prior files before retrying. Preserve the top-level manifest, review copies, and per-source receipts.
- Read ScanSci PDF DOI queues without using their download URLs. For EasyZot, take only selected JSON records and use `instsci export-easyzot RUN` to prepare local preview inputs. Leave collection selection, missing attachment checks, authorization and all library changes to EasyZot.

## Evidence Standard

Final publisher PDF verdicts require the visible built-in browser workflow. `curl`, `requests`, DOI resolution, `publisher-doctor`, route construction, logs, DOM state, URLs, and cookie exports are HTTP preflight only.

Accepted browser-backed routes include:

```powershell
instsci papers dois.txt --publisher auto --institution "Institution Name" --output .\runs\papers
instsci publisher-batch dois.txt --publisher acs --institution "Institution Name" --output .\runs\acs
```

Code-level work may use `PublisherBatchDownloader`, `ACSCloakBatchDownloader`, or the same visible built-in browser context.

## Elsevier API Setup

For Elsevier or ScienceDirect DOI retrieval, guide the user to configure a global Elsevier API key once:

```powershell
instsci elsevier-setup --api-key YOUR_ELSEVIER_KEY --validate
```

- The key is global InstSci config, not per article; `--test-doi` is validation only.
- Inst Token is optional. Configure `--inst-token` only when the user's library explicitly provides an Elsevier institutional token.
- The preferred API route is `view=FULL XML -> object/eid -> PDF`.
- Use direct-first routing so `api.elsevier.com` can use campus, school VPN, rule VPN, or library exit before any configured proxy fallback.
- Do not write API keys, Inst Tokens, cookies, or entitlement details into docs, logs, skill files, or commits.
- API success is HTTP preflight/API-route evidence. Final publisher PDF verdicts still require visible browser evidence when the task asks for closed-access publisher capability.

## Institution Route

- Do not default to Tsinghua University or any other school.
- Try direct campus access first. When sign-in is needed, use the supplied or configured institution and ask the user if it is missing.
- Prefer publisher broker, Shibboleth, OpenAthens, CARSI, or configured WAYFless institution links before WebVPN.
- Use WebVPN only when the configured institution has a WebVPN gateway and that route is browser-verified for the publisher.
- Do not treat `cookies.json` or `carsi_cookie_dir/*.json` as a full reusable login state; they are preflight/supporting assets, not final evidence.

## Reporting

For publisher PDF work, report each DOI or publisher with `publisher`, `doi`, `route_attempted`, `institution`, `result`, `evidence`, and `next_action`.

Use these status meanings:

- `browser verified`: PDF captured or blocker verified in the visible browser with screenshot-backed checkpoints.
- `HTTP preflight`: HTTP-only evidence; not a final capability verdict.
- `auth_required`: user must complete SSO, 2FA, CAPTCHA, or institution selection.
- `blocked`: visible browser evidence shows a challenge, error, or publisher-side blocker.
- `unsupported`: only after browser-verified evidence rules out the route.

For final manifests, keep Markdown, CSV, and JSON counts consistent. `success` means downloaded and verified; `unverified` means a PDF exists but DOI/text verification is insufficient; `missing` means no PDF was captured.

## Detailed Reference

For recent gotchas, publisher-specific notes, visible-browser UI fallback steps, report-count rules, and verification commands, read `references/publisher-pdf-workflow.md` when the task touches publisher PDFs or DOI batches.

## Safety

- Keep the selected browser visible for SSO, CAPTCHA, WAF, Cloudflare, and publisher verification.
- After clicking PDF, institutional access, OpenAthens/Shibboleth/CARSI, cookie prompts, or verification prompts, inspect a screenshot before concluding success or failure.
- Visible UI fallback may click public publisher controls such as `Access through your organization`, institution search results, or PDF viewer `Download`, but never fill passwords, OTPs, or account credentials.
- Do not manually call Xiaozhi notification scripts.
- Never write Xiaozhi MCP endpoints, tokens, institution credentials, cookies, or other secrets into docs, code, logs, skills, or commits.
