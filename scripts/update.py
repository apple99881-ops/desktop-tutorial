#!/usr/bin/env python3
"""공모주 당일매도 보드 자동 갱신.

38커뮤니케이션(일정·수요예측 결과·종목 상세)과 네이버 차트(지수)를 읽어
data/base.json(고정 통계) + template.html 로 index.html 을 다시 만든다.
수집이 부족하면 index.html 을 건드리지 않고 0 이 아닌 코드로 끝난다.

외부 패키지 없이 표준 라이브러리만 쓴다.
  python3 scripts/update.py            # 실제 수집
  IPO_FIXTURE_DIR=dir python3 ...      # 저장해 둔 페이지로 시험
  IPO_TODAY=2026-11-17                 # 기준일 고정(시험용)
  IPO_NOW="2026-11-17 09:00"           # 갱신 시각 고정(시험용)
  IPO_OUT_DIR=dir                      # 결과(index.html·data/*.json)를 이 폴더에 씀. 이전 보드·기록도 여기서 읽음
  IPO_RECORD_DIR=dir                   # 실제 수집한 원본 페이지를 시험용 이름으로 저장
"""
import datetime as dt
import gzip
import html
import json
import math
import os
import re
import ssl
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KST = dt.timezone(dt.timedelta(hours=9))
BASE38 = "https://www.38.co.kr/html/fund/index.htm"
FCHART = "https://fchart.stock.naver.com/sise.nhn?symbol={}&timeframe=day&count=300&requestType=0"
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126 Safari/537.36"}
FIX = os.environ.get("IPO_FIXTURE_DIR")
REC = os.environ.get("IPO_RECORD_DIR")
OUT = os.environ.get("IPO_OUT_DIR") or ROOT  # 결과를 쓰는 곳(운영은 저장소 자체)
# 규칙(점수 문턱·청약·매도·비용·경쟁률 추정 계수)은 data/rules.json 한 곳에서만 정한다
with open(os.path.join(ROOT, "data", "rules.json"), encoding="utf8") as _f:
    RULES = json.load(_f)
RC = RULES["retail_model"]


def log(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- 수집
def fixture_name(url):
    m = re.search(r"dart\.fss\.or\.kr/dsac001/mainG\.do\?selectDate=([\d.]+)&currentPage=(\d+)", url)
    if m:
        return f"dart_{m.group(1)}_{m.group(2)}.html"
    m = re.search(r"symbol=(\w+)", url)
    if m:
        return f"naver_fchart_{m.group(1).lower()}.xml"
    q = dict(re.findall(r"[?&](\w+)=([^&]*)", url))
    if q.get("o") == "v":
        return f"38_v_{q['no']}.html"
    p = q.get("page", "1")
    return f"38_{q['o']}{'' if p == '1' else '_p' + p}.html"


def fetch(url, enc="euc-kr"):
    if FIX:
        path = os.path.join(FIX, fixture_name(url))
        if os.path.exists(path + ".gz"):
            with gzip.open(path + ".gz", "rb") as f:
                return f.read().decode(enc, "replace")
        if not os.path.exists(path):
            return None
        with open(path, "rb") as f:
            return f.read().decode(enc, "replace")
    ctx = ssl.create_default_context()
    if "38.co.kr" in url:
        ctx.set_ciphers("DEFAULT:!DH:!DHE")  # 서버의 약한 DH 키를 피한다(인증서 검증은 유지)
    err = None
    for i in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30, context=ctx) as r:
                raw = r.read()
            if REC:
                os.makedirs(REC, exist_ok=True)
                with gzip.open(os.path.join(REC, fixture_name(url) + ".gz"), "wb", compresslevel=9) as f:
                    f.write(raw)
            return raw.decode(enc, "replace")
        except Exception as e:  # noqa: BLE001
            err = e
            time.sleep(2 + 3 * i)
    log("수집 실패:", url, repr(err))
    return None


def clean(s):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", s))).strip()


def table_rows(doc, keep_empty):
    doc = re.sub(r"<script.*?</script>|<style.*?</style>|<!--.*?-->", "", doc, flags=re.S | re.I)
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", doc, re.S | re.I):
        if "<table" in tr.lower():
            continue
        cells = [clean(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S | re.I)]
        if not keep_empty:
            cells = [c for c in cells if c]
        if any(cells):
            m = re.search(r"o=v&(?:amp;)?no=(\d+)", tr)
            out.append((m.group(1) if m else None, cells))
    return out


def nums(s):
    return [float(x.replace(",", "")) for x in re.findall(r"-?\d[\d,]*(?:\.\d+)?", s or "")]


def num(s):
    n = nums(s)
    return n[0] if n else None


def pdate(s):
    m = re.search(r"(\d{4})[./-](\d{1,2})[./-](\d{1,2})", s or "")
    return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def prange(s):
    """'2026.11.05 ~ 2026.11.06' 또는 '2026.12.03~12.09' → (시작, 끝)"""
    a = pdate(s)
    if not a:
        return None, None
    rest = (s or "").split("~", 1)[1] if "~" in (s or "") else ""
    b = pdate(rest)
    if not b:
        m = re.search(r"(\d{1,2})\.(\d{1,2})", rest)
        if m:
            b = dt.date(a.year + (1 if int(m.group(1)) < a.month else 0), int(m.group(1)), int(m.group(2)))
    return a, b or a


def dstr(d):
    return d.strftime("%Y.%m.%d") if d else None


def list_rows(kind, pages):
    rows = []
    for p in pages:
        doc = fetch(f"{BASE38}?o={kind}" + (f"&page={p}" if p > 1 else ""))
        if not doc:
            continue
        rows += [(no, c) for no, c in table_rows(doc, True) if no and len(c) >= 6 and pdate(c[1])]
    return rows


# ---------------------------------------------------------------- 종목 상세
def is_konex(name, market=None):
    """코넥스 직상장은 과거 통계 표본 밖이라 채점·시장분위기에서 뺀다(코넥스에서 코스닥으로 옮기는 이전상장은 일반 종목)."""
    return "코넥스" in (market or "") or bool(re.search(r"\(코넥스\)\s*$", name or ""))


def is_reit(name):
    """리츠는 과거 통계(연구 엔진)에서 뺐으므로 채점·시장분위기에서도 뺀다."""
    return bool(re.search(r"리츠|REIT", name or "", re.I))


