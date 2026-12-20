"""공모주 보드 텔레그램 알림 (T005). 파이썬 표준 라이브러리만 쓴다.

GitHub Actions 에서 보드 저장이 끝난 뒤 따로 돈다(실패해도 보드 갱신에 영향 없음).
읽는 것: data/board.json · data/predictions.json · data/events.json
쓰는 것: data/notify_state.json (보낸 알림 키·시각, 90일 보관)

환경 변수
  TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID  저장소 비밀값. 없으면 아무것도 하지 않고 끝낸다
  IPO_OUT_DIR                           읽고 쓸 폴더(기본: 저장소)
  IPO_NOW="2026-12-21 07:17"            시각 고정(시험용)
인자
  --failure   보드 갱신(update.py)이 실패했을 때. 하루 3회(07·12·18시 창)까지 알린다

알림 설정은 rules.json 에 두지 않는다(봉인 기록의 규칙 해시를 흔들지 않게, T005 GQ1).
문구는 규칙 결과를 알리는 표현만 쓰고 개인 자금·계좌 정보는 넣지 않는다.
"""
import datetime as dt
import json
import os
import sys
import urllib.parse
import urllib.request

KST = dt.timezone(dt.timedelta(hours=9))
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.environ.get("IPO_OUT_DIR") or ROOT
STATE = "data/notify_state.json"

TAKE = ("균등만 청약", "균등+비례 청약")
SUB_WINDOW = ((7, 0), (15, 40))      # 청약 시작·마감 알림 (마감 16시 전)
SELL_EVE_FROM = (18, 0)               # 상장 전 영업일 18시 뒤
SELL_DAY_WINDOW = ((6, 0), (9, 25))   # 상장일 아침(동시호가 08:30~09:00 전후)
EVENT_DAYS = 3                        # 철회·일정 변경은 최근 3일 것만
WARN_STREAK = 3                       # 수집 경고가 3번 연속이면 알림
KEEP_DAYS = 90
TAG = "[공모주 보드]"


# ---------------------------------------------------------------- 도우미
def pdate(s):
    try:
        return dt.datetime.strptime(str(s)[:10].replace("-", "."), "%Y.%m.%d").date()
    except (TypeError, ValueError):
        return None


def in_window(now, w):
    (h1, m1), (h2, m2) = w
    return (h1, m1) <= (now.hour, now.minute) <= (h2, m2)


def next_bday(d):
    d += dt.timedelta(days=1)
    while d.weekday() >= 5:
        d += dt.timedelta(days=1)
    return d


def mask(text, token):
    """오류 문구에 토큰이 섞여 나가지 않게 가린다."""
    text = str(text)
    return text.replace(token, "bot***") if token else text


def load(rel, default):
    try:
        with open(os.path.join(OUT, rel), encoding="utf8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def telegram_sender(token, chat_id):
    def send(text):
        body = urllib.parse.urlencode({"chat_id": chat_id, "text": text, "disable_web_page_preview": "true"}).encode()
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=body)
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r).get("ok") is True
    return send


# ---------------------------------------------------------------- 알림 고르기
def took(verdict):
    return verdict in TAKE


def sell_basis(no, name, preds, current):
    """매도 알림 대상 판정: 청약 마감 때 잠근 판단 → 상장 직전 → 지금 판정 순(T005 G7)."""
    rec = preds.get("items", {}).get(no) if no else None
    if rec is None:
        rec = next((r for r in preds.get("items", {}).values() if r.get("name") == name), None)
    for st, lab in (("at_sub", "청약 마감 때 판단"), ("pre_listing", "상장 직전 판단")):
        v = ((rec or {}).get(st) or {}).get("verdict")
        if v:
            return v, lab
    return current, "지금 판정"


