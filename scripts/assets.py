"""브롤러 이미지를 받아 assets/brawlers/ 에 저장하고 assets/brawlers.json 을 만든다.

브롤러 목록(id, 이름)은 공식 API, 이미지는 Brawlify 공개 API/CDN 에서 받는다.
GitHub Actions 에서 실행된다 (.github/workflows/assets.yml).
"""
import json, os, sys, time, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(ROOT, "assets", "brawlers")
INDEX_F = os.path.join(ROOT, "assets", "brawlers.json")
MAP_DIR = os.path.join(ROOT, "assets", "maps")
MAP_INDEX_F = os.path.join(ROOT, "assets", "maps.json")
DATA_F = os.path.join(ROOT, "data.json")
BASE = os.environ.get("BS_API_BASE", "https://bsproxy.royaleapi.dev/v1").rstrip("/")
KEY = os.environ.get("BRAWL_API_KEY", "")
UA = {"User-Agent": "brawl_draft (github.com/FronTheFrost/brawl_draft)"}


def get(url, headers=None, raw=False):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = r.read()
    return data if raw else json.loads(data)


def is_img(data):
    return len(data) > 500 and (data[:4] in (b"\x89PNG", b"RIFF") or data[:3] == b"\xff\xd8\xff")


def maps():
    """경쟁전 맵 이미지: data.json 에 있는 맵만."""
    try:
        with open(DATA_F, encoding="utf-8") as f:
            want = set(json.load(f)["maps"])
    except Exception:
        want = set()
    items = []
    for api in ("https://api.brawlify.com/v1/maps", "https://api.brawlapi.com/v1/maps"):
        try:
            items = get(api).get("list", [])
            break
        except Exception as e:
            print(api, "실패:", e)
    os.makedirs(MAP_DIR, exist_ok=True)
    index = {}
    try:
        with open(MAP_INDEX_F, encoding="utf-8") as f:
            index = json.load(f)
    except Exception:
        pass
    norm = lambda x: "".join(ch for ch in (x or "").lower().replace("’", "'") if ch.isalnum())
    wantn = {norm(w): w for w in want}
    for m in items:
        name = wantn.get(norm(m.get("name")))
        if not name or (name in index and os.path.exists(os.path.join(ROOT, index[name]))):
            continue
        mid = m["id"]
        for u in [m.get("imageUrl"), f"https://cdn.brawlify.com/maps/regular/{mid}.png"]:
            if not u:
                continue
            try:
                data = get(u, raw=True)
                if is_img(data):
                    with open(os.path.join(MAP_DIR, f"{mid}.png"), "wb") as f:
                        f.write(data)
                    index[name] = f"assets/maps/{mid}.png"
                    break
            except Exception:
                pass
    with open(MAP_INDEX_F, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=0)
    miss = sorted(want - set(index))
    print(f"맵 이미지 {len(index)}개, 없는 맵: {miss}")
    for w in miss:
        key = norm(w)[:5]
        print("  비슷한 이름:", w, "->", [m.get("name") for m in items if key and key in norm(m.get("name"))][:5])


def main():
    official = {}
    if KEY:
        try:
            for b in get(BASE + "/brawlers", {"Authorization": "Bearer " + KEY})["items"]:
                official[b["id"]] = b["name"].title()
        except Exception as e:
            print("공식 브롤러 목록 실패:", e)

    urls = {}
    for api in ("https://api.brawlify.com/v1/brawlers", "https://api.brawlapi.com/v1/brawlers"):
        try:
            for b in get(api).get("list", []):
                urls[b["id"]] = [u for u in (b.get("imageUrl2"), b.get("imageUrl"), b.get("imageUrl3")) if u]
                official.setdefault(b["id"], b["name"].title())
            break
        except Exception as e:
            print(api, "실패:", e)

    os.makedirs(OUT_DIR, exist_ok=True)
    index, missing = {}, []
    for bid, name in sorted(official.items()):
        path = os.path.join(OUT_DIR, f"{bid}.png")
        rel = f"assets/brawlers/{bid}.png"
        if os.path.exists(path) and os.path.getsize(path) > 500:
            index[name] = rel
            continue
        cands = urls.get(bid, []) + [
            f"https://cdn.brawlify.com/brawlers/borderless/{bid}.png",
            f"https://cdn.brawlify.com/brawlers/borders/{bid}.png",
        ]
        for u in cands:
            try:
                data = get(u, raw=True)
                if len(data) > 500 and (data[:4] in (b"\x89PNG", b"RIFF") or data[:3] == b"\xff\xd8\xff"):
                    with open(path, "wb") as f:
                        f.write(data)
                    index[name] = rel
                    break
            except Exception:
                pass
            time.sleep(0.1)
        else:
            missing.append(name)
    with open(INDEX_F, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, indent=0)
    print(f"이미지 {len(index)}개 저장, 실패 {len(missing)}개: {missing}")
    if not index:
        sys.exit(1)


if __name__ == "__main__":
    maps()
    main()