def parse_detail(no, doc):
    R = [c for _, c in table_rows(doc, False)]

    def get(label):
        for c in R:
            if label in c:
                i = c.index(label)
                return c[i + 1] if i + 1 < len(c) else None
        return None

    def starts(label):
        for c in R:
            if c[0] == label:
                return c
        return None

    it = {"no": no, "name": get("종목명"), "market": get("시장구분"), "code": get("종목코드"), "sector": get("업종")}
    if not it["name"]:
        return None
    it["spac"] = "스팩" in it["name"]
    it["reit"] = is_reit(it["name"])
    it["konex"] = is_konex(it["name"], it.get("market"))
    it["sales_mn"] = num(get("매출액"))
    it["net_income_mn"] = num(get("순이익"))
    it["total_shares_offer"] = num(get("총공모주식수"))
    off = get("상장공모") or ""
    m = re.search(r"신주모집\s*:\s*([\d,]+)", off)
    it["new_shares"] = num(m.group(1)) if m else None
    m = re.search(r"구주매출\s*:\s*([\d,]+)", off)
    it["old_shares"] = num(m.group(1)) if m else None
    band = nums(get("희망공모가액"))
    it["band_lo"], it["band_hi"] = (band + [None, None])[:2] if len(band) != 1 else (band[0], band[0])
    it["offer"] = num(get("확정공모가"))
    it["amount_mn"] = num(get("공모금액"))
    comp = get("청약경쟁률") or ""
    m = re.search(r"([\d,.]+)\s*:\s*1", comp)
    it["retail_comp"] = num(m.group(1)) if m else None
    m = re.search(r"비례\s*([\d,.]+)", comp)
    it["prop_comp"] = num(m.group(1)) if m else None

    # 증권사별 물량
    uw = []
    for i, c in enumerate(R):
        if c[0] == "인수회사":
            for c2 in R[i + 1:]:
                if len(c2) < 3 or "주" not in c2[1]:
                    break
                sh, lim = nums(c2[1]), nums(c2[2])
                if sh:
                    uw.append({"broker": c2[0], "shares_lo": sh[0], "shares_hi": sh[-1],
                               "limit_lo": lim[0] if lim else None, "limit_hi": lim[-1] if lim else None,
                               "role": c2[3] if len(c2) > 3 else "인수"})
            break
    if not uw:
        c = starts("주간사")
        if c and len(c) >= 3:
            a, _, b = c[2].partition("청약한도")
            sh, lim = nums(a), nums(b)
            if sh:
                uw.append({"broker": c[1].split(",")[0].strip(), "shares_lo": sh[0], "shares_hi": sh[-1],
                           "limit_lo": lim[0] if lim else None, "limit_hi": lim[-1] if lim else None, "role": "대표주관"})
    it["underwriters"] = uw

    fs, fe = prange(get("수요예측일"))
    ss, se = prange(get("공모청약일"))
    it.update(fcst_start=dstr(fs), fcst_end=dstr(fe), sub_start=dstr(ss), sub_end=dstr(se),
              refund=dstr(pdate(get("환불일"))), listing=dstr(pdate(get("상장일"))))

    it["margin_rate"] = 100.0 if it["spac"] else 50.0
    for c in R:
        if "일반청약자" in c:
            i = c.index("일반청약자")
            sh = nums(re.sub(r"\(.*?\)", "", c[i + 1])) if i + 1 < len(c) else []
            it["retail_shares"] = sh[0] if sh else None
            it["retail_shares_hi"] = sh[-1] if len(sh) > 1 else None
            for x in c:
                if "청약증거금율" in x and num(x):
                    it["margin_rate"] = num(x)
            break

    # 수요예측 결과
    lk = {}
    for c in R:
        m = re.match(r"(6개월|3개월|1개월|15일) 확약$", c[0])
        if m and len(c) >= 2 and num(c[1]) is not None:
            lk[{"6개월": "m6", "3개월": "m3", "1개월": "m1", "15일": "d15"}[m.group(1)]] = num(c[1])
    it["lockup"] = None
    c = starts("총 수량 대비 비율(%)")
    if c and len(c) >= 2:
        it["lockup"] = num(c[1])
    it["inst_comp"] = None
    for i, c in enumerate(R):
        if "단순경쟁" in c and i + 1 < len(R):
            m = re.search(r"([\d,.]+)\s*:\s*1", R[i + 1][-1])
            if m:
                it["inst_comp"] = num(m.group(1))
                it["inst_participants"] = num(R[i + 1][0])
            break
    tot = sum(lk.values())
    it["lockup_d15_share"] = (lk.get("d15", 0) / tot) if tot else None
    top = 0.0
    seen = False
    for i, c in enumerate(R):
        if c[0] == "구분" and c[-1] == "비율(%)":
            for c2 in R[i + 1:]:
                if c2[0].startswith("합계") or len(c2) < 2:
                    break
                p = num(c2[-1]) if "%" in c2[-1] else None
                lab = c2[0]
                price = num(lab)
                if p is not None and "~" not in lab and "미제시" not in lab and "미만" not in lab \
                        and price is not None and it["band_hi"] and price >= it["band_hi"]:
                    top += p
                    seen = True
            break
    it["px_top_or_above_pct"] = round(top, 2) if seen else None

    c = next((c for c in R if c[0].startswith("PER") and "공모가" in c[0]), None)
    it["per_offer"] = num(c[1]) if c and len(c) > 1 else None
    it["float_pct"] = it["listed_shares"] = None
    for c in R:
        if c[0] == "합계" and len(c) >= 9 and c[2] == "100" and c[4] == "100":
            it["listed_shares"], it["float_pct"] = num(c[3]), num(c[8])
            break
    return it


# ---------------------------------------------------------------- 점수
def step(table, v):
    """[[문턱, 점수], ...](큰 문턱부터)에서 v 가 넘는 첫 점수, 없으면 0"""
    return next((p for t, p in table if v >= t), 0)


