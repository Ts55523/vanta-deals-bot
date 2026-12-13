"""
Vanta Locks deal bot
Watches @DealsFinderUK on X, swaps Amazon links to your affiliate tag,
and posts each new deal into a Discord channel via webhook.
"""
import os, re, json, time, html, logging
import requests
import hukd

X_BEARER_TOKEN      = os.environ["X_BEARER_TOKEN"]
DISCORD_WEBHOOK_URL = os.environ["DISCORD_WEBHOOK_URL"]
AMAZON_TAG          = os.environ.get("AMAZON_TAG", "tovvy4k-21")
X_USER_ID           = os.environ.get("X_USER_ID", "1373333593125191682")  # @DealsFinderUK
POLL_SECONDS        = int(os.environ.get("POLL_SECONDS", "60"))
STATE_FILE          = os.environ.get("STATE_FILE", "state.json")
BOT_NAME            = os.environ.get("BOT_NAME", "Vanta Locks")
BOT_AVATAR_URL      = os.environ.get("BOT_AVATAR_URL", "")   # optional logo URL
EMBED_COLOUR        = 0x7CFFE4  # Vanta mint

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
log = logging.getLogger("vanta")

ASIN_RE = re.compile(r"/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})")


def load_state():
    try:
        with open(STATE_FILE) as f:
            return json.load(f)
    except FileNotFoundError:
        return {}


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)


def fetch_new_posts(since_id=None):
    params = {
        "max_results": 5 if since_id is None else 20,
        "exclude": "replies,retweets",
        "tweet.fields": "created_at,entities,referenced_tweets",
        "expansions": "attachments.media_keys",
        "media.fields": "url,preview_image_url,type",
    }
    if since_id:
        params["since_id"] = since_id
    r = requests.get(
        f"https://api.x.com/2/users/{X_USER_ID}/tweets",
        headers={"Authorization": f"Bearer {X_BEARER_TOKEN}"},
        params=params, timeout=20,
    )
    if r.status_code == 429:
        log.warning("Rate limited by X, backing off 5 min")
        time.sleep(300)
        return [], {}
    r.raise_for_status()
    body = r.json()
    media = {m["media_key"]: m for m in body.get("includes", {}).get("media", [])}
    posts = sorted(body.get("data", []), key=lambda t: int(t["id"]))  # oldest first
    return posts, media


def resolve_amazon(u):
    """Return the real amazon.co.uk URL for a link, following redirects if needed."""
    target = u.get("unwound_url") or u.get("expanded_url") or ""
    if "amazon." in target and ASIN_RE.search(target):
        return target
    if "link.amazon" in target or "amzn." in target:
        try:
            r = requests.get(target, allow_redirects=True, timeout=15,
                             headers={"User-Agent": "Mozilla/5.0"})
            return r.url
        except requests.RequestException:
            return None
    return None


def my_link(amazon_url):
    m = ASIN_RE.search(amazon_url or "")
    if not m:
        return None
    return f"https://www.amazon.co.uk/dp/{m.group(1)}?tag={AMAZON_TAG}"


def build_message(post, media):
    text = html.unescape(post["text"])
    title, image, link = None, None, None

    for u in post.get("entities", {}).get("urls", []):
        amazon = resolve_amazon(u)
        if amazon:
            link = my_link(amazon)
            title = u.get("title")
            imgs = u.get("images") or []
            if imgs:
                image = imgs[0]["url"]
        # strip t.co links from the text, we add our own link
        text = text.replace(u["url"], "").strip()

    for key in post.get("attachments", {}).get("media_keys", []):
        m = media.get(key, {})
        image = image or m.get("url") or m.get("preview_image_url")

    if not link:
        # No Amazon link (e.g. "Code is working" quote posts) - post text + source
        return {"content": f"{text}\nhttps://x.com/DealsFinderUK/status/{post['id']}"}

    embed = {
        "title": (text.splitlines()[0] if text else title or "New deal")[:256],
        "description": text[:4000],
        "url": link,
        "color": EMBED_COLOUR,
        "fields": [{"name": "Buy", "value": f"[Open on Amazon]({link})"}],
        "footer": {"text": BOT_NAME},
        "timestamp": post.get("created_at"),
    }
    if title:
        embed["fields"].insert(0, {"name": "Product", "value": title[:1024]})
    if image:
        embed["image"] = {"url": image}
    return {"embeds": [embed]}


def send_to_discord(payload):
    payload["username"] = BOT_NAME
    if BOT_AVATAR_URL:
        payload["avatar_url"] = BOT_AVATAR_URL
    for _ in range(3):
        r = requests.post(DISCORD_WEBHOOK_URL, json=payload, timeout=15)
        if r.status_code == 429:
            time.sleep(float(r.json().get("retry_after", 2)))
            continue
        r.raise_for_status()
        return


def check_x(state):
    since_id = state.get("since_id")
    if since_id is None:
        # First run: don't flood the channel with old deals, just remember the latest.
        posts, _ = fetch_new_posts()
        if posts:
            state["since_id"] = posts[-1]["id"]
            save_state(state)
            log.info("X: started at post %s", state["since_id"])
        return
    posts, media = fetch_new_posts(since_id)
    for post in posts:
        send_to_discord(build_message(post, media))
        state["since_id"] = post["id"]
        save_state(state)
        log.info("X: posted deal %s", post["id"])


def check_all(state):
    failed = False
    try:
        check_x(state)
    except Exception as e:
        log.error("X error: %s", e)
        failed = True
    try:
        hukd.run(state, send_to_discord, AMAZON_TAG, EMBED_COLOUR, BOT_NAME, save_state)
    except Exception as e:
        log.error("HotUKDeals error: %s", e)
        failed = True
    return failed


def main():
    state = load_state()
    while True:
        failed = check_all(state)
        if os.environ.get("RUN_ONCE"):
            # GitHub Actions mode: one check per run
            raise SystemExit(1 if failed else 0)
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
