# X Carousel Publisher

**GBS Playbook 04 // Sven** — one manifest, one command, a native carousel of up to 4 images on X.

My current X strategy: no outbound link in the main post and no automatic self-reply. End the post with the repo name as plain text, for example `On GitHub: BenFrohman/x-carousel-publisher`. If someone asks for the link in the comments, reply to that person with it. Space separate posts out instead of publishing them back to back. This is my own strategy, based on a suspicion that self-reply links hurt reach; I haven't proven how X's algorithm treats either format, and this tool doesn't measure reach.

The kit includes a Grok Bot skill ([skill/SKILL.md](skill/SKILL.md)), a zero-dependency Python 3 CLI ([scripts/x_drop.py](scripts/x_drop.py)) and 5 cards ([cards/](cards/)).

## The drop manifest

[`examples/playbook01-drop.json`](examples/playbook01-drop.json) is a default drop (GBS Playbook 01, Token-Budget Autopilot). It publishes one post:

```json
{
  "name": "GBS Playbook 01 - Token-Budget & Usage Autopilot",
  "main_text": "Your agent burns tokens on build logs, lockfiles and base64 blobs.\n\nGBS Playbook 01: Token-Budget & Usage Autopilot. Filter shell output, web fetches and logs with token-gatekeeper.\n\n599,226 -> 7,837 tokens (-98.7%).\n\nMIT. On GitHub: BenFrohman/token-budget-autopilot",
  "main_images": [
    "playbook01-cards/card_01_cover.png",
    "playbook01-cards/card_02_problem.png",
    "playbook01-cards/card_03_pipeline.png",
    "playbook01-cards/card_04_autopilot.png"
  ]
}
```

Image paths are relative to the manifest file.

| Field | Lint |
|---|---|
| `main_text` | ≤ 280 X-weighted characters (URLs count 23, most non-Latin characters count 2); no outbound links (`http(s)://`, `www.`, bare domains) unless `--allow-links`; at most 2 hashtags (`--max-hashtags N`). A plain `owner/repo` name passes |
| `main_images` | at most 4; each file must exist, start with a PNG or JPEG header, have readable dimensions ≤ 8192 px, and be ≤ 5 MiB |
| `reply` (optional) | `{"enabled": false, "text": "...", "images": [...]}`. Off unless `enabled` is `true`. Text ≤ 280 X-weighted characters; at most 4 images, with the same image checks |
| `reply_text`, `reply_images` (legacy) | Older manifests with these fields still include their self-reply, with the same text and image checks |

### Optional self-reply

The self-reply is off by default. If you want one, add a `reply` block and set `"enabled": true`, or store the reply and pass `--with-reply` for a single run. [`examples/playbook01-optional-reply.json`](examples/playbook01-optional-reply.json) stores the install card as a disabled reply:

```bash
# Only the main post
python3 scripts/x_drop.py examples/playbook01-optional-reply.json --dry-run

# Preview the main post and the optional reply
python3 scripts/x_drop.py examples/playbook01-optional-reply.json --dry-run --with-reply

# Ignore the reply in an older manifest
python3 scripts/x_drop.py old-drop.json --dry-run --no-reply
```

`--with-reply` fails if the manifest has no reply content. `--no-reply` turns off any reply.

## Modes

| Command | What it does |
|---|---|
| `python3 scripts/x_drop.py validate drop.json` | Lint only (add `--json` for structured output) |
| `python3 scripts/x_drop.py drop.json --dry-run` | Lint + full preview (including the reply only if enabled) + URL-encoded `https://x.com/intent/post?text=...` fallback link (default mode) |
| `python3 scripts/x_drop.py drop.json --bundle [DIR]` | Lint, then export a copy-paste folder: `main_post.txt`, `main_01..04`, `intent_url.txt`, `README.txt`; adds `first_reply.txt` and reply images only if a reply is enabled |
| `python3 scripts/x_drop.py drop.json --publish --confirm` | Upload images to `POST {api-base}/2/media/upload`, post the main carousel with `media.media_ids`, post the optional reply only if enabled (with `reply.in_reply_to_tweet_id`), write `drop-receipt.json` |

Exit codes: `0` pass, `1` lint / validation / publish failure, `2` usage error.

### Publishing