def score_parts(it, comp, lock, offer, hot5):
    S = RULES["score"]
    amt = (it["total_shares_offer"] * offer / 1e6) if it.get("total_shares_offer") else (it.get("amount_mn") or 0)
    lock = lock or 0
    return {
        "확약률": step(S["lockup"], lock),
        "기관경쟁률": step(S["inst_comp"], comp),
        "공모가 위치": S["offer_at_or_above_top"] if offer >= it["band_hi"] else (S["offer_below_low"] if offer < it["band_lo"] else 0),
        "공모규모": S["amount_small"] if amt <= S["amount_small_max_mn"] else (S["amount_large"] if amt >= S["amount_large_min_mn"] else 0),
        "시장분위기": 0 if hot5 is None else (S["hot"] if hot5 >= S["hot_min"] else (S["cold"] if hot5 < S["cold_below"] else 0)),
    }


def finish_item(it, today, hot5):
    L, se, fe = pdate(it["listing"]), pdate(it["sub_end"]), pdate(it["fcst_end"])
    it["offer_fixed"] = bool(it["offer"])
    it["calc_offer"] = it["offer"] or it["band_hi"]
    if se and se < today:
        it["stage"] = "상장 대기"
    elif it["inst_comp"] or it["offer"]:
        it["stage"] = "청약 대기"
    elif fe and fe < today:
        it["stage"] = "결과 발표 대기"
    else:
        it["stage"] = "수요예측 대기"
    it["score"] = it["score_parts"] = None
    flags = []
    if it["spac"] or it["reit"] or it.get("konex"):
        it["flags"] = flags
        return it
    if it["inst_comp"] and it["offer"] and it["band_hi"] and it["band_lo"]:
        it["score_parts"] = score_parts(it, it["inst_comp"], it["lockup"], it["offer"], hot5)
        it["score"] = sum(it["score_parts"].values())
        if it["amount_mn"]:
            x = (RC["b0"] + RC["log_comp"] * math.log1p(it["inst_comp"]) + RC["lockup"] * (it["lockup"] or 0)
                 + RC["hot5"] * hot5 + RC["log_amt"] * math.log1p(it["amount_mn"]))
            it["retail_comp_pred"] = round(math.exp(x), 1)
    elif it["band_hi"] and it["band_lo"]:
        cols = [("1% 미만", 0.5), ("1~5%", 3), ("5~10%", 7.5), ("10~20%", 15), ("20% 이상", 25)]
        rws = [("200 미만", 100), ("200~500", 350), ("500~1000", 750), ("1000 이상", 1500)]
        it["scen"] = {"cols": [c for c, _ in cols], "rows": [
            {"comp": r, "cells": [{"score": sum(score_parts(it, cv, lv, it["band_hi"], hot5).values())} for _, lv in cols]}
            for r, cv in rws]}
    # 주의·호재 표시
    if it.get("lockup_d15_share") is not None and it["lockup_d15_share"] >= 0.7 and (it["lockup"] or 0) >= 1:
        flags.append(["warn", f"확약의 {it['lockup_d15_share'] * 100:.0f}%가 15일짜리라 실질 잠금 효과가 약함"])
    if it.get("px_top_or_above_pct") is not None and it["px_top_or_above_pct"] >= 95:
        flags.append(["good", "기관 95% 이상이 밴드 상단 이상 가격 제시"])
    if it["offer"] and it["band_lo"] and it["offer"] < it["band_lo"]:
        flags.append(["bad", "공모가가 희망가 하단 아래로 확정 — 기관 수요 부진"])
    if it["retail_comp"] and it["retail_comp"] >= 1000:
        flags.append(["good", f"일반청약 경쟁률 {it['retail_comp']:,.0f}:1 — 1,000:1 이상은 종가 손실 7%, 시초가 중앙값 +121%"])
    if it["float_pct"] is not None:
        if it["float_pct"] <= 25:
            flags.append(["good", f"상장일 유통가능 약 {it['float_pct']:.0f}% — 가벼운 편"])
        elif it["float_pct"] >= 35:
            flags.append(["warn", f"상장일 유통가능 약 {it['float_pct']:.0f}% — 물량 부담"])
    if it["per_offer"] and it["per_offer"] > 40:
        flags.append(["warn", f"공모가 기준 PER {it['per_offer']:.0f}배 — 고평가 의심"])
    if it["net_income_mn"] is not None and it["net_income_mn"] < 0:
        flags.append(["warn", "직전 사업연도 순손실 — 현행 제도에서 적자는 시초가 중앙값 +55% (흑자 +74%), 종가 손실 31% (흑자 21%)"])
    if it["amount_mn"] and it["amount_mn"] >= 100000:
        flags.append(["warn", f"공모규모 {it['amount_mn'] / 100:,.0f}억 — 대형은 첫날 상승폭이 작은 경향"])
    if it["calc_offer"] and it["calc_offer"] >= 30000:
        flags.append(["warn", "공모가 3만원 이상 — 과거 손실 확률 상승 구간"])
    if it["old_shares"] and it["total_shares_offer"] and it["old_shares"] / it["total_shares_offer"] >= 0.2:
        flags.append(["warn", f"구주매출 {it['old_shares'] / it['total_shares_offer'] * 100:.0f}% — 공모자금 일부가 기존 주주에게 감"])
    it["flags"] = flags
    return it


# ---------------------------------------------------------------- 철회·일정 변경
# 38커뮤니케이션은 공모를 철회한 종목을 설명 없이 일정표에서 지운다.
# 그래서 직전 보드에 있던 종목이 사라지면 DART 기타법인 공시 목록에서 철회신고서를 찾아 이유를 붙인다.
DART_LIST = "https://dart.fss.or.kr/dsac001/mainG.do?selectDate={}&currentPage={}"
EVENTS = os.path.join(OUT, "data", "events.json")
GONE_KEEP_DAYS = 14     # 철회·사라짐을 보드에 남겨 두는 기간
CHANGE_KEEP_DAYS = 7    # 일정 변경 표시를 남겨 두는 기간
_dart_days = {}


def norm_name(s):
    return re.sub(r"\(.*?\)|㈜|주식회사|\s", "", s or "")


def same_corp(a, b):
    a, b = norm_name(a), norm_name(b)
    if not a or not b:
        return False
    return a == b or (min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a)))


