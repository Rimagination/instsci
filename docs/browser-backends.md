# Browser backends

InstSci needs a Playwright-compatible browser for publisher and institutional
workflows. The backend is selected by `browser_backend` and can be overridden
per command with `--browser-backend`.

| Backend | How it runs | Install | Platform |
| --- | --- | --- | --- |
| `patchright` (default) | Local Chrome via `channel="chrome"`, or patchright's bundled Chromium | base install | Windows / macOS / Linux |
| `cloakbrowser` | Optional stealth Chromium | `pip install "instsci[cloakbrowser]"` | Windows / macOS / Linux |
| `camoufox` | Optional anti-detect Firefox | `pip install "instsci[camoufox]"` | Windows / macOS / Linux |
| `ego-lite` | Attach over CDP to a running [ego lite](https://github.com/citrolabs/ego-lite) desktop browser | no Python package; install the ego lite app | Windows / macOS |

`instsci browser-doctor` prints the resolved backend, availability, the ego-lite
CDP URL, and the optional backends it can see.

## Configuration

Add these keys to `~/.instsci/config.json` or pass them on the command line:

| Key | Default | Meaning |
| --- | --- | --- |
| `browser_backend` | `patchright` | `patchright`, `cloakbrowser`, `camoufox`, or `ego-lite` |
| `browser_headless` | `false` | Institutional SSO needs a visible window |
| `browser_humanize` | `true` | CloakBrowser only; ignored by other backends |
| `browser_executable` | `""` | Optional Chrome/Chromium path for patchright |
| `ego_lite_cdp_url` | `""` | e.g. `http://127.0.0.1:9351`; empty probes 9351 and 9222 |
| `ego_lite_executable` | `""` | Optional `ego-browser` path for auto-launch |
| `ego_lite_auto_launch` | `false` | Start ego lite if the CDP endpoint is not reachable |
| `ego_lite_user_data_dir` | `""` | Profile used only when InstSci auto-launches ego lite |
| `ego_lite_launch_timeout` | `20` | Seconds to wait for the CDP endpoint |

Per-command examples:

```bash
instsci fetch 10.1038/s41586-020-2649-2 --browser-backend cloakbrowser
instsci papers dois.txt --publisher auto --browser-backend camoufox --browser-headless
instsci papers dois.txt --publisher auto --browser-backend ego-lite \
  --ego-lite-cdp-url http://127.0.0.1:9351
```

`browser_headless` is deliberately `false` by default: SSO, 2FA, CAPTCHA, and
publisher verification need a visible window. `--browser-headless` is opt-in.

## ego lite over CDP

ego lite is a closed-source Chromium-based desktop browser from Citro Labs. It
has no Python package. InstSci attaches to its Chromium remote debugging port:

1. Start ego lite with the port enabled. The documented launch shape is:

   ```bash
   ego-browser --remote-debugging-port=9351
   ```

   Some builds expose the CDP port in ego lite Settings instead. Use whichever
   path your build provides; InstSci only needs `http://127.0.0.1:<port>` to
   answer `/json/version`.

2. Point InstSci at it:

   ```bash
   instsci fetch 10.1038/s41586-020-2649-2 --browser-backend ego-lite \
     --ego-lite-cdp-url http://127.0.0.1:9351
   ```

   Or persist it:

   ```bash
   instsci config-cmd browser_backend ego-lite
   instsci config-cmd ego_lite_cdp_url http://127.0.0.1:9351
   ```

3. If the endpoint is not reachable and `ego_lite_executable` is set, enable
   auto-launch (default off):

   ```bash
   instsci config-cmd ego_lite_auto_launch true
   instsci config-cmd ego_lite_executable "C:\Path\to\ego-browser.exe"
   ```

Lifecycle rules:

- InstSci **never** sends `Browser.close` to ego lite; it stops the Playwright
  client and leaves the app running.
- Existing contexts are reused so the user's logins/cookies are available.
  InstSci patches `context.close()` to a no-op for a reused context; only pages
  it creates are closed.
- If InstSci auto-launched the app, it terminates only that process on cleanup.
- Linux is rejected with a clear message: ego lite currently ships macOS and
  Windows builds only.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `ego-lite is not reachable over CDP` | Start ego lite with `--remote-debugging-port=9351`, or enable the CDP port in Settings; then set `ego_lite_cdp_url`. |
| `/json/version` returns 404 | The port is a web server, not Chromium CDP. Check the port in ego lite Settings. |
| Browser opens but SSO is invisible | Remove `--browser-headless`; institutional login needs a visible window. |
| patchright cannot launch | Install Google Chrome, or run `patchright install chromium`; alternatively set `browser_executable`. |
| cloakbrowser asks for a license key | Use `cloakbrowser<0.7` (the extra pins it) or install a key for 0.7+. |
| Wrong backend resolved | `instsci browser-doctor`; an unknown `browser_backend` falls back to patchright, while `ego-lite` is explicit-only and fails with setup instructions. |

## Legal boundary

InstSci is legal-channel only: Open Access, publisher APIs, and the user's own
institutional entitlement. None of these backends adds grey sources. Keep the
browser visible for SSO/verification and let the user complete manual checks.
