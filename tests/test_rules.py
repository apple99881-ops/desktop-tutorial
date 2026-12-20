"""규칙·결함 수정 단위 시험(저장 페이지에 없는 경우들)."""
import importlib.util
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers as H  # noqa: E402

spec = importlib.util.spec_from_file_location("update", os.path.join(H.ROOT, "scripts", "update.py"))
U = importlib.util.module_from_spec(spec)
spec.loader.exec_module(U)


class Reit(unittest.TestCase):
    def test_detect(self):
        self.assertTrue(U.is_reit("코람코더원리츠"))
        self.assertTrue(U.is_reit("ABC REIT"))
        self.assertFalse(U.is_reit("엠디에스코리아"))

    def test_verdict_pass(self):
        self.assertEqual(U.verdict_of({"reit": True, "score": 9}, 8)[0], "패스")


class Scoring(unittest.TestCase):
    it = {"total_shares_offer": None, "amount_mn": 20000, "band_lo": 10000, "band_hi": 12000}

    def test_thresholds_inclusive(self):
        p = U.score_parts(self.it, 1000, 20, 12000, 0.6)
        self.assertEqual(p, {"확약률": 4, "기관경쟁률": 3, "공모가 위치": 1, "공모규모": 1, "시장분위기": 1})
        p = U.score_parts(self.it, 199.9, 0.99, 9999, 0.19)
        self.assertEqual(p, {"확약률": 0, "기관경쟁률": 0, "공모가 위치": -2, "공모규모": 1, "시장분위기": -1})

    def test_verdict_levels(self):
        mn = U.RULES["subscribe"]["min_score"]
        self.assertEqual(U.verdict_of({"score": mn}, 8)[0], "균등만 청약")
        self.assertEqual(U.verdict_of({"score": mn - 1}, 8)[0], "패스")
        self.assertEqual(U.verdict_of({"score": 8}, 8)[0], "균등+비례 청약")
        self.assertEqual(U.verdict_of({"score": 8}, 9)[0], "균등만 청약")

    def test_retail_model_uses_log1p(self):
        self.assertEqual(U.RC.get("transform"), "log1p")


class RecentTrack(unittest.TestCase):
    def test_unscored_is_not_pass(self):
        data = {"market": {"weak_regime": False, "kosdaq_last": 1, "kosdaq_date": "x", "kosdaq_20d": 0, "regime_kospi": "횡보",
                           "regime_kosdaq": "횡보", "hot5": 0.5, "recent_below_offer_close": 0, "recent_n": 0},
                "items": [], "updated_at": "x",
                "recent": [{"date": "12/01", "name": "가", "score": None, "r_open": 0.5, "r_close1": 0.2},
                           {"date": "12/02", "name": "나", "score": 3, "r_open": -0.1, "r_close1": -0.2}]}
        b = U.write_board_json(data, U.dt.date(2026, 12, 20))
        self.assertEqual([t["결과"] for t in b["최근상장_검증"]], ["미채점", "손실 피함"])
        self.assertEqual(b["검증_요약"]["미채점"], 1)


class PartialFailure(unittest.TestCase):
    def test_one_missing_detail_warns(self):
        """상세 1건을 못 받으면 게시는 하되 경고를 남긴다(조용한 누락 방지)."""
        src = os.path.join(H.FIXTURES, H_CASE)
        fx = tempfile.mkdtemp(prefix="ipo_fx_")
        for f in os.listdir(src):
            if os.path.isfile(os.path.join(src, f)):
                shutil.copy(os.path.join(src, f), fx)
        os.remove(os.path.join(fx, "38_v_2358.html.gz"))
        rc, err, out = H.run_update(H_CASE, fixture_dir=fx)
        self.assertEqual(rc, 0, err)
        w = H.page_data(out)["warnings"]
        self.assertEqual(len(w), 1)
        self.assertEqual([x["no"] for x in w[0]["items"]], ["2358"])
        self.assertTrue(H.read_json(out, "data/board.json")["수집_경고"])


class Wording(unittest.TestCase):
    """정정한 사실 오류·지시형 문구가 되살아나지 않는지."""
    BANNED = ["08:59", "약 150원", "마통을 써도 됩니다", "현금까지만 넣으세요", "이 종목은 패스입니다", "AUC 0.88, 시초가 +50% 예측 AUC 0.92"]

    def test_banned_phrases_absent(self):
        for f in ("template.html", "data/base.json"):
            with open(os.path.join(H.ROOT, f), encoding="utf8") as fh:
                s = fh.read()
            for w in self.BANNED:
                self.assertNotIn(w, s, f"{f} 에 '{w}'")


H_CASE = "20261220"

if __name__ == "__main__":
    unittest.main()
