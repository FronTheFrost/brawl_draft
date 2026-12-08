"""브롤스타즈 공식 API로 마스터 1 ~ 프로 경쟁전 경기만 모아 data.json 을 만든다.

환경 변수
  BRAWL_API_KEY  (필수) developer.brawlstars.com 에서 발급한 키
  BS_API_BASE    기본값 https://bsproxy.royaleapi.dev/v1  (IP 고정이 안 되는 GitHub Actions 용 프록시)
  MIN_RANK       기본값 19  (경쟁전 랭크 번호: 브론즈1=1 ... 마스터1=19, 마스터2=20, 마스터3=21, 프로=22)
  WINDOW_DAYS    기본값 14  (최근 며칠 경기를 통계에 쓸지)
  MAX_PLAYERS    기본값 4000 (한 번 실행에 전투 기록을 조회할 플레이어 수)

경쟁전 경기(soloRanked/teamRanked)에서는 API의 brawler.trophies 값이 트로피가 아니라 랭크 번호다.
경기에 나온 6명 중 가장 낮은 랭크가 MIN_RANK 이상인 경기만 집계한다.
"""
import gzip, json, os, sys, time, urllib.request, urllib.error, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_DIR = os.path.join(ROOT, "data")
PLAYERS_F = os.path.join(STATE_DIR, "players.json")
BATTLES_F = os.path.join(STATE_DIR, "battles.json.gz")
OUT_F = os.path.join(ROOT, "data.json")

BASE = os.environ.get("BS_API_BASE", "https://bsproxy.royaleapi.dev/v1").rstrip("/")
KEY = os.environ.get("BRAWL_API_KEY", "")
MIN_RANK = int(os.environ.get("MIN_RANK", "19"))
WINDOW_DAYS = int(os.environ.get("WINDOW_DAYS", "14"))
MAX_PLAYERS = int(os.environ.get("MAX_PLAYERS") or "6000")
WORKERS = int(os.environ.get("WORKERS") or "10")
RANKED_TYPES = {"soloRanked", "teamRanked"}
MODES = {"gemGrab": "Gem Grab", "brawlBall": "Brawl Ball", "heist": "Heist",
         "bounty": "Bounty", "hotZone": "Hot Zone", "knockout": "Knockout"}
SEED_COUNTRIES = ["global", "KR", "JP", "US", "BR", "DE", "FR", "ES", "IT", "TR", "RU", "MX", "PL", "GB", "CN", "TW"]
VS_MIN_GAMES = 10      # 모드별 상성: 이 판 수 이상인 조합만 저장
VSMAP_MIN_GAMES = 4    # 맵별 상성


def api(path, tries=4):
    url = BASE + path
    for i in range(tries):
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + KEY, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if e.code == 403:
                sys.exit("403: API 키가 틀렸거나, 키의 허용 IP에 45.79.218.79 가 없습니다.")
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(2 * (i + 1))
                continue
            return None
        except Exception:
            time.sleep(1 + i)
    return None


def tag_path(tag):
    return urllib.parse.quote(tag if tag.startswith("#") else "#" + tag, safe="")


def parse_time(s):
    return datetime.strptime(s, "%Y%m%dT%H%M%S.%fZ").replace(tzinfo=timezone.utc)


def load_json(path, default):
    try:
        if path.endswith(".gz"):
            with gzip.open(path, "rt", encoding="utf-8") as f:
                return json.load(f)
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def save_json(path, obj, gz=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if gz:
        with gzip.open(path, "wt", encoding="utf-8") as f:
            json.dump(obj, f, separators=(",", ":"))
    else:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))


def bname(b):
    return b["name"].title()


def extract(owner_tag, log):
    """전투 기록에서 마스터+ 경쟁전 경기만 뽑는다. (battle_row, 등장 플레이어 태그들)"""
    out = []
    for it in (log or {}).get("items", []):
        b, ev = it.get("battle", {}), it.get("event", {})
        if b.get("type") not in RANKED_TYPES or b.get("mode") not in MODES:
            continue
        teams = b.get("teams") or []
        if len(teams) != 2 or any(len(t) != 3 for t in teams):
            continue
        if b.get("result") not in ("victory", "defeat") or not ev.get("map"):
            continue
        ranks = [p["brawler"].get("trophies", 0) for t in teams for p in t]
        if min(ranks) < MIN_RANK:
            continue
        own = 0 if any(p["tag"] == owner_tag for p in teams[0]) else 1
        win = own if b["result"] == "victory" else 1 - own
        w = [bname(p["brawler"]) for p in teams[win]]
        l = [bname(p["brawler"]) for p in teams[1 - win]]
        tags = sorted(p["tag"] for t in teams for p in t)
        bid = it["battleTime"] + "".join(tags)
        out.append(([bid, it["battleTime"], b["mode"], ev["map"], w, l, min(ranks)], tags))
    return out


