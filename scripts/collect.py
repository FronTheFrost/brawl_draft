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
RANK_HIST = {}           # 이번 실행에서 본 경쟁전 참가자 랭크 번호 분포(필터 전, 확인용)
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
        for rk in ranks:
            RANK_HIST[rk] = RANK_HIST.get(rk, 0) + 1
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


def fit_models(rows):
    """모드별로 '상대·팀원 효과를 뺀 실력'과 상성·시너지를 한꺼번에 추정한다.

    한 판의 결과(로짓) = 이긴 팀 브롤러 실력 합 - 진 팀 실력 합
                       + 맞붙은 9쌍의 상성 + 같은 팀 3쌍씩의 시너지.
    브롤러 실력 = 모드 실력 + 맵 보정. 판 수가 적을수록 0(평균) 쪽으로 강하게 당긴다(L2).
    픽 순서는 API에 없지만, 이렇게 하면 '유리한 상대를 골라서(카운터픽으로) 이긴 것'은
    상성 항으로 빠지고 실력에는 남지 않는다.
    """
    try:
        import numpy as np
        from scipy.sparse import csr_matrix
        from scipy.optimize import minimize
    except ImportError:
        print("numpy/scipy 없음: 모델 생략")
        return {}
    LAM_BASE, LAM_MAP, LAM_VS, LAM_SY = 30.0, 40.0, 40.0, 40.0
    out = {}
    for mode_key, mode_name in MODES.items():
        R = [r for r in rows if r[2] == mode_key]
        if len(R) < 500:
            continue
        names = sorted({n for r in R for n in r[4] + r[5]}); bi = {n: i for i, n in enumerate(names)}; B = len(names)
        maps = sorted({r[3] for r in R}); mi = {m: i for i, m in enumerate(maps)}
        vs, sy, vsg, syg = {}, {}, {}, {}
        for r in R:
            for a in r[4]:
                for b in r[5]:
                    k = tuple(sorted((a, b))); vs.setdefault(k, len(vs)); vsg[k] = vsg.get(k, 0) + 1
            for t in (r[4], r[5]):
                for i in range(3):
                    for j in range(i + 1, 3):
                        k = tuple(sorted((t[i], t[j]))); sy.setdefault(k, len(sy)); syg[k] = syg.get(k, 0) + 1
        nb, nm = B, len(maps) * B
        o_vs, o_sy = nb + nm, nb + nm + len(vs)
        ncol = o_sy + len(sy)
        ri, ci, dv = [], [], []
        for i, r in enumerate(R):
            m = mi[r[3]]
            for team, sg in ((r[4], 1), (r[5], -1)):
                for n in team:
                    ri += [i, i]; ci += [bi[n], nb + m * B + bi[n]]; dv += [sg, sg]
                for a in range(3):
                    for b in range(a + 1, 3):
                        k = tuple(sorted((team[a], team[b]))); ri.append(i); ci.append(o_sy + sy[k]); dv.append(sg)
            for a in r[4]:
                for b in r[5]:
                    k = tuple(sorted((a, b))); ri.append(i); ci.append(o_vs + vs[k]); dv.append(1 if a == k[0] else -1)
        X = csr_matrix((dv, (ri, ci)), shape=(len(R), ncol))
        lam = np.concatenate([np.full(nb, LAM_BASE), np.full(nm, LAM_MAP), np.full(len(vs), LAM_VS), np.full(len(sy), LAM_SY)])

        def f(w):
            z = X @ w
            return np.logaddexp(0, -z).sum() + .5 * (lam * w * w).sum(), -(X.T @ (1 / (1 + np.exp(z)))) + lam * w
        w = minimize(f, np.zeros(ncol), jac=True, method="L-BFGS-B", options={"maxiter": 800}).x
        rd = lambda x: round(float(x), 4)
        M = {"s": {n: rd(w[bi[n]]) for n in names},
             "t": {m: {n: rd(w[nb + mi[m] * B + bi[n]]) for n in names if abs(w[nb + mi[m] * B + bi[n]]) >= 5e-4} for m in maps},
             "v": {"|".join(k): rd(w[o_vs + j]) for k, j in vs.items() if vsg[k] >= VS_MIN_GAMES},
             "y": {"|".join(k): rd(w[o_sy + j]) for k, j in sy.items() if syg[k] >= VS_MIN_GAMES},
             "c": {}}
        # 맵별 '상대 효과': 그 맵에서 실제로 만난 상대들과의 상성 합 평균(+면 유리한 상대를 많이 만남)
        for m in maps:
            acc = {}
            for r in R:
                if r[3] != m:
                    continue
                for t, o in ((r[4], r[5]), (r[5], r[4])):
                    for n in t:
                        tot = 0.0
                        for e in o:
                            k = tuple(sorted((n, e))); tot += w[o_vs + vs[k]] * (1 if n == k[0] else -1)
                        a = acc.setdefault(n, [0.0, 0]); a[0] += tot; a[1] += 1
            M["c"][m] = {n: rd(a[0] / a[1]) for n, a in acc.items() if a[1] >= 20}
        out[mode_name] = M
        print(f"모델 {mode_name}: {len(R)}판, 브롤러 {B}, 상성 {len(M['v'])}, 시너지 {len(M['y'])}", flush=True)
    return out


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
            "rankHist": {str(k): v for k, v in sorted(RANK_HIST.items())},
            "minRankHist": {str(k): sum(1 for r in rows if r[6] == k) for k in sorted({r[6] for r in rows})},
        },
        "maps": maps,
        "global": sorted(([n, *s] for n, s in glob.items()), key=lambda r: -r[2]),
        "vs": vs,
        "vsMap": vsm,
        "syn": sy,
        "synMap": sym,
        "model": fit_models(rows),
    }


if __name__ == "__main__":
    rows = load_json(BATTLES_F, []) if "--aggregate-only" in sys.argv else collect()
    if len(rows) < 200:
        print(f"마스터+ 경기가 {len(rows)}판뿐이라 data.json 을 바꾸지 않습니다. 다음 실행에서 더 모입니다.")
        sys.exit(0)
    save_json(OUT_F, aggregate(rows))
    print("data.json 저장 완료")
