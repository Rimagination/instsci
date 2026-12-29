# Browser backends

InstSci defaults to `auto`. It starts [EGO Lite](https://lite.ego.app/) when
installed on Windows or macOS. If EGO Lite is missing or fails to start, it
uses Chrome via Patchright. The selection stays fixed during publisher login,
verification and downloads. A previous success in Chrome never overrides
an available EGO Lite installation.

Run `instsci setup` after installing InstSci. It offers to open the official
download page when EGO Lite is missing. Use `instsci setup --open-ego-download`
to request the link in a browser. Installation is optional and user-controlled.
`instsci browser-doctor` reports the preference, resolved backend and availability.

| Backend | How it runs | Install | Platform |
| --- | --- | --- | --- |
| `ego-lite` | Dedicated EGO Lite window or an explicitly configured connection | [Desktop app](https://lite.ego.app/) | Windows / macOS |
| `chrome` or `patchright` | Chrome or bundled Chromium | Chrome or `patchright install chromium` | Windows / macOS / Linux |
| `cloakbrowser` | Optional Chromium | `pip install "instsci[cloakbrowser]"` | Windows / macOS / Linux |
| `camoufox` | Optional Firefox | `pip install "instsci[camoufox]"` | Windows / macOS / Linux |

Use `instsci setup --browser-backend chrome` to save Chrome as your preference
and `instsci setup --browser-backend auto` to restore automatic fallback. Existing
configurations with a saved backend remain pinned until changed.

## Publisher network

`papers` and `publisher-batch` accept `--network`. The saved setting is
`publisher_network`. The choice is part of the broker identity and is preserved
when a detached job resumes.

| Mode | New managed Chromium window | Existing EGO Lite connection |
| --- | --- | --- |
| `auto` (default) | Direct | Preserve the attached browser's network |
| `direct` | Direct | Reject a connection with unknown routing |
| `system` | Use system settings | Preserve the attached browser's network |

Direct mode starts the dedicated publisher browser without the system proxy.
It also disables environment proxy discovery on associated PDF requests,
including redirects. It never edits the system proxy. A VPN, TUN device,
network gateway or enterprise policy may still route the traffic. Use
`system` where a proxy is required. Camoufox follows system settings in
`auto` and rejects explicit direct mode.

Leave `ego_lite_cdp_url` empty for a dedicated EGO Lite window.
InstSci selects a local port and keeps the same profile on restart.
Use a separate profile or stop its broker before changing network modes.

The article is checked before prompting for an institution. A matching PDF
confirms access. A session that works without a new login may be using IP
authorization or a previous sign-in. Repeated verification page reloads
pause the batch. Inspect the affected publisher tab before resuming.

## Reusing an institutional session

With the default broker enabled, `papers` and `publisher-batch` share one visible
browser across compatible jobs. Within the chosen backend, a session with a
verified PDF match for the target publisher takes priority. InstSci checks
the article again because authorization can expire.

Use `--browser-backend chrome` (alias for `patchright`) or
`--browser-backend ego-lite` to pin the backend. A per-command EGO Lite CDP URL
also selects EGO Lite unless a backend is specified. These overrides do not change
the saved browser preference. The broker keeps institutional login visible.

The institution and profile must match. An older worker with no identity metadata
must be stopped before reusing its profile. The owner key printed by the CLI can
differ from the publisher of the current article. Use
`instsci session-broker-status -p OWNER --json` to check the backend and list of
previously verified publishers. Stopping that owner affects all of its jobs.

A rate limit, stalled sign-in redirect, unresolved verification challenge or
browser disconnect pauses further requests in the batch. The manifest
distinguishes skipped papers from attempted downloads. Resolve the issue
before resuming a detached job with
`instsci jobs resume JOB_ID`. Reopening a profile can still require manual login.

### Troubleshooting publisher sign-in

- **Wiley** uses its own institution picker. InstSci looks for the configured
  institution there. If the identity provider returns an empty, fully loaded
  plain-text response twice in a row on the same page, InstSci restarts from
  the article once. It leaves sign-in forms and verification prompts for you.
  A second empty response after the restart stops the batch with
  `sso_redirect_stalled`.
- **ScienceDirect** can verify the article and its PDF separately.
  Keep the PDF tab open while you complete the file site's prompt. InstSci
  waits in that tab and reports a separate prompt for each host. If the
  challenge repeats, note the affected hostname and the reference number on
  the verification page for publisher support. Avoid sharing signed PDF links.

## Configuration

Add these keys to `~/.instsci/config.json` or pass them on the command line:

| Key | Default | Meaning |
| --- | --- | --- |
| `browser_backend` | `auto` | EGO Lite first or a pinned backend from the table above |
| `browser_headless` | `false` | Keep institutional login visible |
| `browser_humanize` | `true` | CloakBrowser only |
| `browser_executable` | `""` | Optional Chrome/Chromium path for Patchright |
| `ego_lite_cdp_url` | `""` | Explicit attachment, e.g. `http://127.0.0.1:9351` |
| `ego_lite_executable` | `""` | Path to the EGO Lite desktop binary |
| `ego_lite_auto_launch` | `false` | Allow starting the app on a specified unused local CDP port |
| `ego_lite_user_data_dir` | `""` | Override the dedicated EGO Lite profile directory |
| `ego_lite_launch_timeout` | `20` | Seconds to wait for the CDP endpoint |

Per-command examples:

```bash
instsci fetch 10.1038/s41586-020-2649-2 --browser-backend cloakbrowser
instsci papers dois.txt --publisher auto --browser-backend camoufox
instsci papers dois.txt --publisher auto --browser-backend ego-lite \
  --ego-lite-cdp-url http://127.0.0.1:9351
```

`browser_headless` is deliberately `false` by default: SSO, 2FA, CAPTCHA, and
publisher verification need a visible window. `--browser-headless` is opt-in.

## EGO Lite profiles and connections

The default profile is `~/.instsci/ego-lite-profile`. A custom profile base such
as `--browser-profile /work/session` uses `/work/session-ego-lite` to keep
Chrome and EGO Lite data separate. Reuse the same directory across batches
to retain browser settings. Changing the download directory does not create
a new profile. A saved `ego_lite_user_data_dir` takes precedence.

InstSci initializes its own dedicated profile to skip EGO Lite’s multi-step
welcome survey. It leaves existing settings and privacy choices untouched.
The desktop app can still ask about usage reporting. Explicitly supplied
EGO Lite data directories keep their own first-run behavior.

InstSci starts its own browser on a local port and requests a clean shutdown
when the session ends. To reuse an independently opened browser, supply
`--ego-lite-cdp-url http://127.0.0.1:9351` with the port you configured.
InstSci disconnects from that browser without closing it. Keep the debugging
port private and local to your machine.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `ego-lite is not reachable over CDP` | Start ego lite with `--remote-debugging-port=9351`, or enable the CDP port in Settings; then set `ego_lite_cdp_url`. |
| `/json/version` returns 404 | The port is a web server, not Chromium CDP. Check the port in ego lite Settings. |
| Browser opens but SSO is invisible | Remove `--browser-headless`; institutional login needs a visible window. |
| patchright cannot launch | Install Google Chrome, or run `patchright install chromium`; alternatively set `browser_executable`. |
| cloakbrowser asks for a license key | Use `cloakbrowser<0.7` (the extra pins it) or install a key for 0.7+. |
| Wrong backend resolved | Check `instsci browser-doctor`. Use `instsci setup --browser-backend auto` to clear a saved pin. |

## Legal boundary

InstSci is legal-channel only: Open Access, publisher APIs, and the user's own
institutional entitlement. None of these backends adds grey sources. Keep the
browser visible for SSO/verification and let the user complete manual checks.
