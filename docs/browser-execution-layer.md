# InstSci browser execution layer

This document records the boundaries of the current checkout. The earlier
execution-layer design can be found at Git revision `a24cad5`; commands and
features described there must be checked against the current CLI before use.

## Backends

The default `browser_backend` is `auto`. InstSci prefers EGO Lite and falls
back to Chrome via Patchright at startup. Pin `ego-lite`, `chrome`,
`patchright`, `cloakbrowser` or `camoufox` to override it. All backends expose the same
`launch()` / `launch_persistent_context()` Playwright sync contract. See
[`browser-backends.md`](browser-backends.md) for setup and lifecycle rules.

## Runtime ownership

- `PublisherBatchDownloader` owns publisher navigation, capture, diagnostics,
  and PDF verification in the visible configured browser runtime.
- The default `papers` and `publisher-batch` routes submit to a long-lived
  publisher broker. `run_records_with_context` reuses its existing context.
- Standalone `run_records` owns the contexts it launches and closes them.
- An attached diagnostic controller must preserve browser identity, storage,
  lifecycle, and download ownership. Institution credentials and human
  verification remain user actions in the visible browser.
- Final publisher capability claims require the screenshot-backed browser
  evidence described in `AGENTS.md`; an HTTP response is preflight evidence.

## Mixed reading lists

`papers --publisher auto` groups by publisher in first-seen order. For unknown
or conflicting publisher hints, the optional preflight reads the DOI redirect
without following an arbitrary target. `publisher_workflow.execute_job` runs
groups serially in one compatible visible context. The parent manifest keeps
input order, unknown publishers and every original source key.

Job controls are cooperative. Only the broker handles the browser. A focus or
skip request expires and names a specific wait. Pausing a manual step extends
its wait deadline. The CLI, dashboard and MCP view share the same progress model.
See [reading lists and handoff](reading-lists.md).

## Retry and recovery

`retry_policy.failure_category` classifies failures as `transient`,
`human_action`, `access_denied`, or `attention_required`. Unknown reasons need
inspection. The existing mixed `challenge_or_viewer_timeout` state requires
human attention because it can represent a CAPTCHA or WAF checkpoint.

The publisher cooldown follows `Retry-After` or defaults to 15 minutes.
Throttling one publisher leaves other groups runnable. A browser disconnect
stops the remaining groups. For eligible transient failures, automatic retry
makes one additional pass. It waits
30 seconds before the pass, uses one worker, and waits 5 seconds between items.
The broker route retains the exact context object throughout this process.
`--no-retry` disables the pass and its cooldown. Final summaries distinguish
eligible records, actual retry attempts, successful retries, and remaining
failure categories; the last retry outcome supplies the current reason.

`instsci jobs resume JOB_ID` selects unfinished records, including records absent
from a partial final manifest. `--transient-only` limits selection to classified
temporary failures. Explicit recovery disables the old skip-attempted flag so
its selected records actually run. Complete login or verification in the
visible browser before resuming human-action records.

The per-DOI SQLite checkpoint and legacy partial JSON records survive a missing
final manifest. Recovery rechecks the PDF envelope, any stored digest, and
article identity. A resumed job carries forward intact documents and writes a
new cumulative manifest. Only verified articles appear in the PDF handoff.

This policy controls retry scheduling. It does not solve verification prompts,
bypass the configured browser backend, or certify publisher access. Local mocked
tests cover scheduling, context identity and recovery selection; actual access
checks still follow `AGENTS.md`.
