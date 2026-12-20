"""예측 봉인 시험: 시점 2개 잠금·불변·결과 확정·철회."""
import datetime as dt
import importlib.util
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers as H  # noqa: E402

spec = importlib.util.spec_from_file_location("update", os.path.join(H.ROOT, "scripts", "update.py"))
U = importlib.util.module_from_spec(spec)
spec.loader.exec_module(U)
KST = U.KST
MKT = {"weak_regime": False, "hot5": 0.5}


def item(score=7, **kw):
    it = {"no": "9001", "name": "시험종목", "market": "코스닥", "sub_end": "2026.12.10", "listing": "2026.12.16",
          "stage": "청약 대기", "score": score, "score_parts": {"확약률": score}, "offer": 10000, "inst_comp": 900,
          "lockup": 12, "flags": [], "spac": False, "reit": False}
    it.update(kw)
    return it


def at(d, h=10):
    y, m, dd = map(int, d.split("-"))
    return dt.date(y, m, dd), dt.datetime(y, m, dd, h, 0, tzinfo=KST)


def run(preds, items, today_now, listed=None, gone=None):
    today, now = today_now
    return U.seal_predictions(preds, items, listed or {}, gone or [], MKT, today, now)


class Seal(unittest.TestCase):
    def test_two_stage_lock_and_immutable(self):
        p = {"version": 1, "items": {}}
        run(p, [item(score=5)], at("2026-12-09"))
        run(p, [item(score=7)], at("2026-12-10"))            # 마감일까지는 갱신
        r = p["items"]["9001"]
        self.assertEqual(r["at_sub"]["score"], 7)
        run(p, [item(score=9)], at("2026-12-11"))            # 마감 다음 날: 시점1 잠금, 시점2 시작
        self.assertIn("at_sub", r["locked"])
        self.assertEqual(r["at_sub"]["score"], 7)             # 잠긴 뒤 바뀌지 않음
        self.assertEqual(r["pre_listing"]["score"], 9)
        run(p, [item(score=8)], at("2026-12-16", 8))         # 상장일 09시 전: 시점2 갱신
        self.assertEqual(r["pre_listing"]["score"], 8)
        run(p, [item(score=3)], at("2026-12-16", 9))         # 09시부터 잠금
        self.assertIn("pre_listing", r["locked"])
        self.assertEqual(r["pre_listing"]["score"], 8)
        self.assertFalse(r["pre_listing_missed"])
        self.assertEqual(r["pre_listing"]["verdict"], "균등+비례 청약")
        self.assertTrue(r["at_sub"]["rules_hash"])

    def test_missed_stage(self):
        p = {"version": 1, "items": {}}
        run(p, [item()], at("2026-12-16", 11))               # 처음 본 게 상장일 장중
        r = p["items"]["9001"]
        self.assertTrue(r["at_sub_missed"])
        self.assertTrue(r["pre_listing_missed"])

    def test_result_open_then_final(self):
        p = {"version": 1, "items": {}}
        run(p, [item()], at("2026-12-09"))
        x = {"no": "9001", "d": dt.date(2026, 12, 16), "offer": 10000, "r_open": 0.5, "r_close1": 0.3}
        run(p, [], at("2026-12-16", 11), listed={"9001": x})
        r = p["items"]["9001"]["result"]
        self.assertEqual(r["state"], "open_only")
        self.assertIsNone(r["r_close1"])
        run(p, [], at("2026-12-17", 7), listed={"9001": x})
        r = p["items"]["9001"]["result"]
        self.assertEqual(r["state"], "final")
        self.assertAlmostEqual(r["net_open_1sh"], 10000 * 0.5 - 15000 * 0.0022 - 2000, places=1)
        x2 = dict(x, r_close1=-0.9)                          # 확정 뒤에는 바뀌지 않음
        run(p, [], at("2026-12-18"), listed={"9001": x2})
        self.assertEqual(p["items"]["9001"]["result"]["r_close1"], 0.3)
        t = U.track_record(p)["청약_마감_기준"]
        self.assertEqual(t["확정"], 1)
        self.assertEqual(t["청약_이익"], 1)

    def test_pass_that_lost_counts_as_avoided(self):
        p = {"version": 1, "items": {}}
        run(p, [item(score=2)], at("2026-12-09"))
        x = {"no": "9001", "d": dt.date(2026, 12, 16), "offer": 10000, "r_open": -0.1, "r_close1": -0.2}
        run(p, [], at("2026-12-17"), listed={"9001": x})
        self.assertEqual(U.track_record(p)["청약_마감_기준"]["패스_손실피함"], 1)

    def test_stage_blocks_differ(self):
        # 청약 마감 땐 패스였는데 상장 직전엔 청약 판단: 성적표는 시점별로 따로 센다
        p = {"version": 1, "items": {}}
        run(p, [item(score=4)], at("2026-12-10"))
        run(p, [item(score=7)], at("2026-12-15"))
        x = {"no": "9001", "d": dt.date(2026, 12, 16), "offer": 10000, "r_open": -0.2, "r_close1": -0.3}
        run(p, [], at("2026-12-17"), listed={"9001": x})
        t = U.track_record(p)
        self.assertEqual(t["청약_마감_기준"]["패스_손실피함"], 1)
        self.assertEqual(t["상장_직전_기준"]["청약_손실"], 1)

    def test_signal_levels(self):
        b = lambda win, loss: {"청약_이익": win, "청약_손실": loss}
        self.assertEqual(U.track_signal(b(10, 3))["단계"], "표본 부족")
        self.assertEqual(U.track_signal(b(17, 3))["단계"], "정상")      # 20건 15% = 경계, 초과 아님
        self.assertEqual(U.track_signal(b(16, 4))["단계"], "주의")      # 20% > 15%
        self.assertEqual(U.track_signal(b(26, 4))["단계"], "재검토")    # 30건 13.3% > 10%
        self.assertEqual(U.track_signal(b(27, 3))["단계"], "정상")      # 30건 10% = 경계

    def test_late_first_seal_counts_as_missed(self):
        p = {"version": 1, "items": {}}
        run(p, [item()], at("2026-12-15"))                   # 청약 마감 뒤 처음 봄
        x = {"no": "9001", "d": dt.date(2026, 12, 16), "offer": 10000, "r_open": 0.5, "r_close1": 0.3}
        run(p, [], at("2026-12-17"), listed={"9001": x})
        self.assertEqual(U.track_record(p)["청약_마감_기준"]["봉인_놓침"], 1)

    def test_spac_reit_konex_excluded(self):
        p = {"version": 1, "items": {}}
        run(p, [item(spac=True), dict(item(reit=True), no="9002"), dict(item(konex=True), no="9003")], at("2026-12-09"))
        self.assertEqual({r["status"] for r in p["items"].values()}, {"excluded"})
        self.assertEqual(U.track_record(p)["봉인_제외"], 3)
        self.assertEqual(U.seal_list(p), [])

    def test_totals_and_list(self):
        p = {"version": 1, "items": {}}
        run(p, [item(score=7)], at("2026-12-09"))
        x = {"no": "9001", "d": dt.date(2026, 12, 16), "offer": 10000, "r_open": 0.5, "r_close1": 0.3}
        run(p, [], at("2026-12-17"), listed={"9001": x})
        t = U.track_record(p)
        b = t["청약_마감_기준"]
        self.assertAlmostEqual(b["청약_손익합_1주"], 10000 * 0.5 - 15000 * 0.0022 - 2000, places=0)
        self.assertEqual(b["청약_최악_1주"], b["청약_손익합_1주"])
        self.assertEqual(t["점검"]["다음_점검_청약_n"], 30)
        row = U.seal_list(p)[0]
        self.assertEqual((row["at_sub"], row["state"], row["listing"]), ("균등만 청약", "final", "2026-12-16"))

    def test_withdrawn(self):
        p = {"version": 1, "items": {}}
        run(p, [item()], at("2026-12-09"))
        run(p, [], at("2026-12-10"), gone=[{"no": "9001", "kind": "철회", "date": "2026.12.10", "rcp": "1"}])
        self.assertEqual(p["items"]["9001"]["status"], "withdrawn")

    def test_full_run_writes_predictions(self):
        rc, err, out = H.run_update("20261220")
        self.assertEqual(rc, 0, err)
        p = H.read_json(out, "data/predictions.json")
        self.assertGreater(len(p["items"]), 0)
        # 다시 돌려도(같은 날) 기존 기록이 유지되고 깨지지 않는다
        rc, err, _ = H.run_update("20261220", out=out)
        self.assertEqual(rc, 0, err)
        self.assertEqual(H.read_json(out, "data/predictions.json"), p)


if __name__ == "__main__":
    unittest.main()
