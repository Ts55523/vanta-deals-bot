"""
HotUKDeals source for the Vanta Locks bot.
Reads the Trending and New RSS feeds, posts every deal not seen before.
Amazon deals get your affiliate tag; other shops keep a normal link.
"""
import re, html, time, logging
import xml.etree.ElementTree as ET
import requests

log = logging.getLogger("vanta")

FEEDS = [
    ("Trending", "https://www.hotukdeals.com/rss/trending"),
    ("New", "https://www.hotukdeals.com/rss/new"),
]
UA = {"User-Agent": "Mozilla/5.0 (VantaLocks deals bot)"}
NS = {"pepper": "http://www.pepper.com/rss", "media": "http://search.yahoo.com/mrss/"}
ASIN_RE = re.compile(r"/(?:dp|gp/product|gp/aw/d)/([A-Z0-9]{10})")
THREAD_ID_RE = re.compile(r"-(\d+)(?:\?|$)")
TEMP_RE = re.compile(r"^\s*(-?\d+)°\s*-\s*")
SEEN_LIMIT = 500


def _ns_find(item, tag):
    # namespaces vary between feeds, so match on the local tag name
    for el in item.iter():
        if el.tag.split("}")[-1] == tag:
            return el
    return None


def fetch_feed(url):
    r = requests.get(url, headers=UA, timeout=20)
    r.raise_for_status()
    root = ET.fromstring(r.content)
    deals = []
    for item in root.iter("item"):
        link = (item.findtext("guid") or item.findtext("link") or "").strip()
        m = THREAD_ID_RE.search(link)
        if not m:
            continue
        merchant_el = _ns_find(item, "merchant")
        img_el = _ns_find(item, "content")
        if img_el is None:
            img_el = _ns_find(item, "thumbnail")
        title = html.unescape(item.findtext("title") or "").strip()
        temp = None
        t = TEMP_RE.match(title)
        if t:
            temp, title = t.group(1), title[t.end():]
        deals.append({
            "id": m.group(1),
            "title": title,
            "temp": temp,
            "thread_url": link.split("?")[0],
            "merchant": merchant_el.get("name") if merchant_el is not None else None,
            "price": merchant_el.get("price") if merchant_el is not None else None,
            "category": (item.findtext("category") or "").strip(),
            "image": (img_el.get("url") if img_el is not None else None),
        })
    return deals


def amazon_link(deal_id, tag):
    """Follow HotUKDeals' Get Deal link and rebuild it with our tag."""
    visit = f"https://www.hotukdeals.com/visit/threadmain/{deal_id}"
    try:
        r = requests.get(visit, headers=UA, timeout=20, allow_redirects=True)
    except requests.RequestException:
        return None
    m = ASIN_RE.search(r.url)
    if "amazon.co.uk" not in r.url or not m:
        return None
    smid = re.search(r"[?&]smid=([A-Z0-9]+)", r.url)
    link = f"https://www.amazon.co.uk/dp/{m.group(1)}?tag={tag}"
    if smid:
        link += f"&smid={smid.group(1)}"
    return link


def build_message(deal, feed_name, tag, colour, bot_name):
    link = None
    if (deal["merchant"] or "").lower().startswith("amazon"):
        link = amazon_link(deal["id"], tag)
    if not link:
        link = f"https://www.hotukdeals.com/visit/threadmain/{deal['id']}"

    big_image = deal["image"].replace("/re/150x150/", "/re/768x768/") if deal["image"] else None
    fields = []
    if deal["price"]:
        fields.append({"name": "Price", "value": deal["price"], "inline": True})
    if deal["merchant"]:
        fields.append({"name": "Shop", "value": deal["merchant"], "inline": True})
    if deal["temp"]:
        fields.append({"name": "Heat", "value": f"{deal['temp']}°", "inline": True})
    fields.append({"name": "Buy", "value": f"[Get deal]({link})"})

    embed = {
        "title": deal["title"][:256],
        "url": link,
        "color": colour,
        "fields": fields,
        "footer": {"text": f"{bot_name} • HotUKDeals {feed_name}" + (f" • {deal['category']}" if deal["category"] else "")},
    }
    if big_image:
        embed["image"] = {"url": big_image}
    return {"embeds": [embed]}


def run(state, send, tag, colour, bot_name, save_state):
    seen = state.setdefault("hukd_seen", [])
    seen_set = set(seen)
    first_run = not seen

    new_deals = []
    for feed_name, url in FEEDS:
        try:
            for d in fetch_feed(url):
                if d["id"] not in seen_set:
                    seen_set.add(d["id"])
                    new_deals.append((feed_name, d))
        except Exception as e:
            log.error("HotUKDeals %s feed error: %s", feed_name, e)

    if first_run:
        # Don't flood the channel on the first run - just remember what's there.
        state["hukd_seen"] = [d["id"] for _, d in new_deals][-SEEN_LIMIT:]
        save_state(state)
        log.info("HotUKDeals: started, remembered %d current deals", len(new_deals))
        return

    for feed_name, d in sorted(new_deals, key=lambda x: int(x[1]["id"])):
        send(build_message(d, feed_name, tag, colour, bot_name))
        seen.append(d["id"])
        state["hukd_seen"] = seen[-SEEN_LIMIT:]
        save_state(state)
        log.info("HotUKDeals: posted %s (%s)", d["id"], feed_name)
        time.sleep(1.5)  # stay well under Discord's webhook limit
