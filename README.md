# GIM NORI AUCTION TERMINAL

전국 수협 물김 위판 현황 대시보드입니다. 해양수산부 「일자별 위탁판매현황」(공공데이터포털 15102791)에서 물김 거래만 골라 수협·김 종류·일자별 위판량과 kg단가를 보여줍니다.

- `site/` — 대시보드 웹페이지 (GitHub Pages로 공개)
- `site/data/laver_daily.csv` — 일자·수협·위판장·종류별 집계 (대시보드가 읽는 자료)
- `data/months/` — 월별 집계 보관분 (같은 달을 다시 받지 않도록)
- `scripts/fetch_mof.py` — 공공데이터포털 API 수집 스크립트
- `.github/workflows/update-data.yml` — 매일 07:00·19:00(KST) 위판자료 확인 → 사이트 갱신
- `.github/workflows/deploy-on-push.yml` — `site/` 파일을 고치면 사이트 다시 올리기

## 처음 설정 (한 번만)

1. **인증키 넣기**: 저장소 **Settings → Secrets and variables → Actions → New repository secret**
   - Name: `MOF_SERVICE_KEY`
   - Secret: 공공데이터포털 인증키(**Decoding** 형태). 마이페이지 → 개인 API인증키에서 복사합니다. 소금 대시보드에 넣은 키와 같은 키입니다.
2. **사이트 켜기**: **Settings → Pages → Build and deployment → Source**를 **GitHub Actions**로 선택.
3. **첫 실행**: **Actions** 탭 → 왼쪽 **물김 위판자료 매일 갱신** → **Run workflow**.
   첫 실행은 9개월치(월 38만 행씩)를 받아서 20~40분쯤 걸립니다. 다음부터는 새 달이 나온 날만 몇 분 걸립니다.
4. 초록색 체크가 뜨면 `https://winar630.github.io/gim-nori-auction-terminal/` 에서 확인합니다.

## 알아둘 점

- 원자료는 **한 달치씩 매월 15일경** 공표됩니다. 그래서 이번 달 위판분은 다음 달 중순에 들어옵니다. 매일 실행은 새 달이 나왔는지 확인하는 용도입니다.
- 물김 = 수산물표준코드 8103xx 중 어종상태 '활어'. 김(810301)은 방사무늬김(참·슈퍼물김), 돌김(810303)은 잇바디돌김(곱창물김), 김류(810300)는 세부 품종이 적히지 않은 거래로 표시합니다.
- kg단가 = 위판금액 ÷ 위판중량. 원자료의 '위판단가(1kg)' 칸은 포대 단가를 총중량으로 나눈 값이라 쓰지 않습니다.
- 더 이전 시즌까지 보려면 `update-data.yml`의 수집 단계에 `START_MONTH: "202410"`처럼 시작월을 넣으면 됩니다.
- 무료 GitHub Pages는 **공개 사이트**입니다. 인증키는 Secrets에 있어 노출되지 않습니다.
- 개발계정 인증키는 하루 10,000회 호출 한도가 있습니다. 첫 실행이 약 700회라 여유가 있습니다.