def dart_day(d):
    """그날 DART 기타법인(비상장) 공시 목록. 공모 준비 회사는 상장 전이라 여기에 나온다."""
    if d in _dart_days:
        return _dart_days[d]
    out = []
    for page in range(1, 8):
        doc = fetch(DART_LIST.format(d.strftime("%Y.%m.%d"), page), enc="utf-8")
        if not doc:
            break
        n = 0
        for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", doc, re.S | re.I):
            c = [clean(x) for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S | re.I)]
            m = re.search(r"rcpNo=(\d+)", tr)
            if len(c) >= 5 and m:
                n += 1
                out.append({"time": c[0], "corp": re.sub(r"^[유코넥기]\s+", "", c[1]), "report": c[2],
                            "rcp": m.group(1), "rm": c[5] if len(c) > 5 else ""})
        if n < 100:
            break
        if not FIX:
            time.sleep(0.3)
    _dart_days[d] = out
    return out


def find_withdrawal(name, start, end):
    """start~end 사이 DART 공시에서 그 회사의 철회신고서(또는 '철회됨' 표시)를 찾는다."""
    marked = None
    d = end
    while d >= start:
        if d.weekday() < 5:
            for r in dart_day(d):
                if not same_corp(r["corp"], name):
                    continue
                if "철회신고서" in r["report"]:
                    return {"kind": "철회", "date": d.strftime("%Y.%m.%d"), "time": r["time"], "rcp": r["rcp"]}
                if "철" in r["rm"] and not marked:
                    marked = {"kind": "철회", "date": None, "time": None, "rcp": r["rcp"]}
        d -= dt.timedelta(days=1)
    return marked


def load_events():
    try:
        with open(EVENTS, encoding="utf8") as f:
            ev = json.load(f)
    except Exception:
        ev = {}
    return {"gone": ev.get("gone", []), "changes": ev.get("changes", [])}


def prev_board():
    try:
        with open(os.path.join(OUT, "index.html"), encoding="utf8") as f:
            s = f.read()
        m = re.search(r'<script id="data" type="application/json">(.*?)</script>', s, re.S)
        return json.loads(m.group(1)) if m else {}
    except Exception as e:  # noqa: BLE001
        log("이전 보드를 읽지 못했습니다:", repr(e))
        return {}


def track_events(items, listed_nos, today):
    ev, prev = load_events(), prev_board()
    prev_items = {p["no"]: p for p in prev.get("items", []) if p.get("no")}
    cur = {it["no"]: it for it in items}
    known = {g["no"] for g in ev["gone"]}

    def ended(p):
        L, se = pdate(p.get("listing")), pdate(p.get("sub_end"))
        return (L and L < today) or (se and (today - se).days > 25)

    vanished = [p for no, p in prev_items.items() if no not in cur and no not in listed_nos and no not in known and not ended(p)]
    if len(vanished) > 4:
        log("한 번에 사라진 종목이 너무 많아 수집 문제로 보고 기록하지 않습니다:", [p["name"] for p in vanished])
        vanished = []
    for p in vanished:
        log("일정표에서 사라짐:", p["name"])
        ev["gone"].append({"no": p["no"], "name": p["name"], "since": today.isoformat(), "kind": "확인 필요",
                           "sub_start": p.get("sub_start"), "sub_end": p.get("sub_end")})
    for g in ev["gone"]:
        if g.get("kind") != "철회" or not g.get("date"):
            since = pdate(g.get("since")) or today
            hit = find_withdrawal(g["name"], max(since - dt.timedelta(days=7), today - dt.timedelta(days=GONE_KEEP_DAYS + 7)), today)
            if hit and (hit.get("date") or g.get("kind") != "철회"):
                g.update(hit)
                log("DART 철회 확인:", g["name"], hit)
    ev["gone"] = [g for g in ev["gone"] if g["no"] not in cur and (today - (pdate(g.get("since")) or today)).days <= GONE_KEEP_DAYS]

    for no, it in cur.items():
        p = prev_items.get(no)
        if p and p.get("sub_start") and it.get("sub_start") and p["sub_start"] != it["sub_start"]:
            ch = {"no": no, "name": it["name"], "what": "청약일", "from": p["sub_start"], "to": it["sub_start"], "since": today.isoformat()}
            if not any(c["no"] == no and c["to"] == ch["to"] for c in ev["changes"]):
                ev["changes"].append(ch)
                log("일정 변경:", it["name"], ch["from"], "→", ch["to"])
    ev["changes"] = [c for c in ev["changes"] if c["no"] in cur and (today - (pdate(c.get("since")) or today)).days <= CHANGE_KEEP_DAYS]
    for c in ev["changes"]:
        cur[c["no"]]["changed"] = c
    return ev  # 저장은 main 끝에서 다른 결과물과 함께 한다


# ---------------------------------------------------------------- 시장
def index_series(symbol):
    doc = fetch(FCHART.format(symbol))
    out = []
    for d, _o, _h, _l, c, _v in re.findall(r'data="(\d{8})\|([^|]*)\|([^|]*)\|([^|]*)\|([^|]*)\|([^"]*)"', doc or ""):
        try:
            out.append((f"{d[:4]}-{d[4:6]}-{d[6:]}", float(c)))
        except ValueError:
            pass
    return out


def regime_of(series, G=None):
    """rules.json regime 기준. 강세장: 종가>평균선 & 모멘텀>0 / 약세장: 종가<평균선 & 모멘텀<0 / 그 외 횡보.
    급락: crash_days 수익률 <= crash_le. 보드 약세 모드(weak) = 약세장 또는 급락."""
    G = G or RULES["regime"]
    c = [v for _, v in series]
    n_ma, n_mo, n_cr = G["ma_days"], G["mom_days"], G["crash_days"]
    last, ma = c[-1], sum(c[-n_ma:]) / len(c[-n_ma:])
    r20, r60 = last / c[-(n_cr + 1)] - 1, last / c[-(n_mo + 1)] - 1
    state = "강세장" if last > ma and r60 > 0 else "약세장" if last < ma and r60 < 0 else "횡보"
    crash = r20 <= G["crash_le"]
    return {"state": state, "r20": r20, "r60": r60, "ma120": ma, "crash": crash, "weak": state == "약세장" or crash}


