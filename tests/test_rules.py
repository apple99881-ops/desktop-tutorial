"""규칙·결함 수정 단위 시험(저장 페이지에 없는 경우들)."""
import importlib.util
import json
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


class Konex(unittest.TestCase):
    def test_konex_detection(self):
        self.assertTrue(U.is_konex("가나다(코넥스)"))
        self.assertTrue(U.is_konex("가나다", "코넥스"))
        self.assertFalse(U.is_konex("가나다", "코스닥"))       # 코넥스→코스닥 이전상장은 일반 종목

    def test_konex_is_pass_not_scored(self):
        v, why = U.verdict_of({"konex": True, "score": 9}, 8)
        self.assertEqual(v, "패스")
        self.assertIn("코넥스", why)


class Hot5None(unittest.TestCase):
    def test_none_hot5_scores_zero(self):
        it = {"total_shares_offer": None, "amount_mn": 50000, "band_lo": 10000, "band_hi": 12000}
        self.assertEqual(U.score_parts(it, 900, 12, 12000, None)["시장분위기"], 0)


class Regime(unittest.TestCase):
    """약세 기준(rules.json regime, T003 D2)."""

    def series(self, path):
        return [(i, v) for i, v in enumerate(path)]

    def test_weak_below_ma_and_negative_momentum(self):
        # 200일 1000 → 마지막 60일 동안 900까지 천천히 하락: 120일선 아래·60일<0, 20일 낙폭은 작음
        path = [1000.0] * 200 + [1000 - i * 100 / 60 for i in range(1, 61)]
        r = U.regime_of(self.series(path))
        self.assertEqual(r["state"], "약세장")
        self.assertFalse(r["crash"])
        self.assertTrue(r["weak"])

    def test_crash_alone_is_weak(self):
        # 오래 오르다 마지막 20일 −11%: 120일선 위(강세장)라도 급락이면 약세 모드
        path = [500 + i * 3.0 for i in range(240)]
        top = path[-1]
        path += [top * (1 - 0.11 * i / 20) for i in range(1, 21)]
        r = U.regime_of(self.series(path))
        self.assertTrue(r["crash"])
        self.assertTrue(r["weak"])

    def test_threshold_from_rules(self):
        path = [500 + i * 3.0 for i in range(240)]
        top = path[-1]
        path += [top * (1 - 0.09 * i / 20) for i in range(1, 21)]
        self.assertFalse(U.regime_of(self.series(path))["crash"])          # −9%는 −10% 기준에서 급락 아님
        g = dict(U.RULES["regime"], crash_le=-0.08)
        self.assertTrue(U.regime_of(self.series(path), g)["crash"])        # 기준을 바꾸면 결과가 따라감


class BaseStats(unittest.TestCase):
    """base.json 통계가 지금 규칙(약세 기준)으로 만들어졌는지(ipo/export_base.py, T003 D)."""

    def test_stats_follow_rules(self):
        with open(os.path.join(H.ROOT, "data", "base.json"), encoding="utf8") as f:
            base = json.load(f)
        meta = base.get("stats_meta") or {}
        regime = dict(U.RULES["regime"])
        self.assertEqual(meta.get("rules_regime"), regime, "rules.json regime 을 바꿨으면 ipo/export_base.py 로 base.json 을 다시 만드세요")
        self.assertNotIn("retail_coef", base.get("model", {}))     # 경쟁률 계수는 rules.json 한 곳
        self.assertEqual([r["bucket"] for r in base["score_tbl"]], ["9+", "8", "6-7", "5", "≤4"])


class Wording(unittest.TestCase):
    """정정한 사실 오류·지시형 문구가 되살아나지 않는지."""
    BANNED = ["분봉 277건", "현행 제도 257건", "08:59", "약 150원", "고점에서", "trail_normal", "trail_weak", "절반은 동시호가", "아래로 시작한 적이 없습니다", "20일 −8% 이하 구간", "B.regime.crash", "마통을 써도 됩니다", "현금까지만 넣으세요", "이 종목은 패스입니다", "AUC 0.88, 시초가 +50% 예측 AUC 0.92"]

    def test_banned_phrases_absent(self):
        for f in ("template.html", "data/base.json"):
            with open(os.path.join(H.ROOT, f), encoding="utf8") as fh:
                s = fh.read()
            for w in self.BANNED:
                self.assertNotIn(w, s, f"{f} 에 '{w}'")


H_CASE = "20261220"

if __name__ == "__main__":
    unittest.main()
