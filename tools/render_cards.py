#!/usr/bin/env python3
"""Render the 5-card GBS Playbook 04 visual deck (1600x1050 PNG) with headless Chrome.

Usage: python3 tools/render_cards.py
Reads live data (the example drop manifest, its dry-run output, and the unit-test
count) so the cards show executed values rather than hand-typed ones.
"""
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CARDS = os.path.join(KIT, "cards")
PORTRAIT = os.path.join(KIT, "cards", "assets", "sven_avatar.png")
CHROME = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
W, H = 1600, 1050
REPO = "https://github.com/BenFrohman/x-carousel-publisher"

F = "/usr/share/fonts/truetype/sand-box/google"
FONTS = f"""
@font-face {{ font-family:'Space Grotesk'; src:url('file://{F}/Space Grotesk/SpaceGrotesk-VariableFont_wght.ttf'); font-weight:300 700; }}
@font-face {{ font-family:'Inter'; src:url('file://{F}/Inter/Inter-VariableFont_opsz,wght.ttf'); font-weight:100 900; }}
@font-face {{ font-family:'JetBrains Mono'; src:url('file://{F}/JetBrains Mono/JetBrainsMono-VariableFont_wght.ttf'); font-weight:100 800; }}
"""

CSS = FONTS + """
* { box-sizing:border-box; margin:0; padding:0; }
html,body { width:1600px; height:1050px; overflow:hidden; background:#08090B; }
body { color:#F4F6F8; font-family:'Inter',sans-serif; position:relative;
  background:
    radial-gradient(1200px 700px at 85% 10%, rgba(16,185,129,0.09), transparent 60%),
    linear-gradient(#08090B,#08090B); }
.frame { position:absolute; inset:28px; border:1px solid #1E232B; pointer-events:none; }
.frame:after { content:''; position:absolute; left:-1px; top:-1px; width:64px; height:64px; border-left:2px solid #34D399; border-top:2px solid #34D399; }
.frame:before { content:''; position:absolute; right:-1px; bottom:-1px; width:64px; height:64px; border-right:2px solid #34D399; border-bottom:2px solid #34D399; }
.top { position:absolute; left:88px; right:88px; top:64px; display:flex; justify-content:space-between; align-items:center;
  font-family:'JetBrains Mono',monospace; font-size:20px; letter-spacing:3px; color:#A6B0BD; }
.top .brand { color:#F4F6F8; font-weight:600; }
.rule { position:absolute; left:88px; right:88px; height:1px; background:#1E232B; }
.rule[style='top:112px'] { background:linear-gradient(to right, #10B981 0, #10B981 120px, #1E232B 120px); }
.em { color:#34D399; }
.foot { position:absolute; left:88px; right:88px; bottom:56px; display:flex; justify-content:space-between;
  font-family:'JetBrains Mono',monospace; font-size:18px; letter-spacing:2.5px; color:#A6B0BD; }
.wrap { position:absolute; left:88px; right:88px; top:150px; }
.kicker { font-family:'JetBrains Mono',monospace; font-size:22px; letter-spacing:4px; color:#A6B0BD; }
.kicker b { color:#F4F6F8; font-weight:600; }
h2.head { font-family:'Space Grotesk',sans-serif; font-weight:700; font-size:60px; letter-spacing:-1.5px; margin-top:14px; line-height:1.05; }
.mono { font-family:'JetBrains Mono',monospace; }
.box { border:1px solid #1E232B; background:#0B0D10; padding:28px 30px; }
.lbl { font-family:'JetBrains Mono',monospace; font-size:17px; letter-spacing:3px; color:#A6B0BD; margin-bottom:16px; }
pre { font-family:'JetBrains Mono',monospace; font-size:19px; line-height:1.55; color:#F4F6F8; white-space:pre; }
.p { color:#A6B0BD; }
"""


def e(s):
    return html.escape(str(s))


def page(body, extra_css=""):
    return f"<!doctype html><html><head><meta charset='utf-8'><style>{CSS}{extra_css}</style></head><body><div class='frame'></div>{body}</body></html>"


def header(right):
    return f"<div class='top'><span class='brand'>GBS <span class='em'>//</span> SVEN</span><span>{e(right)}</span></div><div class='rule' style='top:112px'></div>"