def regime_note(r):
    """판정과 최근 흐름이 엇갈릴 때 화면에 붙일 설명. 판정 기준 자체는 바꾸지 않는다(과거 통계가 이 기준으로 나뉘어 있음)."""
    if r["state"] == "약세장" and r["r20"] >= 0.10:
        return f"20일 {r['r20'] * 100:+.1f}% 반등 중이지만 아직 120일 평균선 아래라 약세장으로 분류"
    if r["state"] == "강세장" and r["r20"] <= -0.10:
        return f"20일 {r['r20'] * 100:+.1f}% 급락 중이지만 아직 120일 평균선 위라 강세장으로 분류"
    return None


# ---------------------------------------------------------------- AI 토론방용 요약
# 토론방의 AI(클로드 코드·제미나이 CLI)가 HTML을 뜯지 않고 바로 읽을 수 있게, 보드와 같은 판단을 사람이 읽는 JSON으로 남긴다.
def pct_s(v, d=0):
    return None if v is None else f"{v * 100:+.{d}f}%"


def prop_min_of(weak):
    sub = RULES["subscribe"]
    return sub["prop_min_weak"] if weak else sub["prop_min_normal"]


def verdict_of(it, prop_min):
    mn = RULES["subscribe"]["min_score"]
    if it.get("spac"):
        return "패스", "스팩은 1주 수익이 청약수수료보다 작음"
    if it.get("reit"):
        return "패스", "리츠는 과거 통계 표본 밖이라 채점하지 않음"
    if it.get("konex"):
        return "패스", "코넥스 상장은 과거 통계 표본 밖이라 채점하지 않음"
    s = it.get("score")
    if s is not None:
        if s >= prop_min:
            return "균등+비례 청약", f"{s}점 (비례는 {prop_min}점부터)"
        if s >= mn:
            return "균등만 청약", f"{s}점 ({mn}점 이상)"
        return "패스", f"{s}점 ({mn}점 미만)"
    if it.get("offer") and it.get("band_lo") and it["offer"] < it["band_lo"]:
        return "패스", "공모가가 희망가 하단 아래로 확정"
    return "결과 대기", "수요예측 결과 공시 전"


def write_board_json(data, today):
    m, weak = data["market"], data["market"]["weak_regime"]
    prop_min = prop_min_of(weak)
    sub, sell, S = RULES["subscribe"], RULES["sell"], RULES["score"]
    mn = sub["min_score"]
    items = []
    for it in data["items"]:
        v, why = verdict_of(it, prop_min)
        L = pdate(it.get("listing"))
        items.append({
            "종목": it["name"], "번호": it["no"], "시장": it.get("market"), "단계": it.get("stage"),
            "결론": v, "이유": why, "점수": it.get("score"), "점수내역": it.get("score_parts"),
            "기관경쟁률": it.get("inst_comp"), "확약률%": it.get("lockup"), "공모가": it.get("offer"),
            "희망가": [it.get("band_lo"), it.get("band_hi")], "일반경쟁률": it.get("retail_comp"),
            "수요예측": [it.get("fcst_start"), it.get("fcst_end")], "청약": [it.get("sub_start"), it.get("sub_end")],
            "환불": it.get("refund"), "상장": it.get("listing"), "상장까지_일": (L - today).days if L else None,
            "증권사": [u["broker"] for u in it.get("underwriters", [])], "업종": it.get("sector"),
            "주의": [f[1] for f in it.get("flags", [])], "일정변경": it.get("changed"),
        })
    track, tally = [], {"수익": 0, "손실": 0, "손실 피함": 0, "수익 놓침": 0, "미채점": 0}
    for r in data["recent"]:
        scored = r.get("score") is not None
        took = scored and r["score"] >= mn
        win = (r.get("r_open") or 0) > 0
        res = "미채점" if not scored else ("수익" if win else "손실") if took else ("수익 놓침" if win else "손실 피함")
        tally[res] += 1
        track.append({"상장": r["date"], "종목": r["name"], "점수": r.get("score"),
                      "보드판정": "미채점" if not scored else "청약" if took else "패스",
                      "시초가": pct_s(r.get("r_open")), "첫날종가": pct_s(r.get("r_close1")), "결과": res})
    board = {
        "기준시각": data["updated_at"],
        "설명": "공모주 당일매도 보드의 현재 판단. 보드 화면(index.html)과 같은 규칙으로 계산했다. 투자 권유가 아니다.",
        "시장": {"코스닥": m["kosdaq_last"], "기준일": m["kosdaq_date"], "20일": pct_s(m["kosdaq_20d"], 1),
               "60일": pct_s(m.get("kosdaq_60d"), 1), "코스피_판정": m["regime_kospi"], "코스닥_판정": m["regime_kosdaq"],
               "보드_모드": f"{'약세장' if weak else '보통장'} 모드 (비례 청약 {prop_min}점부터)", "참고": m.get("regime_note"),
               "직전5건_시초가_평균": pct_s(m["hot5"]),
               "최근_첫날종가_공모가_아래": f"{m['recent_below_offer_close']}/{m['recent_n']}건"},
        "전략": {"청약": f"{mn}점 이상만. {mn}~{sub['prop_min_normal'] - 1}점은 균등 최소({sub['eq_shares']}주)만",
               "비례": f"{prop_min}점 이상. 마통은 약세장 금지, 일반청약 경쟁률 확정 전 보류, 그 외 나쁜 경우(하위 10%) 수익으로 이자를 넘길 때만",
               "매도": f"상장일 장전 동시호가에 전량(시초가 단일가). 미체결분은 {sell['deadline']} 전 정리. 트레일링 없음",
               "점수": f"확약률 0~{S['lockup'][0][1]} + 기관경쟁률 0~{S['inst_comp'][0][1]} + 공모가 위치 {S['offer_below_low']}~{S['offer_at_or_above_top']}"
                     f" + 공모규모 {S['amount_large']}~{S['amount_small']} + 직전 {RULES['hot5']['window']}건 분위기 {S['cold']}~{S['hot']} (최대 {S['max']}점)",
               "통계_기준일": data.get("stats_asof")},
        "종목": items,
        "철회": data.get("gone", []),
        "최근상장_검증": track, "검증_요약": tally,
        "수집_경고": data.get("warnings", []),
        "봉인_성적표": data.get("track_record"),
        "출처": "38커뮤니케이션(일정·수요예측·청약), DART(철회), 네이버 금융 차트(지수). 과거 통계는 data/base.json",
    }
    return board


