"""텔레그램 알림(scripts/notify.py) 시험. 실제로는 아무것도 보내지 않는다(urlopen 을 막아 둠)."""
import datetime as dt
import importlib
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.request
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
KST = dt.timezone(dt.timedelta(hours=9))


def at(s):
    return dt.datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=KST)


def stock(**kw):
    it = {"종목": "가나다", "번호": "9001", "시장": "코스닥", "결론": "균등만 청약", "점수": 7,
          "청약": ["2026.12.21", "2026.12.22"], "상장": "2026.12.30"}
    it.update(kw)
    return it


class Notify(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.dir, "data"))
        self.env = mock.patch.dict(os.environ, {"IPO_OUT_DIR": self.dir})
        self.env.start()
        self.block = mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("시험에서 실제 전송 금지"))
        self.block.start()
        import notify
        self.N = importlib.reload(notify)
        self.msgs = []
        self.write(board={"종목": []}, preds={"items": {}}, events={})
        self.write_state({"version": 1, "sent": {}, "last_signal_stage": "표본 부족"})

    def tearDown(self):
        self.block.stop()
        self.env.stop()
        shutil.rmtree(self.dir, ignore_errors=True)

    def write(self, board=None, preds=None, events=None):
        for name, v in (("board", board), ("predictions", preds), ("events", events)):
            if v is not None:
                with open(os.path.join(self.dir, "data", f"{name}.json"), "w", encoding="utf8") as f:
                    json.dump(v, f, ensure_ascii=False)

    def write_state(self, s):
        with open(os.path.join(self.dir, "data", "notify_state.json"), "w", encoding="utf8") as f:
            json.dump(s, f)

    def state(self):
        with open(os.path.join(self.dir, "data", "notify_state.json"), encoding="utf8") as f:
            return json.load(f)

    def run_at(self, s, failure=False, ok=True):
        self.msgs.clear()
        return self.N.run(at(s), lambda t: self.msgs.append(t) or ok, failure=failure)

    def test_subscription_window_and_dedupe(self):
        self.write(board={"종목": [stock()]})
        self.assertEqual(self.run_at("2026-12-21 06:17"), 0)      # 07시 전
        self.assertEqual(self.run_at("2026-12-21 07:17"), 1)
        self.assertIn("청약 시작", self.msgs[0])
        self.assertEqual(self.run_at("2026-12-21 08:17"), 0)      # 같은 날 다시 안 보냄
        self.assertEqual(self.run_at("2026-12-22 15:17"), 1)
        self.assertIn("청약 마감", self.msgs[0])
        self.assertEqual(self.run_at("2026-12-22 15:45"), 0)      # 15:40 뒤

    def test_pass_not_alerted(self):
        self.write(board={"종목": [stock(결론="패스")]})
        self.assertEqual(self.run_at("2026-12-21 07:17"), 0)

    def test_sell_uses_locked_at_sub_verdict(self):
        # 지금은 패스로 내려갔어도 청약 마감 때 청약이었다면 매도 알림(T005 G7)
        self.write(board={"종목": [stock(결론="패스", 청약=["2026.12.10", "2026.12.11"], 상장="2026.12.21")]},
                   preds={"items": {"9001": {"name": "가나다", "at_sub": {"verdict": "균등만 청약"}}}})
        self.assertEqual(self.run_at("2026-12-18 17:17"), 0)      # 금요일 18시 전
        self.assertEqual(self.run_at("2026-12-18 18:17"), 1)      # 월요일 상장의 전 영업일
        self.assertIn("청약 마감 때 판단", self.msgs[0])
        self.assertEqual(self.run_at("2026-12-21 06:17"), 1)
        self.assertIn("동시호가", self.msgs[0])
        self.assertEqual(self.run_at("2026-12-21 09:30"), 0)

    def test_sell_skipped_when_locked_pass(self):
        self.write(board={"종목": [stock(결론="균등만 청약", 청약=["2026.12.10", "2026.12.11"], 상장="2026.12.21")]},
                   preds={"items": {"9001": {"name": "가나다", "at_sub": {"verdict": "패스"}}}})
        self.assertEqual(self.run_at("2026-12-21 07:17"), 0)

    def test_failed_send_retried(self):
        self.write(board={"종목": [stock()]})
        self.assertEqual(self.run_at("2026-12-21 07:17", ok=False), 0)
        self.assertEqual(self.run_at("2026-12-21 08:17"), 1)

    def test_events_first_run_silent_then_new(self):
        os.remove(os.path.join(self.dir, "data", "notify_state.json"))
        ev = {"gone": [{"no": "1", "name": "가", "kind": "철회", "date": "2026.12.07", "since": "2026-12-07"}], "changes": []}
        self.write(events=ev)
        self.assertEqual(self.run_at("2026-12-08 07:17"), 0)
        ev["changes"].append({"no": "2", "name": "나", "what": "청약일", "from": "2026.12.17", "to": "2027.01.26", "since": "2026-12-08"})
        self.write(events=ev)
        self.assertEqual(self.run_at("2026-12-08 08:17"), 1)
        self.assertIn("일정 변경", self.msgs[0])

    def test_signal_change(self):
        b = {"종목": [], "봉인_성적표": {"실패_신호": {"단계": "정상", "청약_n": 20, "손실률": 0.05}}}
        self.write(board=b)
        self.assertEqual(self.run_at("2026-12-21 10:17"), 0)      # 표본 부족 → 정상은 알리지 않음
        b["봉인_성적표"]["실패_신호"].update(단계="주의", 손실률=0.2)
        self.write(board=b)
        self.assertEqual(self.run_at("2026-12-21 11:17"), 1)
        self.assertIn("정상 → 주의", self.msgs[0])
        self.assertEqual(self.run_at("2026-12-21 12:17"), 0)

    def test_warning_streak(self):
        self.write(board={"종목": [], "수집_경고": [{"text": "상세 실패"}]})
        got = [self.run_at(f"2026-12-21 {h:02d}:17") for h in (7, 8, 9, 10)]
        self.assertEqual(got, [0, 0, 1, 0])
        self.write(board={"종목": []})
        self.run_at("2026-12-21 11:17")
        self.assertEqual(self.state()["warn_streak"], 0)

    def test_failure_three_slots(self):
        got = [self.run_at(f"2026-12-21 {h:02d}:17", failure=True) for h in (7, 8, 13, 14, 19, 20)]
        self.assertEqual(got, [1, 0, 1, 0, 1, 0])

    def test_no_secret_skips(self):
        with mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": "", "TELEGRAM_CHAT_ID": ""}):
            self.assertEqual(self.N.main(), 0)

    def test_mask_and_wording(self):
        self.assertEqual(self.N.mask("https://api.telegram.org/bot123:ABC/x", "123:ABC"), "https://api.telegram.org/botbot***/x")
        self.write(board={"종목": [stock()]})
        self.run_at("2026-12-21 07:17")
        for bad in ("청약하세요", "매도하세요", "사세요", "파세요"):
            self.assertNotIn(bad, self.msgs[0])

    def test_old_keys_pruned(self):
        self.write_state({"version": 1, "sent": {"x": "2026-01-01 07:17", "y": "2026-12-01 07:17"}, "last_signal_stage": "표본 부족"})
        self.run_at("2026-12-21 07:17")
        self.assertEqual(set(self.state()["sent"]), {"y"})


if __name__ == "__main__":
    unittest.main()