def footer(left, right):
    return f"<div class='rule' style='bottom:104px'></div><div class='foot'><span>{e(left)}</span><span>{e(right)}</span></div>"


def shot(name, doc, tmp):
    src = os.path.join(tmp, name + ".html")
    with open(src, "w", encoding="utf-8") as f:
        f.write(doc)
    out = os.path.join(CARDS, name + ".png")
    subprocess.run([CHROME, "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
                    "--force-device-scale-factor=1", f"--window-size={W},{H}",
                    "--virtual-time-budget=3000", f"--screenshot={out}", "file://" + src],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return out


def run(args):
    return subprocess.run([sys.executable] + args, cwd=KIT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


# ------------------------------------------------------------------ live data
def live():
    d = {}
    mp = os.path.join(KIT, "examples", "playbook01-drop.json")
    d["manifest"] = json.load(open(mp, encoding="utf-8"))
    p = run(["scripts/x_drop.py", "examples/playbook01-drop.json", "--dry-run", "--json"])
    d["dry_ok"] = p.returncode == 0
    d["dry"] = json.loads(p.stdout)["validation"]
    t = run(["-m", "unittest", "discover", "-s", "tests", "-v"])
    m = re.search(r"Ran (\d+) tests", t.stderr)
    d["tests"] = int(m.group(1)) if m else "?"
    d["tests_ok"] = t.returncode == 0 and "\nOK" in t.stderr
    checks = d["dry"]["checks"]
    d["passed"] = sum(1 for c in checks if c["ok"])
    d["total"] = len(checks)
    return d


def blended_portrait(tmp):
    from PIL import Image
    im = Image.open(PORTRAIT).convert("RGB")
    bg = (8, 9, 11)
    px = im.load()
    w, h = im.size
    for y in range(h):
        for x in range(w):
            r, g, b = px[x, y]
            lum = max(r, g, b)
            if lum < 22:
                t = lum / 22.0
                px[x, y] = tuple(round(bg[i] * (1 - t) + (r, g, b)[i] * t) for i in range(3))
    out = os.path.join(tmp, "sven.png")
    im.save(out)
    return out


# ------------------------------------------------------------------ cards
def card_cover(d, tmp):
    portrait = blended_portrait(tmp)
    css = """
    .pic { position:absolute; right:28px; top:113px; width:820px; height:832px; overflow:hidden; }
    .pic img { position:absolute; right:-10px; top:-40px; width:900px; height:900px;
      -webkit-mask-image: linear-gradient(to right, transparent 0%, #000 30%, #000 100%), linear-gradient(to bottom, #000 82%, transparent 100%);
      -webkit-mask-composite: source-in; }
    .copy { position:absolute; left:88px; top:196px; width:800px; z-index:2; }
    .tag { display:inline-block; border:1px solid #10B981; padding:10px 18px; font-family:'JetBrains Mono',monospace; font-size:20px; letter-spacing:4px; color:#F4F6F8; }
    h1.cover { font-family:'Space Grotesk',sans-serif; font-weight:700; font-size:112px; line-height:0.96; letter-spacing:-3px; margin-top:44px; }
    h1.cover span { display:block; color:#A6B0BD; }
    .sub { margin-top:40px; font-size:32px; line-height:1.38; color:#F4F6F8; width:660px; font-weight:400; }
    .meta { margin-top:50px; display:flex; gap:14px; }
    .chip { font-family:'JetBrains Mono',monospace; font-size:18px; letter-spacing:2px; color:#A6B0BD; border:1px solid #1E232B; padding:9px 14px; background:#0C0E12; }
    .name { position:absolute; right:88px; bottom:128px; text-align:right; font-family:'JetBrains Mono',monospace; letter-spacing:4px; font-size:20px; color:#A6B0BD; z-index:3;}
    .name b { display:block; font-family:'Space Grotesk'; font-size:40px; letter-spacing:6px; color:#F4F6F8; }
    """
    body = f"""
    <div class='pic'><img src='file://{portrait}'></div>
    {header("DISTRIBUTION SERIES")}
    <div class='copy'>
      <div class='tag'>GBS PLAYBOOK 04 // SVEN</div>
      <h1 class='cover'>X CAROUSEL<span>PUBLISHER</span></h1>
      <div class='sub'>One-command 4-card native carousel + instant link-in-reply drops built for maximum X reach</div>
      <div class='meta'><div class='chip'>SKILL.md</div><div class='chip'>x_drop.py</div><div class='chip'>DROP RECEIPT</div><div class='chip'>MIT</div></div>
    </div>
    <div class='name'><b>SVEN</b>GBS MASCOT</div>
    {footer("X CAROUSEL & REPLY-CHAIN PUBLISHER", "PLAYBOOK 04 / 04")}
    """
    return page(body, css)


def thumb(path, label, cls=""):
    return f"<div class='th {cls}'><img src='file://{path}'><div class='tl'>{e(label)}</div></div>"


def card_why(d):
    ex = os.path.join(KIT, "examples", "playbook01-cards")
    css = """
    .cols { display:grid; grid-template-columns: 1fr 1.55fr; gap:28px; margin-top:40px; }
    .col { border:1px solid #1E232B; background:#0B0D10; padding:28px 30px; height:600px; position:relative; }
    .col.good { border-color:#A6B0BD; }
    .ct { display:flex; justify-content:space-between; align-items:center; }
    .ct h3 { font-family:'Space Grotesk',sans-serif; font-size:32px; font-weight:700; }
    .badge { font-family:'JetBrains Mono',monospace; font-size:16px; letter-spacing:2px; padding:7px 12px; border:1px solid #A6B0BD; color:#F4F6F8; }
    .badge.dim { border-color:#1E232B; color:#A6B0BD; }
    .post { margin-top:22px; border:1px solid #1E232B; background:#08090B; padding:20px 22px; }
    .ph { font-family:'JetBrains Mono',monospace; font-size:15px; letter-spacing:2px; color:#A6B0BD; margin-bottom:10px; }
    .pt { font-size:22px; line-height:1.35; }
    .link { font-family:'JetBrains Mono',monospace; color:#A6B0BD; text-decoration:underline; }
    .verdict { position:absolute; left:30px; right:30px; bottom:26px; }
    .verdict .v { font-family:'Space Grotesk',sans-serif; font-size:28px; font-weight:600; margin-top:6px; }
    .verdict .d { font-size:20px; color:#A6B0BD; margin-top:8px; line-height:1.35; }
    .ths { display:grid; grid-template-columns:repeat(4,1fr); gap:12px; margin-top:14px; }
    .th { position:relative; border:1px solid #1E232B; }
    .th img { display:block; width:100%; }
    .tl { position:absolute; left:6px; bottom:6px; font-family:'JetBrains Mono',monospace; font-size:12px; letter-spacing:1px; background:rgba(8,9,11,0.85); padding:2px 6px; color:#F4F6F8; }
    .chain { display:grid; grid-template-columns: 150px 1fr; gap:18px; align-items:center; }
    .chain .th { width:150px; }
    .arrow { font-family:'JetBrains Mono',monospace; font-size:16px; letter-spacing:2px; color:#A6B0BD; margin:12px 0 10px 0; }
    """
    t = [os.path.join(ex, f) for f in sorted(os.listdir(ex))]
    body = f"""
    {header("WHY")}
    <div class='wrap'>
      <div class='kicker'><b>01</b> / WHY LINK-IN-REPLY WINS</div>
      <h2 class='head'>Keep the link out of the main post.</h2>
      <div class='cols'>
        <div class='col'>
          <div class='ct'><h3>Link in main post</h3><span class='badge dim'>OUTBOUND URL</span></div>
          <div class='post'>
            <div class='ph'>MAIN POST</div>
            <div class='pt'>New playbook is live. Grab it here:<br><span class='link'>github.com/owner/repo</span></div>
          </div>
          <div class='verdict'>
            <div class='lbl'>FEED DISTRIBUTION</div>
            <div class='v'>Throttled</div>
            <div class='d'>An outbound URL sends readers off X, and link posts are widely reported to get less feed distribution.</div>
          </div>
        </div>
        <div class='col good'>
          <div class='ct'><h3>Native carousel + link-in-reply</h3><span class='badge'>PROPAGATION-FIRST</span></div>
          <div class='post'>
            <div class='ph'>MAIN POST &middot; 4 NATIVE IMAGES &middot; NO LINK</div>
            <div class='ths'>{thumb(t[0],'01')}{thumb(t[1],'02')}{thumb(t[2],'03')}{thumb(t[3],'04')}</div>
            <div class='arrow'>&#8627; IMMEDIATE SELF-REPLY &middot; reply.in_reply_to_tweet_id</div>
            <div class='chain'>{thumb(t[4],'05')}
              <div><div class='ph'>FIRST REPLY &middot; CARD 5 + REPO LINK</div>
              <div class='pt mono' style='font-size:18px'>MIT repo:<br><span class='link'>github.com/BenFrohman/token-budget-autopilot</span></div></div>
            </div>
          </div>
          <div class='verdict'>
            <div class='v'>Full native reach + zero friction for readers who click in</div>
          </div>
        </div>
      </div>
    </div>
    {footer("GBS PLAYBOOK 04 // SVEN", "LINK-IN-REPLY")}
    """
    return page(body, css)


def card_manifest(d):
    m = d["manifest"]
    v = d["dry"]
    css = """
    .cols { display:grid; grid-template-columns: 760px 1fr; gap:32px; margin-top:38px; }
    .code { border:1px solid #1E232B; background:#0B0D10; padding:26px 28px; height:620px; }
    .code pre { font-size:18px; line-height:1.62; }
    .k { color:#A6B0BD; }
    .s { color:#F4F6F8; }
    .c { color:#6F7884; }
    .rows { display:flex; flex-direction:column; gap:12px; height:620px; }
    .row { border:1px solid #1E232B; background:#0B0D10; padding:14px 24px; flex:1; }
    .row .h { display:flex; justify-content:space-between; align-items:baseline; }
    .row .f { font-family:'JetBrains Mono',monospace; font-size:22px; color:#F4F6F8; font-weight:600; }
    .row .st { font-family:'JetBrains Mono',monospace; font-size:16px; letter-spacing:2px; color:#A6B0BD; }
    .row .d { font-size:20px; line-height:1.38; color:#A6B0BD; margin-top:8px; }
    .row .d b { color:#F4F6F8; font-weight:600; }
    """
    main_len = v["main"]["length"]
    reply_len = v["reply"]["length"]
    imgs = v["main"]["images"]
    rimg = v["reply"]["images"][0]
    j = lambda s: e(json.dumps(s, ensure_ascii=False))
    lines = ['{',
             f'  <span class="k">"name"</span>: <span class="s">{j(m["name"])}</span>,',
             f'  <span class="k">"main_text"</span>: <span class="s">{j(m["main_text"].splitlines()[0] + " ...")}</span>,']
    lines.append('  <span class="k">"main_images"</span>: [')
    for i, p in enumerate(m["main_images"]):
        lines.append(f'    <span class="s">{j(p)}</span>' + ("," if i < 3 else ""))
    lines.append('  ],')
    lines.append(f'  <span class="k">"reply_text"</span>: <span class="s">"MIT repo: https://github.com/</span>')
    lines.append(f'    <span class="s">BenFrohman/token-budget-autopilot\\n..."</span>,')
    lines.append(f'  <span class="k">"reply_images"</span>: [<span class="s">{j(m["reply_images"][0])}</span>]')
    lines.append('}')
    code = "\n".join(lines)
    body = f"""
    {header("MANIFEST")}
    <div class='wrap'>
      <div class='kicker'><b>02</b> / ONE JSON DROP MANIFEST</div>
      <h2 class='head'>Describe the drop once. Lint it every time.</h2>
      <div class='cols'>
        <div class='code'><div class='lbl'>EXAMPLES/PLAYBOOK01-DROP.JSON</div><pre>{code}</pre></div>
        <div class='rows'>
          <div class='row'><div class='h'><span class='f'>main_text</span><span class='st'>AUTO-LINTED</span></div>
            <div class='d'>&le; 280 X-weighted chars &middot; zero outbound links &middot; zero hashtag spam<br>Live example: <b>{main_len}/280 chars, {len(v['main']['links'])} links, {len(v['main']['hashtags'])} hashtags</b></div></div>
          <div class='row'><div class='h'><span class='f'>main_images</span><span class='st'>1&ndash;4 CARDS</span></div>
            <div class='d'>PNG/JPG checked by header &middot; dimensions read &middot; &le; 5 MiB each<br>Live example: <b>{len(imgs)} &times; {imgs[0]['format']} {imgs[0]['width']}&times;{imgs[0]['height']}</b></div></div>
          <div class='row'><div class='h'><span class='f'>reply_text</span><span class='st'>LINK LIVES HERE</span></div>
            <div class='d'>Repo URL for the immediate first reply &middot; URLs count as 23<br>Live example: <b>{reply_len}/280 chars, {len(v['reply']['links'])} links</b></div></div>
          <div class='row'><div class='h'><span class='f'>reply_images</span><span class='st'>CARD 5</span></div>
            <div class='d'>Install / quickstart card attached to the reply<br>Live example: <b>{rimg['format']} {rimg['width']}&times;{rimg['height']}</b></div></div>
          <div class='row'><div class='h'><span class='f'>dry-run verdict</span><span class='st'>EXIT {"0" if d["dry_ok"] else "1"}</span></div>
            <div class='d'>Live example: <b>{d['passed']}/{d['total']} checks passed</b></div></div>
        </div>
      </div>
    </div>
    {footer("GBS PLAYBOOK 04 // SVEN", "drop.json")}
    """
    return page(body, css)


def card_flow(d):
    css = """
    .cols { display:grid; grid-template-columns: repeat(3,1fr); gap:26px; margin-top:40px; }
    .mode { border:1px solid #1E232B; background:#0B0D10; padding:28px 28px; height:620px; position:relative; }
    .mode.hot { border-color:#A6B0BD; }
    .num { font-family:'JetBrains Mono',monospace; font-size:18px; letter-spacing:3px; color:#A6B0BD; }
    .mode h3 { font-family:'Space Grotesk',sans-serif; font-size:36px; font-weight:700; margin-top:8px; }
    .mode pre { margin-top:20px; font-size:17px; line-height:1.6; background:#08090B; border:1px solid #1E232B; padding:14px 16px; }
    .steps { list-style:none; margin-top:22px; }
    .steps li { font-size:20px; line-height:1.35; padding:10px 0 10px 34px; position:relative; border-top:1px solid #1E232B; color:#F4F6F8; }
    .steps li:before { content:attr(data-n); position:absolute; left:0; top:12px; font-family:'JetBrains Mono',monospace; font-size:17px; color:#A6B0BD; }
    .steps li span { color:#A6B0BD; }
    """
    body = f"""
    {header("WORKFLOW")}
    <div class='wrap'>
      <div class='kicker'><b>03</b> / DRY-RUN, INTENT LINK, OR ONE-SHOT PUBLISH</div>
      <h2 class='head'>Three modes. One command each.</h2>
      <div class='cols'>
        <div class='mode'>
          <div class='num'>MODE A &middot; DEFAULT</div><h3>--dry-run</h3>
          <pre><span class='p'>$</span> python3 scripts/x_drop.py \\
    drop.json --dry-run</pre>
          <ul class='steps'>
            <li data-n='01'>Lint text, links, hashtags and images</li>
            <li data-n='02'>Print a full preview of main post + first reply</li>
            <li data-n='03'>Emit a URL-encoded <span>x.com/intent/post</span> link</li>
            <li data-n='04'>Exit 0 on pass, 1 on any failure</li>
          </ul>
        </div>
        <div class='mode'>
          <div class='num'>MODE B &middot; MANUAL POSTING</div><h3>--bundle</h3>
          <pre><span class='p'>$</span> python3 scripts/x_drop.py \\
    drop.json --bundle</pre>
          <ul class='steps'>
            <li data-n='01'>Re-runs the full lint first</li>
            <li data-n='02'>Exports main_post.txt + main_01&ndash;04 images</li>
            <li data-n='03'>Exports first_reply.txt + reply_01 (Card 5)</li>
            <li data-n='04'>Adds intent_url.txt and a README of steps</li>
          </ul>
        </div>
        <div class='mode hot'>
          <div class='num'>MODE C &middot; AFTER HUMAN CONFIRMATION</div><h3>--publish --confirm</h3>
          <pre><span class='p'>$</span> python3 scripts/x_drop.py \\
    drop.json --publish --confirm</pre>
          <ul class='steps'>
            <li data-n='01'>Refuses to publish without <span>--confirm</span></li>
            <li data-n='02'>Uploads images via <span>POST /2/media/upload</span></li>
            <li data-n='03'>Posts the main carousel with <span>media.media_ids</span></li>
            <li data-n='04'>Chains the reply with <span>reply.in_reply_to_tweet_id</span></li>
            <li data-n='05'>Writes <span>drop-receipt.json</span> with both post URLs</li>
          </ul>
        </div>
      </div>
    </div>
    {footer("GBS PLAYBOOK 04 // SVEN", "scripts/x_drop.py")}
    """
    return page(body, css)


def card_quickstart(d):
    css = """
    .cols { display:grid; grid-template-columns: 1.25fr 1fr; gap:28px; margin-top:40px; }
    .box { height:440px; }
    pre { font-size:19px; line-height:1.7; }
    .res { margin-top:28px; border:1px solid #A6B0BD; display:grid; grid-template-columns:repeat(4,1fr); padding:24px 30px; }
    .res .k { font-family:'JetBrains Mono',monospace; font-size:16px; letter-spacing:3px; color:#A6B0BD; }
    .res .v { font-family:'Space Grotesk',sans-serif; font-size:30px; font-weight:600; margin-top:8px; }
    """
    t = d["tests"]
    verdict = "passed" if d["tests_ok"] else "FAILED"
    body = f"""
    {header("QUICKSTART")}
    <div class='wrap'>
      <div class='kicker'><b>04</b> / RUN IT IN 30 SECONDS</div>
      <h2 class='head'>Clone it. Lint it. Drop it.</h2>
      <div class='cols'>
        <div class='box'><div class='lbl'>CLI</div><pre><span class='p'>$</span> git clone {e(REPO)}
<span class='p'>$</span> cd x-carousel-publisher
<span class='p'>$</span> python3 -m unittest discover -s tests -v
<span class='p'>$</span> python3 scripts/x_drop.py \\
    examples/playbook01-drop.json --dry-run
<span class='p'>$</span> python3 scripts/x_drop.py \\
    examples/playbook01-drop.json --bundle</pre></div>
        <div class='box'><div class='lbl'>GROK BOT SKILL INSTALL</div><pre><span class='p'>$</span> mkdir -p .grok/skills/\\
    x-carousel-reply-chain-publisher
<span class='p'>$</span> cp skill/SKILL.md .grok/skills/\\
    x-carousel-reply-chain-publisher/</pre>
          <div class='lbl' style='margin-top:30px'>PUBLISH (HUMAN CONFIRMS FIRST)</div><pre><span class='p'>$</span> python3 scripts/x_drop.py drop.json \\
    --publish --confirm</pre></div>
      </div>
      <div class='res'><div><div class='k'>UNIT TESTS</div><div class='v'>{t} tests {verdict}</div></div><div><div class='k'>EXAMPLE DRY-RUN</div><div class='v'>{d['passed']}/{d['total']} checks passed</div></div><div><div class='k'>DEPENDENCIES</div><div class='v'>Python 3 stdlib only</div></div><div><div class='k'>LICENSE</div><div class='v'>MIT</div></div></div>
    </div>
    {footer("GBS // SVEN", "MIT © 2026 BENJAMIN FROHMAN")}
    """
    return page(body, css)


def main():
    if not CHROME:
        sys.exit("headless Chrome not found")
    os.makedirs(CARDS, exist_ok=True)
    d = live()
    with tempfile.TemporaryDirectory() as tmp:
        shot("card_01_cover", card_cover(d, tmp), tmp)
        shot("card_02_why", card_why(d), tmp)
        shot("card_03_manifest", card_manifest(d), tmp)
        shot("card_04_flow", card_flow(d), tmp)
        shot("card_05_quickstart", card_quickstart(d), tmp)
    from PIL import Image
    for n in sorted(os.listdir(CARDS)):
        if n.endswith(".png"):
            print(n, Image.open(os.path.join(CARDS, n)).size)


if __name__ == "__main__":
    main()
