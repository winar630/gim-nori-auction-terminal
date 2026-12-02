"""해양수산부_일자별위탁판매현황(공공데이터포털 15102791) → 물김 위판 집계

GitHub Actions가 매일 실행합니다. 인증키는 저장소 Secrets의 MOF_SERVICE_KEY(Decoding 형태)에서 읽습니다.

- 월별 파일(약 38만 행)이 매월 15일경 새로 등록됩니다. 등록된 월 목록은 OAS 문서에서 자동으로 찾습니다.
- 물김만 남깁니다: 수산물표준코드 8103xx(김·돌김·김류) 중 어종상태 '활어'(=물김).
  마른김(건어)·냉동 등은 물김이 아니므로 뺍니다.
- 일자·조합·위판장·품목별로 합쳐 site/data/laver_daily.csv 로 저장합니다.
- 한 번 받은 달은 data/months/ 에 보관하고, 같은 달 파일이 새로 바뀐 경우에만 다시 받습니다.
- 월별 파일이 끝난 다음 날부터 오늘까지는 「위판장별 위탁판매 현황」 실시간 API(15056856)로 날짜별로 받아
  data/recent/ 에 둡니다. 최근 3일은 정정분 반영을 위해 매번 다시 받고, 월별 파일이 나오면 그 기간은 월별 파일로 바뀝니다.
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
PER_PAGE = int(os.environ.get("PER_PAGE", "10000"))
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
DAILY_API = "https://apis.data.go.kr/1192000/select0040List/getselect0040List"  # 위판장별 위탁판매 현황(실시간)
RECENT_DIR = os.path.join(ROOT, "data", "recent")
REFRESH_DAYS = 7  # 최근 1주일은 늦게 등록·정정되는 분을 반영하려고 매번 다시 받음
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


def _root(js):
    # 이 API는 {"responseJson": {"header": {...totalCount...}, "body": {"item": [...]}}} 형태로 답합니다.
    return js.get("responseJson") or js.get("response") or js


def _items(js):
    root = _root(js)
    head, body = root.get("header", {}) or {}, root.get("body", {}) or {}
    items = body.get("items", body.get("item", [])) or []
    if isinstance(items, dict):
        items = items.get("item", [items])
    if isinstance(items, dict):
        items = [items]
    total = head.get("totalCount", body.get("totalCount", 0)) or 0
    return items, int(total)


DEBUG_SHOWN = []
PAGE = {"n": 1000}
STATES = {}
DROPPED = [0]


MODE = {"filter": True}  # 품목코드로 걸러 조회가 안 되면 전체 조회 후 직접 거름


def fetch_day(key, ymd):
    """실시간 API로 하루치 물김(8103xx) 위판을 받아 집계합니다."""
    agg = fetch_day_mode(key, ymd, MODE["filter"])
    if not agg and MODE["filter"] and not MODE.get("checked"):
        MODE["checked"] = True
        alt = fetch_day_mode(key, ymd, False)
        if alt:
            print(f"[점검] 품목코드 조건으로는 0건, 전체 조회로는 {len(alt)}행 → 이후 전체 조회 방식 사용")
            MODE["filter"] = False
            return alt
    return agg


def fetch_day_mode(key, ymd, use_filter):
    agg = {}
    for code in (TYPES if use_filter else [None]):
        page = 1
        while True:
            params = {"serviceKey": key, "numOfRows": PAGE["n"], "pageNo": page, "type": "json", "baseDt": ymd}
            if code:
                params["mprcStdCode"] = code
            qs = urllib.parse.urlencode(params)
            js, raw = None, b""
            for attempt in range(4):  # 일시적 오류·빈 응답은 잠시 쉬었다가 다시
                time.sleep(0.3 + attempt * 4)
                raw = get(f"{DAILY_API}?{qs}")
                try:
                    js = json.loads(raw)
                except ValueError:
                    js = None
                if js or page == 1:
                    break
            if js is None:
                raise RuntimeError(f"실시간 API 응답이 JSON이 아님: {raw[:200]!r}")
            if not js and page == 1 and PAGE["n"] > 50:
                # 한 번에 너무 많이 요청하면 빈 응답({})이 옴 → 쪽당 건수를 줄여 다시
                PAGE["n"] = {1000: 500, 500: 200, 200: 100, 100: 50}.get(PAGE["n"], 50)
                print(f"[점검] 빈 응답 → 쪽당 {PAGE['n']}건으로 줄여 다시 조회")
                continue
            head = _root(js).get("header", {}) or {}
            rcode = str(head.get("resultCode", "00")) if head else "00"
            if rcode == "03":  # NODATA: 그날 그 품목 위판 없음
                break
            if rcode not in ("00", "0"):
                raise RuntimeError(f"실시간 API 오류 {head}")
            items, total = _items(js)
            if not DEBUG_SHOWN:
                DEBUG_SHOWN.append(1)
                print(f"[점검] {ymd} {code or '전체'} 응답 totalCount={total} 첫 항목={json.dumps(items[0], ensure_ascii=False)[:900] if items else '없음'}")
                if not items:
                    print(f"[점검] 응답 원문 앞부분: {raw[:600]!r}")
            for r in items:
                rc = str(r.get("mprcStdCode", "")).strip()
                st = (str(r.get("kdfshSttusCode", "")).strip(), str(r.get("kdfshSttusNm", "")).strip())
                STATES[(rc,) + st] = STATES.get((rc,) + st, 0) + 1
                # 마른김(건어 40)·냉동(30)·가공(50)·선어(20)는 물김이 아님. 활어(10)와 상태 미기재(99·빈칸)는 물김으로 봄
                if rc not in TYPES or (code and rc != code) or st[0] in ("20", "30", "40", "50") or st[1] in ("선어", "냉동", "건어", "가공"):
                    continue
                kg, qty, untpc = num(r.get("csmtWt")), num(r.get("csmtQy")), num(r.get("csmtUntpc"))
                # 실시간 API의 위판금액 칸은 비거나 단위가 다른 경우가 있어, 월별 자료와 같은 기준(수량 × 단가)으로 계산
                amt = qty * untpc if qty > 0 and untpc > 0 else num(r.get("csmtAmount"))
                if kg <= 0 or amt <= 0:
                    DROPPED[0] += 1
                    continue
                d = str(r.get("csmtDe", ymd))
                date = f"{d[:4]}-{d[4:6]}-{d[6:8]}"
                coop = str(r.get("mxtrNm", "")).replace("수산업협동조합", "수협").replace(" ", "")
                k = (date, coop, str(r.get("csmtmktNm", "")).strip(), rc)
                a = agg.setdefault(k, [0.0, 0.0, 0.0, 0, 1e12, 0.0])
                p = amt / kg
                a[0] += num(r.get("csmtQy")); a[1] += kg; a[2] += amt; a[3] += 1
                a[4] = min(a[4], p); a[5] = max(a[5], p)
            if not items or page * PAGE["n"] >= total:
                break
            page += 1
    return agg


def write_rows(path, agg):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(HEADER)
        for (date, coop, market, code), a in sorted(agg.items()):
            w.writerow([date, coop, market, code, TYPES.get(code, code), int(round(a[0])), int(round(a[1])), int(round(a[2])), a[3], int(round(a[4])), int(round(a[5]))])


def probe(key):
    """실시간 API가 비어 있을 때 원인을 찾기 위한 시험 조회 (인증키는 출력하지 않음)."""
    tests = [
        ("이미 위판이 있던 날 20261030, json", {"baseDt": "20261030", "type": "json"}),
        ("20261030, json, 곱창돌김 코드", {"baseDt": "20261030", "type": "json", "mprcStdCode": "810303"}),
        ("20261030, xml", {"baseDt": "20261030"}),
        ("20261030, _type=json", {"baseDt": "20261030", "_type": "json"}),
        ("작년 20251201, json", {"baseDt": "20251201", "type": "json"}),
        ("월 기준 202611, json", {"baseDt": "202611", "type": "json"}),
        ("오늘 전날, json", {"baseDt": (datetime.now(KST) - timedelta(days=1)).strftime("%Y%m%d"), "type": "json"}),
    ]
    for label, extra in tests:
        params = {"serviceKey": key, "numOfRows": 3, "pageNo": 1}
        params.update(extra)
        try:
            req = urllib.request.Request(f"{DAILY_API}?{urllib.parse.urlencode(params)}", headers={"User-Agent": "gim-nori-terminal/1.0"})
            with urllib.request.urlopen(req, timeout=60) as r:
                raw = r.read()
                print(f"[시험] {label}: HTTP {r.status} {len(raw)}바이트 {raw[:500]!r}")
        except urllib.error.HTTPError as e:
            print(f"[시험] {label}: HTTP {e.code} {e.read()[:300]!r}")
        except Exception as e:  # noqa: BLE001
            print(f"[시험] {label}: 오류 {e}")


def update_recent(key, monthly_last):
    """월별 파일이 끝난 다음 날부터 오늘까지 실시간 API로 채웁니다."""
    os.makedirs(RECENT_DIR, exist_ok=True)
    today = datetime.now(KST).date()
    start = (datetime.strptime(monthly_last, "%Y-%m-%d").date() + timedelta(days=1)) if monthly_last else today - timedelta(days=30)
    failed = []
    d = start
    while d <= today:
        ymd = d.strftime("%Y%m%d")
        path = os.path.join(RECENT_DIR, f"{ymd}.csv")
        empty = os.path.exists(path) and sum(1 for _ in open(path, encoding="utf-8")) <= 1
        if not os.path.exists(path) or empty or (today - d).days < REFRESH_DAYS:
            try:
                agg = fetch_day(key, ymd)
                write_rows(path, agg)
                print(f"실시간 {ymd}: 물김 {len(agg)}행")
            except Exception as e:  # noqa: BLE001
                failed.append(ymd)
                print(f"실시간 {ymd}: 실패 - {e}", file=sys.stderr)
        d += timedelta(days=1)
    # 월별 파일로 덮인 날짜는 지움
    for fn in os.listdir(RECENT_DIR):
        if fn.endswith(".csv") and monthly_last and f"{fn[:4]}-{fn[4:6]}-{fn[6:8]}" <= monthly_last:
            os.remove(os.path.join(RECENT_DIR, fn))
    return failed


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
    monthly_last = max((r[0] for r in rows), default="")
    failed += ["실시간 " + x for x in update_recent(key, monthly_last)]
    print("[점검] 실시간 품목·어종상태별 건수:", {"/".join(k): v for k, v in sorted(STATES.items())}, "· 중량/금액 없어 뺀 건수:", DROPPED[0])
    if not any(f.endswith(".csv") and sum(1 for _ in open(os.path.join(RECENT_DIR, f), encoding="utf-8")) > 1 for f in os.listdir(RECENT_DIR)):
        probe(key)
    for fn in sorted(os.listdir(RECENT_DIR)):
        if fn.endswith(".csv"):
            with open(os.path.join(RECENT_DIR, fn), encoding="utf-8") as f:
                rows.extend(r for r in list(csv.reader(f))[1:] if r and r[0] > monthly_last)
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
        "monthly_last_date": monthly_last,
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