# ---------------------------------------------------------------- 예측 봉인
# 보드가 상장 전에 낸 판단을 남겨 두고 실제 결과와 맞춰 본다(사후 재계산이 아닌 실전 성적표).
# 시점 1(at_sub): 청약 마감일까지 갱신, 마감 다음 실행에서 잠금
# 시점 2(pre_listing): 청약 마감 뒤 ~ 상장일 09:00 전까지 갱신, 그 뒤 잠금. 놓치면 missed
# 잠긴 시점은 다시 쓰지 않는다. 결과는 상장일 장중엔 시초가만(open_only), 장 마감 뒤(16시)나 다음 날 확정(final)
PRED = os.path.join(OUT, "data", "predictions.json")
PRED_VERSION = 1
SEAL_OPEN_HOUR = 9     # 상장일 이 시각 전까지 시점 2 갱신
CLOSE_FINAL_HOUR = 16  # 상장일 이 시각부터 종가를 확정으로 본다


def rules_hash():
    import hashlib
    return hashlib.sha256(json.dumps(RULES, ensure_ascii=False, sort_keys=True).encode("utf8")).hexdigest()[:12]


def load_preds():
    try:
        with open(PRED, encoding="utf8") as f:
            p = json.load(f)
        if isinstance(p.get("items"), dict):
            return p
    except FileNotFoundError:
        pass
    except Exception as e:  # noqa: BLE001
        sys.exit(f"predictions.json 을 읽지 못했습니다({e!r}). 봉인 기록 보호를 위해 멈춥니다.")
    return {"version": PRED_VERSION, "items": {}}


def snapshot(it, market, now):
    prop_min = prop_min_of(market["weak_regime"])
    v, why = verdict_of(it, prop_min)
    return {"sealed_at": now.strftime("%Y-%m-%d %H:%M"), "rules_version": RULES.get("version"), "rules_hash": rules_hash(),
            "stage": it.get("stage"), "verdict": v, "reason": why, "score": it.get("score"), "score_parts": it.get("score_parts"),
            "offer": it.get("offer"), "inst_comp": it.get("inst_comp"), "lockup": it.get("lockup"),
            "retail_comp": it.get("retail_comp"), "retail_comp_pred": it.get("retail_comp_pred"),
            "hot5": market.get("hot5"), "weak_regime": market.get("weak_regime"), "flags": [f[1] for f in it.get("flags", [])]}


def net_1sh(offer, r):
    """1주 배정·매도 시 비용 후 손익(원): 매도세는 매도금액 기준, 청약수수료 1건"""
    if offer is None or r is None:
        return None
    c = RULES["cost"]
    return round(offer * r - offer * (1 + r) * c["sell_tax"] - c["sub_fee"], 1)


def seal_predictions(preds, items, listed, gone, market, today, now):
    P = preds["items"]
    for it in items:
        rec = P.setdefault(it["no"], {"no": it["no"], "name": it["name"], "status": "active",
                                      "at_sub": None, "pre_listing": None, "locked": []})
        if "result" in rec or rec.get("status") != "active":
            continue
        rec.update(name=it["name"], market=it.get("market"), sub_end=it.get("sub_end"), listing=it.get("listing"))
        ex = "스팩" if it.get("spac") else "리츠" if it.get("reit") else "코넥스" if it.get("konex") else None
        if ex:   # 상장 결과 목록에서 빠지는 종목이라 봉인하지 않는다(영구 '결과 대기' 방지, T005 G2·G10)
            rec["status"], rec["excluded"] = "excluded", f"{ex}는 성적표 대상이 아님"
            continue
        se, L = pdate(it.get("sub_end")), pdate(it.get("listing"))
        snap = snapshot(it, market, now)
        if "at_sub" not in rec["locked"]:
            if se is None or today <= se:
                rec["at_sub"] = snap
            else:
                rec["locked"].append("at_sub")
                rec["at_sub_missed"] = rec["at_sub"] is None
        if "at_sub" in rec["locked"] and "pre_listing" not in rec["locked"]:
            before = L is None or today < L or (today == L and now.hour < SEAL_OPEN_HOUR)
            if before:
                rec["pre_listing"] = snap
            else:
                rec["locked"].append("pre_listing")
                rec["pre_listing_missed"] = rec["pre_listing"] is None
    gone_no = {g["no"]: g for g in gone if g.get("kind") == "철회"}
    for no, rec in P.items():
        if rec.get("status") != "active":
            continue
        x = listed.get(no)
        if x:
            for st in ("at_sub", "pre_listing"):
                if st not in rec["locked"]:
                    rec["locked"].append(st)
                    rec[st + "_missed"] = rec[st] is None
            final = x["r_close1"] is not None and (x["d"] < today or (x["d"] == today and now.hour >= CLOSE_FINAL_HOUR))
            res = rec.get("result") or {}
            if res.get("state") == "final":
                continue
            rec["result"] = {"state": "final" if final else "open_only", "listing": x["d"].isoformat(), "offer": x["offer"],
                             "r_open": round(x["r_open"], 6), "r_close1": round(x["r_close1"], 6) if final else None,
                             "net_open_1sh": net_1sh(x["offer"], x["r_open"]),
                             "net_close_1sh": net_1sh(x["offer"], x["r_close1"]) if final else None,
                             "recorded_at": now.strftime("%Y-%m-%d %H:%M")}
            rec["listing"] = x["d"].strftime("%Y.%m.%d")
        elif no in gone_no:
            rec["status"] = "withdrawn"
            rec["withdrawn"] = {k: gone_no[no].get(k) for k in ("date", "rcp")}
    preds["version"] = PRED_VERSION
    return preds


