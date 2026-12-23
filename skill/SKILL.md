---
name: x-carousel-reply-chain-publisher
description: Prepare and publish propagation-first X drops — a native 4-card image carousel with a link-free main post, followed immediately by a self-reply carrying the install card and repo URL. Use whenever a launch, playbook, release, or announcement is going out on X with visual cards and a link. Never publishes without explicit human confirmation.
license: MIT
---

# X Carousel & Reply-Chain Publisher (GBS Playbook 04 // Sven)

## Core rule

The main post is pure native media: up to 4 image cards, no outbound link, no hashtag spam. The repo link and the install card (Card 5) go in the **immediate first self-reply**. Readers who click in still get the link with zero friction, while the main post stays eligible for full native feed distribution.

**Never publish without explicit human confirmation.** Dry-run and preview first; only a human saying "post it" authorises `--publish --confirm`.

## The drop manifest (`drop.json`)

```json
{
  "name": "GBS Playbook 01 - Token-Budget & Usage Autopilot",
  "main_text": "Link-free main post text, <= 280 X-weighted characters",
  "main_images": ["cards/card_01.png", "cards/card_02.png", "cards/card_03.png", "cards/card_04.png"],
  "reply_text": "MIT repo: https://github.com/<owner>/<repo>",
  "reply_images": ["cards/card_05.png"]
}
```

Image paths are relative to the manifest file.

## Procedure

1. **Gather the assets.** Collect the 5 cards (4 for the carousel, Card 5 the install/quickstart card for the reply) and the repo URL.
2. **Write `drop.json`.** Put the hook and the proof in `main_text`; point readers to the reply ("MIT repo in the reply."). Put the repo URL in `reply_text`.
3. **Dry-run.**
   ```bash
   python3 scripts/x_drop.py drop.json --dry-run
   ```
   The CLI checks the schema, the 280-character limit (X-weighted: URLs count 23, most non-Latin characters count 2), outbound links and hashtag spam in `main_text`, image existence, PNG/JPEG headers, dimensions, the 5 MiB per-image limit, and at most 4 images per post. It prints the lint table, a full preview of both posts, and a URL-encoded `https://x.com/intent/post?text=...` fallback link. Exit `0` = pass, `1` = failure.
4. **On failure, fix the manifest.** Move any link from `main_text` to `reply_text`, shorten text over 280, cut hashtags to 2 or fewer, replace missing or oversized images. Re-run until it passes. Use `--allow-links` only if the human explicitly wants a link in the main post.
5. **Show the human the preview.** Present the main post text, cards 1–4, the reply text, Card 5, and the intent link. Ask for confirmation.
6. **Publish, only after explicit confirmation.** Pick one:
   - **Manual (default when no API token is available):**
     ```bash
     python3 scripts/x_drop.py drop.json --bundle x-drop-bundle
     ```
     Hands the human `main_post.txt`, `main_01..04` images, `first_reply.txt`, `reply_01` image, and `intent_url.txt` to post themselves.
   - **API (requires `X_OAUTH2_ACCESS_TOKEN` with `tweet.write`, `tweet.read`, `users.read`, `media.write` scopes):**
     ```bash
     python3 scripts/x_drop.py drop.json --publish --confirm
     ```
     Uploads the 4 main images to `/2/media/upload`, posts the main carousel, uploads the reply image, posts the reply with `reply.in_reply_to_tweet_id` set to the main post id, and writes `drop-receipt.json` with both post URLs. Without `--confirm` it refuses and exits `1`.
7. **Verify.** Open both URLs from the receipt: the main post shows 4 cards and no link; the first reply is directly under it with Card 5 and the repo link. If the main post went live but the reply failed, the receipt says so; post the reply by hand right away.

## Phone approval queue (optional)

To let the human approve posts from their phone instead of confirming in chat, stage drops in a queue folder and run the local approval queue:

```bash
python3 scripts/x_queue.py --queue my-queue --add drop.json
python3 scripts/x_queue.py --demo --queue my-queue     # demo: simulated X, no token, cannot reach api.x.com
python3 scripts/x_queue.py --queue my-queue            # live: token only from X_OAUTH2_ACCESS_TOKEN on the server
```

- Each ready post pops up on the open page as a bottom sheet with full text, images and first reply. Only the human's tap on **Approve & post** publishes. Never approve, retry or script taps on the human's behalf.
- An optional `ready_at` time in the manifest makes the pop-up appear then; it only prompts, never posts.
- The queue is local to the computer running it and does not write to X's Drafts folder.
- If the sheet says "Check X before retrying", the outcome is unknown. Tell the human to check their X profile; do not retry or repost.
- If the main post is live but the reply failed, the human can tap **Retry first reply only**, or post the reply by hand.
- Keep the default `127.0.0.1` bind unless the human asks for phone access over their network; any other bind needs `X_QUEUE_PASSCODE`, and plain HTTP on a shared network is not private. Never expose it publicly.
- Use `--demo` for any test or demonstration.

## Install as a Grok Bot skill

```bash
mkdir -p .grok/skills/x-carousel-reply-chain-publisher
cp skill/SKILL.md .grok/skills/x-carousel-reply-chain-publisher/SKILL.md
cp scripts/x_drop.py .grok/skills/x-carousel-reply-chain-publisher/x_drop.py   # optional: carry the CLI with the skill
```

## Limits

- The "link-in-reply gets more reach" rule is a widely reported ranking heuristic, not a published guarantee; the tool enforces the format, it does not measure reach.
- The character count approximates X's weighted length; unusual emoji sequences can differ by a few characters.
- The intent link prefills text only; images must be attached by hand.
- The token is read only from the `X_OAUTH2_ACCESS_TOKEN` environment variable and is never printed or written to the receipt.