def pick(board, preds, events, state, now, first_run):
    """보낼 (키, 문구) 목록. 이미 보낸 키는 빼고, 상태(연속 경고·신호 단계)는 state 에 바로 반영한다."""
    today, out = now.date(), []
    sent = state.setdefault("sent", {})

    def add(key, text):
        if key not in sent:
            out.append((key, text))

    for it in board.get("종목", []):
        no, name, v = it.get("번호"), it.get("종목"), it.get("결론")
        sub = it.get("청약") or [None, None]
        s0, s1, L = pdate(sub[0]), pdate(sub[1]), pdate(it.get("상장"))
        score = f", {it['점수']}점" if it.get("점수") is not None else ""
        if took(v) and in_window(now, SUB_WINDOW):
            if s1 == today:
                add(f"sub_end:{no or name}:{today}", f"{TAG} 오늘 청약 마감 · {name}({it.get('시장') or ''})\n규칙 결과: {v}{score}\n마감은 16시 전입니다.")
            elif s0 == today:
                add(f"sub_start:{no or name}:{today}", f"{TAG} 오늘 청약 시작 · {name}({it.get('시장') or ''})\n규칙 결과: {v}{score}\n마감일 {s1:%m/%d}." if s1 else f"{TAG} 오늘 청약 시작 · {name}\n규칙 결과: {v}{score}")
        if L is None:
            continue
        basis, lab = sell_basis(no, name, preds, v)
        if not took(basis):
            continue
        if L == next_bday(today) and (now.hour, now.minute) >= SELL_EVE_FROM:
            add(f"sell_eve:{no or name}:{L}", f"{TAG} 다음 영업일({L:%m/%d}) 상장 · {name}\n{lab}: {basis}\n규칙: 받은 주식은 장전 동시호가(08:30~09:00)에 전량 매도 대상입니다.")
        if L == today and in_window(now, SELL_DAY_WINDOW):
            add(f"sell_day:{no or name}:{L}", f"{TAG} 오늘 상장 · {name}\n{lab}: {basis}\n규칙: 장전 동시호가(08:30~09:00) 전량, 미체결분은 09:30 전 정리.")

    # 철회·일정 변경 (첫 실행은 이미 있던 것을 보낸 것으로 친다)
    since_min = today - dt.timedelta(days=EVENT_DAYS)
    for g in events.get("gone", []):
        key = f"gone:{g.get('no')}:{g.get('date')}"
        if first_run:
            sent.setdefault(key, "init")
        elif (pdate(g.get("since")) or today) >= since_min:
            add(key, f"{TAG} {g.get('kind') or '철회'} · {g.get('name')} (공시 {g.get('date')}). 보드 일정에서 빠졌습니다.")
    for c in events.get("changes", []):
        key = f"change:{c.get('no')}:{c.get('what')}:{c.get('to')}"
        if first_run:
            sent.setdefault(key, "init")
        elif (pdate(c.get("since")) or today) >= since_min:
            add(key, f"{TAG} 일정 변경 · {c.get('name')} {c.get('what')}: {c.get('from')} → {c.get('to')}")

    # 실패 신호 단계 변화
    sig = (board.get("봉인_성적표") or {}).get("실패_신호") or {}
    stage, prev = sig.get("단계"), state.get("last_signal_stage")
    if stage and prev != stage:
        if not first_run and prev is not None and (stage in ("주의", "재검토") or prev in ("주의", "재검토")):
            rate = sig.get("손실률")
            out.append((f"signal:{stage}:{now:%Y-%m-%d %H}",
                        f"{TAG} 실전 성적표 실패 신호: {prev} → {stage}\n청약 {sig.get('청약_n')}건 중 손실 {rate:.1%}" if rate is not None
                        else f"{TAG} 실전 성적표 실패 신호: {prev} → {stage}"))
        state["last_signal_stage"] = stage

    # 수집 경고 연속
    warns = board.get("수집_경고") or []
    state["warn_streak"] = state.get("warn_streak", 0) + 1 if warns else 0
    if state["warn_streak"] == WARN_STREAK:
        out.append((f"warn:{now:%Y-%m-%d %H}", f"{TAG} 수집 경고가 {WARN_STREAK}번 연속입니다.\n" + "\n".join(f"- {w.get('text', w)}" for w in warns[:3])))
    return out


def failure_msg(now):
    slot = 0 if now.hour < 12 else 1 if now.hour < 18 else 2
    return f"fail:{now:%Y-%m-%d}:{slot}", f"{TAG} 보드 갱신이 실패했습니다({now:%m/%d %H:%M}). 화면은 이전 갱신 그대로입니다. Actions 기록을 확인하세요."


# ---------------------------------------------------------------- 실행
def run(now, sender, failure=False):
    """보낸 개수를 돌려준다. sender(text)->bool 은 시험에서 바꿔 끼운다."""
    path = os.path.join(OUT, STATE)
    first_run = not os.path.exists(path)
    state = load(STATE, {"version": 1, "sent": {}})
    if failure:
        todo = [failure_msg(now)]
        todo = [t for t in todo if t[0] not in state["sent"]]
    else:
        todo = pick(load("data/board.json", {}), load("data/predictions.json", {}), load("data/events.json", {}),
                    state, now, first_run)
    n = 0
    for key, text in todo:
        try:
            ok = sender(text)
        except Exception as e:   # 하나가 실패해도 나머지는 보낸다
            print(f"알림 실패 {key}: {type(e).__name__}", file=sys.stderr)
            ok = False
        if ok:
            state["sent"][key] = now.strftime("%Y-%m-%d %H:%M")
            n += 1
    cut = (now - dt.timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    state["sent"] = {k: v for k, v in sorted(state["sent"].items()) if v == "init" or v >= cut}
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf8", newline="\n") as f:
        json.dump(state, f, ensure_ascii=False, indent=1, sort_keys=True)
        f.write("\n")
    os.replace(tmp, path)
    return n


def main():
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip(), os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        print("텔레그램 비밀값이 없어 알림을 건너뜁니다.")
        return 0
    now = dt.datetime.strptime(os.environ["IPO_NOW"], "%Y-%m-%d %H:%M").replace(tzinfo=KST) if os.environ.get("IPO_NOW") \
        else dt.datetime.now(KST)
    try:
        n = run(now, telegram_sender(token, chat), failure="--failure" in sys.argv[1:])
        print(f"알림 {n}건 보냄")
    except Exception as e:   # 알림은 보드 갱신을 막지 않는다
        print(f"알림 단계 오류: {mask(e, token)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