def _track_block(preds, stage):
    """한 봉인 시점(stage) 기준 성적. 승패는 비용 후 1주 손익(시초가 매도)."""
    t = {"확정": 0, "청약_이익": 0, "청약_손실": 0, "패스_손실피함": 0, "패스_이익놓침": 0, "미채점": 0, "봉인_놓침": 0,
         "청약_손익합_1주": 0.0, "청약_최악_1주": None}
    for rec in preds["items"].values():
        res = rec.get("result")
        if not res or res["state"] != "final":
            continue
        t["확정"] += 1
        snap = rec.get(stage)
        if not snap:
            t["봉인_놓침"] += 1
            continue
        v = snap.get("verdict")
        win = (res.get("net_open_1sh") or 0) > 0
        if v in ("균등만 청약", "균등+비례 청약"):
            t["청약_이익" if win else "청약_손실"] += 1
            w = res.get("net_open_1sh") or 0
            t["청약_손익합_1주"] = round(t["청약_손익합_1주"] + w, 1)
            t["청약_최악_1주"] = w if t["청약_최악_1주"] is None else min(t["청약_최악_1주"], w)
        elif v == "패스":
            t["패스_이익놓침" if win else "패스_손실피함"] += 1
        else:
            t["미채점"] += 1
    return t


def track_signal(block):
    """실패 신호(rules.json track_signal): 청약 마감 시점 기준 청약 종목의 비용 후 손실 비율."""
    G = RULES["track_signal"]
    n = block["청약_이익"] + block["청약_손실"]
    rate = block["청약_손실"] / n if n else None
    if n >= G["review_n"] and rate > G["review_loss_rate"]:
        lv = "재검토"
    elif n >= G["warn_n"] and rate > G["warn_loss_rate"]:
        lv = "주의"
    elif n < G["warn_n"]:
        lv = "표본 부족"
    else:
        lv = "정상"
    return {"단계": lv, "청약_n": n, "손실률": rate,
            "기준": f"{G['warn_n']}건↑ 손실 {G['warn_loss_rate']:.0%} 초과 주의, {G['review_n']}건↑ {G['review_loss_rate']:.0%} 초과 재검토"}