def collect():
    if not KEY:
        sys.exit("BRAWL_API_KEY 환경 변수가 없습니다.")
    now = datetime.now(timezone.utc)
    players = load_json(PLAYERS_F, {})          # tag -> 마지막으로 마스터+ 경기에서 본 시각
    battles = {b[0]: b for b in load_json(BATTLES_F, [])}

    seeds = set()
    for c in SEED_COUNTRIES:
        r = api(f"/rankings/{c}/players?limit=200")
        for p in (r or {}).get("items", []):
            seeds.add(p["tag"])
    print(f"seed {len(seeds)}명, 기존 풀 {len(players)}명", flush=True)

    known = sorted(players, key=lambda t: players[t], reverse=True)
    queue = list(dict.fromkeys(known + sorted(seeds)))
    done = set()

    def job(tag):
        return tag, api(f"/players/{tag_path(tag)}/battlelog")

    # 눈덩이 방식: 한 바퀴 돌며 새로 발견한 마스터+ 플레이어를 다음 바퀴에 조회. MAX_PLAYERS 명까지.
    added, rnd, start = 0, 0, time.time()
    while queue and len(done) < MAX_PLAYERS:
        rnd += 1
        batch = [t for t in queue if t not in done][: MAX_PLAYERS - len(done)]
        if not batch:
            break
        found = []
        print(f"{rnd}바퀴: {len(batch)}명 조회", flush=True)
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            for n, (tag, log) in enumerate(ex.map(job, batch), 1):
                done.add(tag)
                for row, tags in extract(tag, log):
                    if row[0] not in battles:
                        battles[row[0]] = row
                        added += 1
                    for t in tags:
                        if t not in players and t not in done:
                            found.append(t)
                        if players.get(t, "") < row[1]:
                            players[t] = row[1]
                if n % 1000 == 0:
                    print(f"  {n}/{len(batch)} 조회, 새 경기 {added}, {int(time.time()-start)}초", flush=True)
        queue = list(dict.fromkeys(found))

    cutoff = now - timedelta(days=WINDOW_DAYS)
    battles = {k: v for k, v in battles.items() if parse_time(v[1]) >= cutoff}
    pcut = (now - timedelta(days=21)).strftime("%Y%m%dT%H%M%S.000Z")
    players = {t: s for t, s in players.items() if s >= pcut}
    save_json(PLAYERS_F, players)
    save_json(BATTLES_F, sorted(battles.values(), key=lambda b: b[1]), gz=True)
    print(f"새 경기 {added}, 보관 경기 {len(battles)}, 플레이어 풀 {len(players)}", flush=True)
    return list(battles.values())


def aggregate(rows):
    maps, glob, vs, vsm, sy, sym = {}, {}, {}, {}, {}, {}
    times = []
    for _, t, mode, mp, w, l, _r in rows:
        times.append(t)
        M = maps.setdefault(mp, {"mode": MODES[mode], "battles": 0, "b": {}})
        M["battles"] += 1
        for team, won in ((w, 1), (l, 0)):
            for n in team:
                s = M["b"].setdefault(n, [0, 0]); s[0] += won; s[1] += 1
                g = glob.setdefault(n, [0, 0]); g[0] += won; g[1] += 1
        V, VM = vs.setdefault(MODES[mode], {}), vsm.setdefault(mp, {})
        for a in w:
            for b in l:
                x, y = sorted((a, b))
                for T in (V, VM):
                    s = T.setdefault(x + "|" + y, [0, 0])
                    s[0] += 1 if a == x else 0
                    s[1] += 1
        # 같은 팀 조합(시너지): [이긴 판, 판 수]
        Y, YM = sy.setdefault(MODES[mode], {}), sym.setdefault(mp, {})
        for team, won in ((w, 1), (l, 0)):
            for i in range(3):
                for j in range(i + 1, 3):
                    k = "|".join(sorted((team[i], team[j])))
                    for T in (Y, YM):
                        s = T.setdefault(k, [0, 0]); s[0] += won; s[1] += 1
    for M in maps.values():
        M["b"] = sorted(([n, *s] for n, s in M["b"].items()), key=lambda r: -r[2])
    vs = {m: {k: s for k, s in V.items() if s[1] >= VS_MIN_GAMES} for m, V in vs.items()}
    vsm = {m: {k: s for k, s in V.items() if s[1] >= VSMAP_MIN_GAMES} for m, V in vsm.items()}
    sy = {m: {k: s for k, s in V.items() if s[1] >= VS_MIN_GAMES} for m, V in sy.items()}
    sym = {m: {k: s for k, s in V.items() if s[1] >= VSMAP_MIN_GAMES} for m, V in sym.items()}
    fmt = lambda s: f"{s[0:4]}-{s[4:6]}-{s[6:8]}"
    return {
        "meta": {
            "source": "api", "minRank": MIN_RANK, "battles": len(rows),
            "from": fmt(min(times)) if times else None, "to": fmt(max(times)) if times else None,
            "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "partial": False,
        },
        "maps": maps,
        "global": sorted(([n, *s] for n, s in glob.items()), key=lambda r: -r[2]),
        "vs": vs,
        "vsMap": vsm,
        "syn": sy,
        "synMap": sym,
    }


if __name__ == "__main__":
    rows = load_json(BATTLES_F, []) if "--aggregate-only" in sys.argv else collect()
    if len(rows) < 200:
        print(f"마스터+ 경기가 {len(rows)}판뿐이라 data.json 을 바꾸지 않습니다. 다음 실행에서 더 모입니다.")
        sys.exit(0)
    save_json(OUT_F, aggregate(rows))
    print("data.json 저장 완료")