- `--publish` **refuses without `--confirm`** and exits `1`. Only confirm after a human has reviewed the dry-run.
- `--publish` also refuses if the manifest fails validation.
- The OAuth 2.0 user access token is read only from `X_OAUTH2_ACCESS_TOKEN` (scopes `tweet.write`, `tweet.read`, `users.read`, `media.write`). It is never printed and never written to the receipt.
- `--api-base` (or `X_API_BASE`) overrides `https://api.x.com`, which is how the test suite points the publisher at a local mock X API v2 server.
- If an enabled reply fails after the main post goes live, the receipt records the live main post URL and says to post the first reply by hand; exit `1`.
- `drop-receipt.json` carries the main post URL, the reply URL if there was one, media ids, the manifest SHA-256, the API calls made, and a `receipt_sha256` stamp.

## Setting up `X_OAUTH2_ACCESS_TOKEN`

`--dry-run` and `--bundle` need no credentials. Only `--publish` needs a token, and it reads it only from the environment.

**1. Create or configure an X Developer app.** Sign in to the [X Developer Portal](https://developer.x.com/en/portal/dashboard) and create a Project and App (or open an existing App). Under the App's **User authentication settings**, enable **OAuth 2.0**. Choose the app type that fits your use (a confidential client such as **Web App** can refresh tokens; a **Native App** is a public client), set the callback and website URLs your OAuth 2.0 flow requires, and save. Your App's API access tier must allow posting and media upload.

**2. Request the required scopes.** When you authorize the App as your user with OAuth 2.0 Authorization Code Flow with PKCE, request these scopes:

| Scope | Why `x_drop.py` needs it |
|---|---|
| `tweet.write` | Create the main carousel post and any optional self-reply |
| `tweet.read` | Read post data returned by the API |
| `users.read` | Identify the authorized user |
| `media.write` | Upload the card images with `POST /2/media/upload` |

Add `offline.access` only if you want a refresh token so you can renew an expired access token without re-authorizing. Follow the portal's current OAuth 2.0 user-context guide for the exact authorization and token-exchange requests.

**3. Store the token only as an environment variable or vault environment secret.** Never paste the token into a file, manifest, script, workflow YAML, README, or git commit, and never pass it on a command line that gets saved in shell history.

Local shell, for the current session only (typed at a hidden prompt so it is not echoed or saved in history):

```bash
read -rs X_OAUTH2_ACCESS_TOKEN && export X_OAUTH2_ACCESS_TOKEN
```

GitHub Actions: save it as a repository secret named `X_OAUTH2_ACCESS_TOKEN` (**Settings → Secrets and variables → Actions → New repository secret**), then expose it to a step only through `env`:

```yaml
      - name: Publish approved drop
        env:
          X_OAUTH2_ACCESS_TOKEN: ${{ secrets.X_OAUTH2_ACCESS_TOKEN }}
        run: python3 scripts/x_drop.py drop.json --publish --confirm
```

Other environments: put it in your host's vault or secret manager as an environment secret with the same name. If a token is ever exposed, revoke it in the Developer Portal and issue a new one.

Check that the variable is present without printing its value:

```bash
[ -n "$X_OAUTH2_ACCESS_TOKEN" ] && echo "token is set" || echo "token is not set"
```

**4. Dry-run first, publish only after explicit human confirmation.**

```bash
# Always verify the manifest and preview the post first
python3 scripts/x_drop.py drop.json --dry-run

# Only after a human has reviewed the dry-run and explicitly approved posting
python3 scripts/x_drop.py drop.json --publish --confirm
```

`--publish` refuses without `--confirm`, and refuses if the manifest fails validation. After a successful publish, `drop-receipt.json` records the post URL (and the reply URL if enabled), media ids, the manifest SHA-256, the API calls made, and a `receipt_sha256` stamp. It never writes the token. `drop-receipt.json` is listed in `.gitignore`.

## Quickstart

```bash
git clone https://github.com/BenFrohman/x-carousel-publisher
cd x-carousel-publisher
python3 -m unittest discover -s tests -v
python3 scripts/x_drop.py examples/playbook01-drop.json --dry-run
python3 scripts/x_drop.py examples/playbook01-drop.json --bundle
```

Requires Python 3.9+ and nothing else. Re-render the cards (needs headless Chrome/Chromium and Pillow) with `python3 tools/render_cards.py`.

### Grok Bot skill install

```bash
mkdir -p .grok/skills/x-carousel-reply-chain-publisher
cp skill/SKILL.md .grok/skills/x-carousel-reply-chain-publisher/SKILL.md
```

## Verified results

All output below comes from local runs on Python 3.13.

- Unit tests: ~python3 -m unittest discover -s tests -v~ reports **Ran 84 tests** and ~OK~. They cover the valid dry-run and intent URL, the shipped examples, JPEG acceptance, bundle export, lint failures (outbound links, bare domains, ~--allow-links~, character limits, too many or invalid images, hashtag spam, missing or invalid manifests), refusal to publish without ~--confirm~, with failing lint, or without a token, the mocked end-to-end publish of a single carousel, the optional reply enabled through the manifest or ~--with-reply~, legacy manifests with replies, ~--no-reply~, reply failure after a live main post, and the phone approval queue.
- Example dry-run: ~python3 scripts/x_drop.py examples/playbook01-drop.json --dry-run~ exits ~0~:

~~~
x-drop 1.0.0  manifest: examples/playbook01-drop.json

LINT
  [PASS] main_images.count      4 image(s) (max 4)
  [PASS] main_images.file       playbook01-cards/card_01_cover.png: PNG 1600x1050, 560956 bytes
  [PASS] main_images.file       playbook01-cards/card_02_problem.png: PNG 1600x1050, 149183 bytes
  [PASS] main_images.file       playbook01-cards/card_03_pipeline.png: PNG 1600x1050, 124983 bytes
  [PASS] main_images.file       playbook01-cards/card_04_autopilot.png: PNG 1600x1050, 103968 bytes
  [PASS] main_text.length       main_text is 267/280 X-weighted characters
  [PASS] main_text.links        no outbound links in main_text
  [PASS] main_text.hashtags     0 hashtag(s) in main_text (max 2)

MAIN POST (native carousel, no outbound link)
  ------------------------------------------------------------
  | Your agent burns tokens on build logs, lockfiles and base64 blobs.
  | 
  | GBS Playbook 01: Token-Budget & Usage Autopilot. Filter shell output, web fetches and logs with token-gatekeeper.
  | 
  | 599,226 -> 7,837 tokens (-98.7%).
  | 
  | MIT. On GitHub: BenFrohman/token-budget-autopilot
  ------------------------------------------------------------
  length: 267/280
  images: 4
    1. playbook01-cards/card_01_cover.png  [PNG 1600x1050, 547.8 KiB, sha256 1dacdeaf4087]
    2. playbook01-cards/card_02_problem.png  [PNG 1600x1050, 145.7 KiB, sha256 b86ff997acbe]
    3. playbook01-cards/card_03_pipeline.png  [PNG 1600x1050, 122.1 KiB, sha256 49f4669864af]
    4. playbook01-cards/card_04_autopilot.png  [PNG 1600x1050, 101.5 KiB, sha256 20a77ff028c2]

FIRST REPLY: none (only the main post will be published)

INTENT LINK (opens the X composer prefilled with main_text; attach images by hand)
  https://x.com/intent/post?text=Your%20agent%20burns%20tokens%20on%20build%20logs%2C%20lockfiles%20and%20base64%20blobs.%0A%0AGBS%20Playbook%2001%3A%20Token-Budget%20%26%20Usage%20Autopilot.%20Filter%20shell%20output%2C%20web%20fetches%20and%20logs%20with%20token-gatekeeper.%0A%0A599%2C226%20-%3E%207%2C837%20tokens%20%28-98.7%25%29.%0A%0AMIT.%20On%20GitHub%3A%20BenFrohman%2Ftoken-budget-autopilot

x-drop PASSED: 8/8 checks passed, 0 failed
```

- Link lint: adding the repo URL to the example's `main_text` fails with `[FAIL] main_text.links outbound link(s) in main_text: https://github.com/BenFrohman/token-budget-autopilot` and exits `1`.
- Bundle: `--bundle` writes `main_post.txt, main_01.png, main_02.png, main_03.png, main_04.png, intent_url.txt, README.txt`. Exporting again into the same folder removes reply files left by the earlier export.
- Cards: 5/5 cards at 1600x1050 in `cards/`.

## Visual playbook

| Card | File |
|---|---|
| Cover | [cards/card_01_cover.png](cards/card_01_cover.png) |
| 01 / End with the repo name | [cards/card_02_why.png](cards/card_02_why.png) |
| 02 / One JSON drop manifest | [cards/card_03_manifest.png](cards/card_03_manifest.png) |
| 03 / Dry-run, intent link, or one-shot publish | [cards/card_04_flow.png](cards/card_04_flow.png) |
| 04 / Run it in 30 seconds | [cards/card_05_quickstart.png](cards/card_05_quickstart.png) |

![Cover](cards/card_01_cover.png)

## CI

[.github/workflows/ci.yml](.github/workflows/ci.yml) runs on `ubuntu-24.04` with a Python 3.9 and 3.12 matrix: compiles the scripts, runs the unit tests (including the local mock X API end-to-end publish), and runs the example dry-run, validate, and bundle.

## Limits

- The character count approximates X's weighted length; unusual emoji sequences can differ by a few characters.
- The intent link prefills text only; images must be attached by hand.
- Publishing to the real X API was not exercised in this repository; the publish path is verified against a local mock of the X API v2 endpoints.

## Phone approval queue (`scripts/x_queue.py`)

A small self-hosted web app that works like a drafts folder you control from your phone. Drop manifests wait in a queue folder. When a post is ready, the open page pops it up by itself as a bottom sheet showing the full main text, up to 4 images, and the self-reply if one is enabled, with **Approve & post**, **Not now** and **Skip**. The sheet is the confirm step: one deliberate tap on **Approve & post** publishes the main post with its images, then the self-reply if one is enabled. Nothing is posted until you tap Approve.

This is a local queue on the computer running it. It does **not** write to X's own Drafts folder; no X API endpoint for that was found.

### Try it in demo mode (no token, cannot reach X)

```bash
mkdir -p demo-queue
python3 scripts/x_queue.py --queue demo-queue --add examples/playbook01-drop.json
python3 scripts/x_queue.py --demo --queue demo-queue
# open http://127.0.0.1:8765/
```

Demo mode uses a simulated X inside the same process. It needs no token, makes no network calls, and is labelled **DEMO MODE: simulated X. Nothing can reach X.** on the page. To demo a reply failure, first run `python3 scripts/x_queue.py --queue demo-queue --add examples/playbook01-optional-reply.json --with-reply`. Then start the demo with `--demo-fail-reply playbook01-optional-reply` to see a failed first reply and the **Retry first reply only** button, or with `--demo-uncertain-reply playbook01-optional-reply` to see the "Check X before retrying" state.

### Run it for real

```bash
python3 scripts/x_queue.py --queue my-queue --add path/to/drop.json   # repeat for each post
python3 scripts/x_queue.py --queue my-queue                           # live mode, http://127.0.0.1:8765/
```

Add `--with-reply` or `--no-reply` to `--add` to override the manifest's reply setting in the queued copy. `--add` copies the manifest and its images into the queue folder and rewrites image paths to be relative, so the queue is self-contained. Live mode reads the token only from `X_OAUTH2_ACCESS_TOKEN` on the server (same scopes as `x_drop.py`: `tweet.write`, `tweet.read`, `users.read`, `media.write`). The token is never sent to the browser, logged, or written to the queue or receipts. If it is not set, the page says so and Approve refuses.

### How the queue behaves

| Item | Behaviour |
|---|---|
| Queue items | Ordinary `x_drop.py` drop manifests (`<name>.json`) in the queue folder, linted with the same checks as `x_drop.py`. Images must be inside the queue folder. |
| Status | `pending`, `publishing`, `posted`, `failed`, `skipped`, stored in `<queue>/.queue-state/` on disk, so it survives restarts. |
| `ready_at` (optional) | Add `"ready_at": "2026-12-23T09:00:00-06:00"` to a manifest (no offset means the server's local time). The pop-up appears at that time. It only prompts and never auto-posts. |
| Not now | Snoozes the post for 10 minutes (`--snooze-minutes N`); **Show now** brings it back early. The next ready post pops up. |
| Skip | Marks the post skipped; **Move back to queue** restores it. |
| Lint failure | The post shows why it fails and its Approve button is disabled; the server also refuses it. |
| Result | After posting, the sheet shows the live links, then closes itself after about 4 seconds and the next ready post follows. |
| Notes | The Notes box is saved on the server as you type and restored after a reload, app switch or eviction. Which sheet is open is also decided by the server, so the page comes back where you left it. |

### Safety properties

- **Approve is idempotent.** The item is claimed on disk before anything is sent. Double taps, reloads, concurrent requests, a second browser, or a second tap after posting return the current state and never post again. Only one server may serve a queue folder at a time.
- **Main posted, reply failed.** If X clearly rejects the reply, the sheet says the main post is live, links it, and offers **Retry first reply only**. The main post is never sent again.
- **Uncertain outcomes are never retried automatically.** If the connection drops or times out after a post request was sent, or X returns a 5xx, or the server restarts while a post request was in flight, the item is marked "may or may not have gone out. Check X before retrying" and has no retry button. Check your X profile, then post by hand if needed.
- A restart during image upload, before any post request, returns the item to pending. A restart after the main post but before the reply request offers the reply-only retry.
- An expired or revoked token (HTTP 401) shows a clear message telling you to set a fresh `X_OAUTH2_ACCESS_TOKEN` and restart; nothing is marked as posted.
- Each publish writes `<queue>/.queue-state/<item>.receipt.json` with post ids, URLs, API calls and attempts, never the token.

### Access and network

- The server binds to `127.0.0.1` by default, so only the same computer can open it.
- Any other bind address (for example `--host 0.0.0.0`) requires a passcode of at least 8 characters in the `X_QUEUE_PASSCODE` environment variable, otherwise the server refuses to start. Set it with a hidden prompt, for example `read -rs X_QUEUE_PASSCODE && export X_QUEUE_PASSCODE`.
- Passcode checks use a constant-time comparison. After 5 wrong attempts the address is locked out, starting at 30 seconds and doubling up to 5 minutes. A successful login sets an `HttpOnly; SameSite=Strict` session cookie.
- Every state-changing request must be JSON from the same origin. With a passcode it must also carry the session's CSRF token; without one it must carry the `X-Requested-With: x-queue` header.
- Images are served only by item id and index, only from inside the queue folder; path traversal returns 404. Post text is rendered as text, never as HTML, and a strict Content-Security-Policy is sent.
- **Using it from your phone:** the phone must be able to reach the computer running the server. Binding to the network needs the passcode, and plain HTTP on a shared Wi-Fi or hotspot is not private: anyone on that network could read the passcode and session. Prefer a private tunnel or VPN (for example Tailscale or an SSH tunnel) or put HTTPS in front of it, and do not expose it to the public internet.

### Phone notifications when the page is closed

Not included. Notifying a closed page needs Web Push: HTTPS (a secure context), a service worker, and a push subscription. On iPhone and iPad, Web Push only works for a web app added to the Home Screen (iOS/iPadOS 16.4 or later), and permission must be requested from a tap. Sending a push also needs VAPID signing (ECDSA P-256), message encryption, and outbound HTTPS to the browser vendors' push services, which goes beyond a stdlib-only tool and would need a hosting setup with HTTPS. Notification action buttons (an Approve button inside the notification) are not supported by Safari, including iPhone Home Screen web apps, per MDN browser compatibility data; Chrome on Android supports them. Even where supported, a notification button would have to go through the same passcode session and the same idempotent Approve on the server. For now, keep the page open, or open it when you want to check the queue.

### Verified

- `python3 -m unittest discover -s tests -v` runs the queue tests against a local mock of the X API v2 on `127.0.0.1` and in demo mode, with the real `X_OAUTH2_ACCESS_TOKEN` removed from the environment. They cover: nothing posts before Approve; main then reply posted once; double taps and 8 concurrent Approves post once; restart after posting does not repost; restart mid-send is uncertain and never retried; dropped connection, timeout and 5xx are uncertain; 4xx returns to pending; expired token message; missing token refuses; reply failure then reply-only retry (double-tapped) without reposting the main post; reply timeout is uncertain with no retry; lint failure refused; changed manifest refused; `ready_at` only prompts; Not now, Skip, moving back to the queue and notes persist across restart; image path traversal returns 404; CSRF checks; text rendered as text; token absent from responses and files; second server on the same queue refused; non-loopback bind without passcode refused; passcode cookie flags, CSRF and lockout; demo mode without a token never contacts the mock.
- A headless Chrome run at 390x844 in demo mode with the Playbook 01 content checked the pop-up, Not now, reload restore, lint failure, double tap, reply failure with reply-only retry, posted result and auto-close, and the uncertain state.
- **Live publishing from the queue to the real X API was not exercised.** Only the mock and the demo simulation were used.

## License

MIT © 2026 Benjamin Frohman. See [LICENSE](LICENSE).