def track_record(preds):
    """봉인 성적표: 청약 판단 시점(at_sub)과 상장 직전(pre_listing)을 따로 센다. 실패 신호는 청약 마감 기준."""
    sub = _track_block(preds, "at_sub")
    return {"청약_마감_기준": sub, "상장_직전_기준": _track_block(preds, "pre_listing"),
            "시초가만": sum(1 for r in preds["items"].values() if (r.get("result") or {}).get("state") == "open_only"),
            "실패_신호": track_signal(sub), "봉인_제외": sum(1 for r in preds["items"].values() if r.get("status") == "excluded"),
            "점검": {"주기_청약_n": CHECK_EVERY, "다음_점검_청약_n": (track_signal(sub)["청약_n"] // CHECK_EVERY + 1) * CHECK_EVERY}}


CHECK_EVERY = 30   # T004: 봉인 청약 30건마다 성적과 규칙을 다시 본다


def _verdict(snap):
    return (snap or {}).get("verdict")


def seal_list(preds, n=50):
    """화면 성적표용 최근 봉인 목록(공개 저장소에 그대로 나가는 값만)."""
    rows = []
    for rec in preds["items"].values():
        if rec.get("status") == "excluded":
            continue
        res = rec.get("result") or {}
        rows.append({"no": rec["no"], "name": rec.get("name"), "status": rec.get("status"),
                     "listing": res.get("listing") or (rec.get("listing") or "").replace(".", "-") or None,
                     "sub_end": (rec.get("sub_end") or "").replace(".", "-") or None,
                     "at_sub": _verdict(rec.get("at_sub")), "at_sub_score": (rec.get("at_sub") or {}).get("score"),
                     "at_sub_missed": bool(rec.get("at_sub_missed")), "pre_listing": _verdict(rec.get("pre_listing")),
                     "state": res.get("state"), "r_open": res.get("r_open"), "net_open_1sh": res.get("net_open_1sh")})
    rows.sort(key=lambda r: (r["listing"] or r["sub_end"] or "9999"), reverse=True)
    return rows[:n]


# ---------------------------------------------------------------- 저장
def write_all(files):
    """임시 파일에 먼저 모두 쓴 뒤 os.replace 로 바꾼다."""
    tmps = []
    try:
        for rel, text in files.items():
            path = os.path.join(OUT, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf8", newline="\n") as f:
                f.write(text)
            tmps.append((tmp, path))
    except Exception:
        for tmp, _ in tmps:
            os.remove(tmp)
        raise
    for tmp, path in tmps:
        os.replace(tmp, path)


# ---------------------------------------------------------------- 실행
def main():
    now = dt.datetime.strptime(os.environ["IPO_NOW"], "%Y-%m-%d %H:%M").replace(tzinfo=KST) if os.environ.get("IPO_NOW") \
        else dt.datetime.now(KST)
    today = pdate(os.environ.get("IPO_TODAY")) or now.date()
    base = json.load(open(os.path.join(ROOT, "data", "base.json"), encoding="utf8"))

    kq, kp = index_series("KOSDAQ"), index_series("KOSPI")
    if len(kq) < 130 or len(kp) < 130:
        sys.exit("지수 데이터를 충분히 받지 못했습니다. index.html 을 바꾸지 않습니다.")
    rq, rp = regime_of(kq), regime_of(kp)

    r1 = {no: c for no, c in list_rows("r1", [1, 2, 3])}
    nw = list_rows("nw", [1, 2])
    # 청약이 끝난 지 3주 넘은 종목은 이미 상장했으므로 상세를 읽지 않는다
    sched = [(no, c) for no, c in list_rows("k", [1, 2])
             if prange(c[1])[1] and (prange(c[1])[1] - today).days >= -21] + list_rows("r", [1])
    if not nw or not sched:
        sys.exit("일정 목록을 받지 못했습니다. index.html 을 바꾸지 않습니다.")

    # 최근 상장 실적(스팩 제외) → 시장분위기
    listed = []
    for no, c in nw:
        d, offer, opn = pdate(c[1]), num(c[4]), num(c[6])
        if "스팩" in c[0] or is_reit(c[0]) or is_konex(c[0]) or not d or d > today or not offer or not opn:
            continue
        cl = num(c[8]) if len(c) > 8 and re.fullmatch(r"[\d,]+", c[8] or "") else None
        listed.append({"no": no, "name": re.sub(r"\((유가|코스닥)\)$", "", c[0]), "d": d, "offer": offer,
                       "r_open": opn / offer - 1, "r_close1": (cl / offer - 1) if cl else None})
    listed.sort(key=lambda x: (x["d"], x["no"]), reverse=True)
    if len([x for x in listed if x["d"] < today]) < 5:
        sys.exit("오늘 이전 상장 실적이 5건 미만입니다. index.html 을 바꾸지 않습니다.")

    H5 = RULES["hot5"]

    def hot_before(d):
        """d 보다 앞선 날 상장한 종목만으로 직전 window 건 평균(연구 패널과 같은 정의, 같은 날 상장 제외)."""
        seg = [x for x in listed if x["d"] < d][:H5["window"]]
        return sum(x["r_open"] for x in seg) / len(seg) if len(seg) >= H5["min_n"] else H5["default"]

    hot5 = hot_before(today)
    recent = []
    for i, x in enumerate(listed[:12]):
        row = {"name": x["name"], "date": f"{x['d'].month:02d}/{x['d'].day:02d}", "offer": x["offer"], "comp": None,
               "lockup": None, "r_open": x["r_open"], "r_close1": x["r_close1"], "score": None}
        c = r1.get(x["no"])
        if c:
            band, comp = nums(c[2]), num(c[5])
            row["comp"], row["lockup"] = comp, num(c[6])
            if comp and len(band) >= 2:
                fake = {"total_shares_offer": None, "amount_mn": num(c[4]), "band_lo": band[0], "band_hi": band[1]}
                row["score"] = sum(score_parts(fake, comp, row["lockup"], x["offer"], hot_before(x["d"])).values())
        recent.append(row)
    closed = [x for x in listed if x["r_close1"] is not None][:10]

    # 대기 종목
    nos = []
    for no, c in sched + [(no, c) for no, c in nw if (pdate(c[1]) or today) >= today]:
        if no not in nos:
            nos.append(no)
    items, fail, failed = [], 0, []
    names = {no: re.sub(r"\((유가|코스닥)\)$", "", c[0]) for no, c in sched + nw if c}
    for no in nos:
        doc = fetch(f"{BASE38}?o=v&no={no}")
        it = parse_detail(no, doc) if doc else None
        if not it or not it["band_hi"] or not it["underwriters"]:
            fail += 1
            failed.append({"no": no, "name": names.get(no), "why": "페이지 없음" if not doc else "상세 해석 실패"})
            log("상세 해석 실패:", no)
            continue
        L, se = pdate(it["listing"]), pdate(it["sub_end"])
        if (L and L < today) or (not L and se and (today - se).days > 30):
            continue
        items.append(finish_item(it, today, hot5))
        if not FIX:
            time.sleep(0.4)
    if not items or fail > len(nos) / 2:
        sys.exit(f"종목 상세를 충분히 받지 못했습니다({fail}/{len(nos)} 실패). index.html 을 바꾸지 않습니다.")
    far = dt.date(2999, 1, 1)
    items.sort(key=lambda it: (pdate(it["listing"]) or far, pdate(it["sub_start"]) or far))

    ev = track_events(items, {x["no"] for x in listed}, today)

    data = dict(base)
    data["gone"] = ev["gone"]
    data["generated"] = today.isoformat()
    data["updated_at"] = now.strftime("%Y-%m-%d %H:%M")
    m = dict(base["market"])
    m.update(kosdaq_last=kq[-1][1], kosdaq_date=kq[-1][0], kosdaq_20d=rq["r20"], kosdaq_5d=kq[-1][1] / kq[-6][1] - 1,
             kosdaq_60=[list(x) for x in kq[-60:]], hot5=hot5, recent_n=len(closed),
             recent_below_offer_close=sum(1 for x in closed if x["r_close1"] < 0),
             regime_kospi=rp["state"], regime_kosdaq=rq["state"], weak_regime=bool(rq["weak"]),
             kosdaq_60d=rq["r60"], regime_note=regime_note(rq), kosdaq_crash=bool(rq["crash"]))
    data["market"], data["recent"], data["items"] = m, recent, items
    preds = seal_predictions(load_preds(), items, {x["no"]: x for x in listed}, ev["gone"], m, today, now)
    data["track_record"] = track_record(preds)
    data["seal_list"] = seal_list(preds)
    data["rules"] = RULES  # 화면 계산도 같은 규칙을 쓴다
    # 조용한 누락 방지: 상세를 못 읽은 종목이 1건이라도 있으면 화면·board.json 에 경고
    data["warnings"] = ([{"kind": "상세 실패", "text": f"종목 {fail}/{len(nos)}건의 상세를 읽지 못해 보드에서 빠졌습니다",
                          "items": failed}] if failed else [])

    with open(os.path.join(ROOT, "template.html"), encoding="utf8") as f:
        tpl = f.read()
    if tpl.count("/*DATA*/") != 1:
        sys.exit("template.html 에 /*DATA*/ 자리가 정확히 하나 있어야 합니다.")
    blob = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    page = "<!doctype html>\n<html lang=\"ko\"><head><meta charset=\"utf-8\">" \
           "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1,viewport-fit=cover\"></head><body>\n" \
           + tpl.replace("/*DATA*/", blob) + "\n</body></html>\n"
    board = write_board_json(data, today)
    # 모든 결과물을 메모리에서 다 만든 뒤 한꺼번에 바꾼다(중간 실패로 일부만 바뀌는 일 방지)
    write_all({
        "index.html": page,
        os.path.join("data", "board.json"): json.dumps(board, ensure_ascii=False, indent=1),
        os.path.join("data", "events.json"): json.dumps(ev, ensure_ascii=False, indent=1),
        os.path.join("data", "predictions.json"): json.dumps(preds, ensure_ascii=False, indent=1, sort_keys=True),
    })
    log(f"완료: 종목 {len(items)}개(상세 실패 {fail}) · 최근 상장 {len(recent)}건 · 코스닥 {kq[-1]} · "
        f"{'약세장' if m['weak_regime'] else '보통장'} 모드 · hot5 {hot5:.3f}")
    for it in items:
        log(f"  {it['name']}: {it['stage']} · 점수 {it['score']} · 청약 {it['sub_start']}~{it['sub_end']} · 상장 {it['listing']}")
    for g in ev["gone"]:
        log(f"  [사라짐] {g['name']}: {g['kind']} {g.get('date') or ''} {g.get('rcp') or ''}")


if __name__ == "__main__":
    main()
