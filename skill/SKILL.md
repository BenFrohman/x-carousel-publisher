---
name: x-carousel-reply-chain-publisher
description: Prepare and publish X drops — a native 4-card image carousel with no outbound link, ending in the plain repo name. A self-reply is optional and off by default. Use whenever a launch, playbook, release, or announcement is going out on X with visual cards. Never publishes without explicit human confirmation.
license: MIT
---

# X Carousel Publisher (GBS Playbook 04 // Sven)

## Core rule

The drop is one post: up to 4 image cards, no outbound link, no hashtag spam, and no self-reply. End the post with the repo name as plain text (`On GitHub: BenFrohman/x-carousel-publisher`). Give the link only to people who ask for it in their replies. Space posts out rather than publishing them back to back. This is Benjamin's posting strategy, not a proven fact about X's ranking.

**Never publish without explicit human confirmation.** Dry-run and preview first; only a human saying "post it" authorises `--publish --confirm`.

## The drop manifest (`drop.json`)

```json
{
  "name": "GBS Playbook 01 - Token-Budget & Usage Autopilot",
  "main_text": "Hook and proof.\n\nOn GitHub: <owner>/<repo>",
  "main_images": ["cards/card_01.png", "cards/card_02.png", "cards/card_03.png", "cards/card_04.png"]
}
```

Image paths are relative to the manifest file.

## Procedure

1. **Gather the assets.** Collect up to 4 cards and write down the repo as `<owner>/<repo>`.
2. **Write `drop.json`.** Put the hook and the proof in `main_text`, and end with `On GitHub: <owner>/<repo>`.
3. **Dry-run.**
   ```bash
   python3 scripts/x_drop.py drop.json --dry-run
   ```
   The CLI checks the schema, the 280-character limit (X-weighted: URLs count 23, most non-Latin characters count 2), outbound links and hashtag spam in `main_text`, image existence, PNG/JPEG headers, dimensions, the 5 MiB per-image limit, and at most 4 images per post. It prints the lint table, a full preview of the post (and the self-reply only if enabled), and a URL-encoded `https://x.com/intent/post?text=...` fallback link. Exit `0` = pass, `1` = failure.
4. **On failure, fix the manifest.** Replace any link in `main_text` with the plain repo name, shorten text over 280, cut hashtags to 2 or fewer, replace missing or oversized images. Re-run until it passes. Use `--allow-links` only if the human explicitly wants a link in the main post.
5. **Show the human the preview.** Present the main post text, its cards, and the intent link. If a self-reply is enabled, show that too. Ask for confirmation.
6. **Publish, only after explicit confirmation.** Pick one:
   - **Manual (default when no API token is available):**
     ```bash
     python3 scripts/x_drop.py drop.json --bundle x-drop-bundle
     ```
     Hands the human `main_post.txt`, `main_01..04` images, and `intent_url.txt` to post themselves. An enabled reply also produces `first_reply.txt` and any reply images.
   - **API (requires `X_OAUTH2_ACCESS_TOKEN` with `tweet.write`, `tweet.read`, `users.read`, `media.write` scopes):**
     ```bash
     python3 scripts/x_drop.py drop.json --publish --confirm
     ```
     Uploads the main images to `/2/media/upload`, posts the main carousel, and writes `drop-receipt.json`. Only if a self-reply is enabled does it then post that reply with `reply.in_reply_to_tweet_id` set to the main post id. Without `--confirm` it refuses and exits `1`.
7. **Verify.** Open the main post URL from the receipt: check the text and cards, and that there is no link. If you enabled a reply, check it is directly under the post. If the main post went live but that reply failed, read the receipt before posting anything else.

## Optional self-reply

Only add a self-reply when the human asks for one. Add `"reply": {"enabled": true, "text": "...", "images": [...]}` to the manifest, or pass `--with-reply` to enable a `reply` block already stored there. `--no-reply` disables it. Older manifests with top-level `reply_text` or `reply_images` still post their reply unless you pass `--no-reply`; show the human the full preview before publishing one of those.

## Phone approval queue (optional)

To let the human approve posts from their phone instead of confirming in chat, stage drops in a queue folder and run the local approval queue:

```bash
python3 scripts/x_queue.py --queue my-queue --add drop.json
python3 scripts/x_queue.py --demo --queue my-queue     # demo: simulated X, no token, cannot reach api.x.com
python3 scripts/x_queue.py --queue my-queue            # live: token only from X_OAUTH2_ACCESS_TOKEN on the server
```

- Each ready post pops up on the open page as a bottom sheet with full text, images and any enabled self-reply. Only the human's tap on **Approve & post** publishes. Never approve, retry or script taps on the human's behalf.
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

- The no-link format is Benjamin's own strategy; the tool enforces the format and does not measure reach.
- The character count approximates X's weighted length; unusual emoji sequences can differ by a few characters.
- The intent link prefills text only; images must be attached by hand.
- The token is read only from the `X_OAUTH2_ACCESS_TOKEN` environment variable and is never printed or written to the receipt.
