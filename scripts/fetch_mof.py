"""해양수산부_일자별위탁판매현황(공공데이터포털 15102791) → 물김 위판 집계

GitHub Actions가 매일 실행합니다. 인증키는 저장소 Secrets의 MOF_SERVICE_KEY(Decoding 형태)에서 읽습니다.

- 월별 파일(약 38만 행)이 매월 15일경 새로 등록됩니다. 등록된 월 목록은 OAS 문서에서 자동으로 찾습니다.
- 물김만 남깁니다: 수산물표준코드 8103xx(김·돌김·김류) 중 어종상태 '활어'(=물김).
  마른김(건어)·냉동 등은 물김이 아니므로 뺍니다.
- 일자·조합·위판장·품목별로 합쳐 site/data/laver_daily.csv 로 저장합니다.
- 한 번 받은 달은 data/months/ 에 보관하고, 같은 달 파일이 새로 바뀐 경우에만 다시 받습니다.
"""
import csv
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

NS = "15102791/v1"
OAS_URL = f"https://infuser.odcloud.kr/oas/docs?namespace={NS}"
API_BASE = f"https://api.odcloud.kr/api/{NS}/"
START_MONTH = os.environ.get("START_MONTH", "202510")  # 2026년산 시즌 시작(2025년 10월)부터
PER_PAGE = int(os.environ.get("PER_PAGE", "5000"))
TYPES = {  # 공공데이터 품목명 → 수협 앱 표기
    "810301": "방사무늬김(참·슈퍼물김)",
    "810303": "잇바디돌김(곱창물김)",
    "810300": "김류(미분류)",
}
ROOT = os.path.join(os.path.dirname(__file__), "..")
MONTH_DIR = os.path.join(ROOT, "data", "months")
INDEX_PATH = os.path.join(MONTH_DIR, "index.json")
OUT_CSV = os.path.join(ROOT, "site", "data", "laver_daily.csv")
STATUS_JSON = os.path.join(ROOT, "site", "data", "status.json")
HEADER = ["date", "coop", "market", "type_code", "type", "bags", "kg", "amount", "lots", "pmin", "pmax"]
KST = timezone(timedelta(hours=9))


def get(url, timeout=120, tries=4):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "gim-nori-terminal/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(5 * (i + 1))
    raise RuntimeError(f"요청 실패: {url.split('serviceKey')[0]} ({last})")


def list_months():
    """OAS 문서에서 {YYYYMM: uddi} 목록을 만듭니다."""
    oas = json.loads(get(OAS_URL))
    out = {}
    for path, spec in oas.get("paths", {}).items():
        summ = spec.get("get", {}).get("summary", "")
        d = summ[-8:]
        if d.isdigit():
            out[d[:6]] = path.rsplit("/", 1)[-1]
    return out


def num(v):
    try:
        return float(str(v).replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def fetch_month(key, uddi):
    agg = {}
    page, total, seen = 1, None, 0
    while True:
        qs = urllib.parse.urlencode({"page": page, "perPage": PER_PAGE, "returnType": "JSON", "serviceKey": key})
        js = json.loads(get(f"{API_BASE}{uddi}?{qs}"))
        if "data" not in js:
            raise RuntimeError(f"API 응답 이상: {str(js)[:200]}")
        rows = js["data"]
        total = js.get("totalCount", total)
        seen += len(rows)
        for r in rows:
            code = str(r.get("수산물표준코드", "")).strip()
            if not code.startswith("8103") or str(r.get("어종상태명", "")).strip() != "활어":
                continue
            kg, amt = num(r.get("위판중량")), num(r.get("위판금액"))
            if kg <= 0 or amt <= 0:
                continue
            coop = str(r.get("산지조합명", "")).replace("수산업협동조합", "수협").replace(" ", "")
            market = str(r.get("위판장명", "")).strip()
            date = str(r.get("위판일자", ""))[:10]
            k = (date, coop, market, code)
            a = agg.setdefault(k, [0.0, 0.0, 0.0, 0, 1e12, 0.0])
            p = amt / kg
            a[0] += num(r.get("위판수량")); a[1] += kg; a[2] += amt; a[3] += 1
            a[4] = min(a[4], p); a[5] = max(a[5], p)
        if not rows or (total is not None and seen >= total):
            break
        page += 1
    return agg, seen


def write_month(ym, agg):
    path = os.path.join(MONTH_DIR, f"{ym}.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        for (date, coop, market, code), a in sorted(agg.items()):
            w.writerow([date, coop, market, code, TYPES.get(code, code), int(round(a[0])), int(round(a[1])), int(round(a[2])), a[3], int(round(a[4])), int(round(a[5]))])


def main():
    key = os.environ.get("MOF_SERVICE_KEY", "").strip()
    if not key:
        sys.exit("MOF_SERVICE_KEY가 비어 있습니다. 저장소 Settings → Secrets에 인증키를 넣어 주세요.")
    os.makedirs(MONTH_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)
    index = json.load(open(INDEX_PATH, encoding="utf-8")) if os.path.exists(INDEX_PATH) else {}

    months = {ym: u for ym, u in list_months().items() if ym >= START_MONTH}
    print("등록된 월:", ", ".join(sorted(months)))
    failed = []
    for ym in sorted(months):
        uddi = months[ym]
        if index.get(ym, {}).get("uddi") == uddi and os.path.exists(os.path.join(MONTH_DIR, f"{ym}.csv")):
            continue
        try:
            t0 = time.time()
            agg, seen = fetch_month(key, uddi)
            write_month(ym, agg)
            index[ym] = {"uddi": uddi, "source_rows": seen, "laver_rows": len(agg),
                         "fetched_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M")}
            json.dump(index, open(INDEX_PATH, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
            print(f"{ym}: 원자료 {seen:,}행 → 물김 {len(agg):,}행 ({time.time() - t0:.0f}초)")
        except Exception as e:  # noqa: BLE001
            failed.append(ym)
            print(f"{ym}: 실패 - {e}", file=sys.stderr)

    rows = []
    for ym in sorted(index):
        p = os.path.join(MONTH_DIR, f"{ym}.csv")
        if ym >= START_MONTH and os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                rows.extend(list(csv.reader(f))[1:])
    rows.sort()
    with open(OUT_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        w.writerows(rows)
    latest = max((r[0] for r in rows), default="")
    status = {
        "updated_at": datetime.now(KST).strftime("%Y-%m-%d %H:%M"),
        "latest_date": latest,
        "latest_file_month": max(index) if index else "",
        "months": sorted(m for m in index if m >= START_MONTH),
        "rows": len(rows),
        "failed": failed,
    }
    json.dump(status, open(STATUS_JSON, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps(status, ensure_ascii=False))
    if failed:
        sys.exit(f"일부 월 수집 실패: {failed} (다음 실행 때 다시 시도합니다)")


if __name__ == "__main__":
    main()
