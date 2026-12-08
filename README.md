# 브롤스타즈 경쟁전 밴픽 도우미 (마스터 1 ~ 프로)

> 기본 PC 버전용으로 만들었습니다. 휴대폰에서도 열리지만, 화면 구성은 PC 브라우저 기준입니다.

맵을 고르면 **마스터 1 ~ 프로 경쟁전** 경기만으로 밴·픽을 추천하고, 1-2-2-1 드래프트를 입력하는 대로 우리 팀 예상 승률(상성 포함)을 계산하는 사이트입니다.

## 구조
| 파일 | 역할 |
|---|---|
| `index.html` | 사이트 (GitHub Pages) |
| `data.json` | 사이트가 읽는 통계 |
| `scripts/collect.py` | 공식 API로 마스터+ 경기를 모아 `data.json` 생성 |
| `.github/workflows/update.yml` | 하루 두 번 자동 수집 |
| `data/` | 수집 상태 (플레이어 풀, 최근 14일 경기) |

처음 `data.json`은 전체 랭크 기준 임시 데이터입니다. 아래 설정 후 첫 수집이 끝나면 마스터+ 데이터로 바뀝니다.

## 설정 (한 번만)
1. **API 키 발급**: https://developer.brawlstars.com 로그인 → My Account → Create New Key
   - 허용 IP(ALLOWED IP ADDRESSES)에 `45.79.218.79` 입력 (RoyaleAPI 프록시 IP. GitHub Actions는 IP가 매번 바뀌어서 프록시를 거칩니다)
2. **키 저장**: 이 저장소 Settings → Secrets and variables → Actions → New repository secret
   - 이름 `BRAWL_API_KEY`, 값에 발급한 키
3. **사이트 켜기**: Settings → Pages → Source: `Deploy from a branch`, Branch: `main` / `/ (root)` → Save
4. **첫 수집**: Actions 탭 → "마스터+ 통계 갱신" → Run workflow

## 랭크 기준 바꾸기
Settings → Secrets and variables → Actions → Variables 에 `MIN_RANK` 추가.
랭크 번호: 브론즈1=1 … 레전더리3=18, 마스터1=19, 마스터2=20, 마스터3=21, 프로=22. 경기에 나온 6명 중 가장 낮은 랭크 기준입니다.

## 로컬 실행
```bash
BRAWL_API_KEY=키 BS_API_BASE=https://api.brawlstars.com/v1 python scripts/collect.py   # 키에 내 IP를 등록한 경우
python -m http.server   # http://localhost:8000
```
