# X Carousel & Reply-Chain Publisher

**GBS Playbook 04 // Sven** — one-command 4-card native carousel + instant link-in-reply drops built for maximum X reach.

The main post is pure native media: up to 4 image cards, no outbound link, no hashtag spam. The install card (Card 5) and the repo URL go in the **immediate first self-reply**, so readers who click in get the link with zero friction while the main post stays eligible for full native feed distribution. (Link-in-reply is a widely reported ranking heuristic, not a published guarantee.)

The kit pairs a drop-in Grok Bot skill ([skill/SKILL.md](skill/SKILL.md)) with a standalone, zero-dependency Python 3 CLI ([scripts/x_drop.py](scripts/x_drop.py)) and a 5-card visual playbook ([cards/](cards/)).

## The drop manifest

[`examples/playbook01-drop.json`](examples/playbook01-drop.json) models a real 4+1 Sven playbook drop (GBS Playbook 01, Token-Budget Autopilot):

```json
{
  "name": "GBS Playbook 01 - Token-Budget & Usage Autopilot",
  "main_text": "Your agent burns tokens on build logs, lockfiles and base64 blobs.\n\nGBS Playbook 01: Token-Budget & Usage Autopilot. Gate shell output, web fetches and logs through token-gatekeeper before they hit context.\n\n599,226 -> 7,837 tokens (-98.7%).\n\nMIT repo in the reply.",
  "main_images": [
    "playbook01-cards/card_01_cover.png",
    "playbook01-cards/card_02_problem.png",
    "playbook01-cards/card_03_pipeline.png",
    "playbook01-cards/card_04_autopilot.png"
  ],
  "reply_text": "MIT repo: https://github.com/BenFrohman/token-budget-autopilot\nGate it wraps: https://github.com/BenFrohman/token-gatekeeper",
  "reply_images": [
    "playbook01-cards/card_05_install.png"
  ]
}
```

Image paths are relative to the manifest file.

| Field | Lint |
|---|---|
| `main_text` | ≤ 280 X-weighted characters (URLs count 23, most non-Latin characters count 2); no outbound links (`http(s)://`, `www.`, bare domains) unless `--allow-links`; at most 2 hashtags (`--max-hashtags N`) |
| `main_images` | at most 4; each file must exist, start with a PNG or JPEG header, have readable dimensions ≤ 8192 px, and be ≤ 5 MiB |
| `reply_text` | ≤ 280 X-weighted characters; links are expected here |
| `reply_images` | at most 4; same image checks (Card 5 install card) |

## Modes

| Command | What it does |
|---|---|
| `python3 scripts/x_drop.py validate drop.json` | Lint only (add `--json` for structured output) |
| `python3 scripts/x_drop.py drop.json --dry-run` | Lint + full preview of both posts + URL-encoded `https://x.com/intent/post?text=...` fallback link (default mode) |
| `python3 scripts/x_drop.py drop.json --bundle [DIR]` | Lint, then export a copy-paste folder: `main_post.txt`, `main_01..04`, `first_reply.txt`, `reply_01`, `intent_url.txt`, `README.txt` |
| `python3 scripts/x_drop.py drop.json --publish --confirm` | Upload images to `POST {api-base}/2/media/upload`, post the main carousel with `media.media_ids`, upload the reply image, post the reply with `reply.in_reply_to_tweet_id`, write `drop-receipt.json` |

Exit codes: `0` pass, `1` lint / validation / publish failure, `2` usage error.

### Publishing

- `--publish` **refuses without `--confirm`** and exits `1`. Only confirm after a human has reviewed the dry-run.
- `--publish` also refuses if the manifest fails validation.
- The OAuth 2.0 user access token is read only from `X_OAUTH2_ACCESS_TOKEN` (scopes `tweet.write`, `tweet.read`, `users.read`, `media.write`). It is never printed and never written to the receipt.
- `--api-base` (or `X_API_BASE`) overrides `https://api.x.com`, which is how the test suite points the publisher at a local mock X API v2 server.
- If the main post goes live but the reply fails, the receipt records the live main post URL and says to post the first reply by hand; exit `1`.
- `drop-receipt.json` carries both post URLs, media ids, the manifest SHA-256, the API calls made, and a `receipt_sha256` stamp.

## Setting up `X_OAUTH2_ACCESS_TOKEN`

`--dry-run` and `--bundle` need no credentials. Only `--publish` needs a token, and it reads it only from the environment.

**1. Create or configure an X Developer app.** Sign in to the [X Developer Portal](https://developer.x.com/en/portal/dashboard) and create a Project and App (or open an existing App). Under the App's **User authentication settings**, enable **OAuth 2.0**. Choose the app type that fits your use (a confidential client such as **Web App** can refresh tokens; a **Native App** is a public client), set the callback and website URLs your OAuth 2.0 flow requires, and save. Your App's API access tier must allow posting and media upload.

**2. Request the required scopes.** When you authorize the App as your user with OAuth 2.0 Authorization Code Flow with PKCE, request these scopes:

| Scope | Why `x_drop.py` needs it |
|---|---|
| `tweet.write` | Create the main carousel post and the first self-reply |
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
# Always verify the manifest and preview both posts first
python3 scripts/x_drop.py drop.json --dry-run

# Only after a human has reviewed the dry-run and explicitly approved posting
python3 scripts/x_drop.py drop.json --publish --confirm
```

`--publish` refuses without `--confirm`, and refuses if the manifest fails validation. After a successful publish, `drop-receipt.json` records both post URLs, media ids, the manifest SHA-256, the API calls made, and a `receipt_sha256` stamp. It never writes the token. `drop-receipt.json` is listed in `.gitignore`.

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

- Unit tests: `python3 -m unittest discover -s tests -v` reports **Ran 31 tests** and `OK`. They cover the valid dry-run and intent URL, the shipped example, JPEG acceptance, bundle export, lint failures (outbound `https://` link, bare domain, `--allow-links`, > 280 chars, exactly 280, double-weighted CJK, reply > 280, > 4 images, missing image, bad header, > 5 MiB, hashtag spam, missing `main_text`, invalid JSON, missing manifest, usage error), refusal to publish without `--confirm`, with failing lint, or without a token, the full mocked end-to-end publish (4 media uploads → main post → 1 reply media upload → chained reply with the exact `in_reply_to_tweet_id` → receipt verification), a reply failure after a live main post, and a main-only manifest.
- Example dry-run: `python3 scripts/x_drop.py examples/playbook01-drop.json --dry-run` exits `0`:

```
x-drop 1.0.0  manifest: examples/playbook01-drop.json

LINT
  [PASS] main_images.count      4 image(s) (max 4)
  [PASS] main_images.file       playbook01-cards/card_01_cover.png: PNG 1600x1050, 655013 bytes
  [PASS] main_images.file       playbook01-cards/card_02_problem.png: PNG 1600x1050, 148390 bytes
  [PASS] main_images.file       playbook01-cards/card_03_pipeline.png: PNG 1600x1050, 124253 bytes
  [PASS] main_images.file       playbook01-cards/card_04_autopilot.png: PNG 1600x1050, 103166 bytes
  [PASS] main_text.length       main_text is 265/280 X-weighted characters
  [PASS] main_text.links        no outbound links in main_text
  [PASS] main_text.hashtags     0 hashtag(s) in main_text (max 2)
  [PASS] reply_images.count     1 image(s) (max 4)
  [PASS] reply_images.file      playbook01-cards/card_05_install.png: PNG 1600x1050, 117012 bytes
  [PASS] reply_text.length      reply_text is 72/280 X-weighted characters

MAIN POST (native carousel, no outbound link)
  ------------------------------------------------------------
  | Your agent burns tokens on build logs, lockfiles and base64 blobs.
  | 
  | GBS Playbook 01: Token-Budget & Usage Autopilot. Gate shell output, web fetches and logs through token-gatekeeper before they hit context.
  | 
  | 599,226 -> 7,837 tokens (-98.7%).
  | 
  | MIT repo in the reply.
  ------------------------------------------------------------
  length: 265/280
  images: 4
    1. playbook01-cards/card_01_cover.png  [PNG 1600x1050, 639.7 KiB, sha256 df232baa596b]
    2. playbook01-cards/card_02_problem.png  [PNG 1600x1050, 144.9 KiB, sha256 4501a613792a]
    3. playbook01-cards/card_03_pipeline.png  [PNG 1600x1050, 121.3 KiB, sha256 38f398434648]
    4. playbook01-cards/card_04_autopilot.png  [PNG 1600x1050, 100.7 KiB, sha256 708185b8447a]

FIRST REPLY (link-in-reply, chained to the main post)
  ------------------------------------------------------------
  | MIT repo: https://github.com/BenFrohman/token-budget-autopilot
  | Gate it wraps: https://github.com/BenFrohman/token-gatekeeper
  ------------------------------------------------------------
  length: 72/280
  images: 1
    1. playbook01-cards/card_05_install.png  [PNG 1600x1050, 114.3 KiB, sha256 ca5cc9c56fff]

INTENT LINK (opens the X composer prefilled with main_text; attach images by hand)
  https://x.com/intent/post?text=Your%20agent%20burns%20tokens%20on%20build%20logs%2C%20lockfiles%20and%20base64%20blobs.%0A%0AGBS%20Playbook%2001%3A%20Token-Budget%20%26%20Usage%20Autopilot.%20Gate%20shell%20output%2C%20web%20fetches%20and%20logs%20through%20token-gatekeeper%20before%20they%20hit%20context.%0A%0A599%2C226%20-%3E%207%2C837%20tokens%20%28-98.7%25%29.%0A%0AMIT%20repo%20in%20the%20reply.

x-drop PASSED: 11/11 checks passed, 0 failed
```

- Link lint: adding the repo URL to the example's `main_text` fails with `[FAIL] main_text.links outbound link(s) in main_text: https://github.com/BenFrohman/token-budget-autopilot` and exits `1`.
- Bundle: `--bundle` writes `main_post.txt, main_01.png, main_02.png, main_03.png, main_04.png, first_reply.txt, reply_01.png, intent_url.txt, README.txt`.
- Cards: 5/5 cards at 1600x1050 in `cards/`.

## Visual playbook

| Card | File |
|---|---|
| Cover | [cards/card_01_cover.png](cards/card_01_cover.png) |
| 01 / Why link-in-reply wins | [cards/card_02_why.png](cards/card_02_why.png) |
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

## License

MIT © 2026 Benjamin Frohman. See [LICENSE](LICENSE).
