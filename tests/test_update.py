"""update.py 시험. 실행: python -m unittest discover -s tests"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import helpers as H  # noqa: E402

CASE = "20261220"
UPDATE_GOLDEN = os.environ.get("UPDATE_GOLDEN") == "1"  # 기준 결과를 의도적으로 바꿀 때만 1


def golden_path(*p):
    return os.path.join(H.GOLDEN, CASE, *p)


class FullRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rc, cls.err, cls.out = H.run_update(CASE)

    def test_runs_ok(self):
        self.assertEqual(self.rc, 0, self.err)

    def test_matches_golden(self):
        """같은 페이지·같은 날짜면 결과가 기준(golden)과 똑같아야 한다."""
        got = {"data.json": H.page_data(self.out), "board.json": H.read_json(self.out, "data/board.json"),
               "events.json": H.read_json(self.out, "data/events.json"),
               "predictions.json": H.read_json(self.out, "data/predictions.json")}
        if UPDATE_GOLDEN:
            os.makedirs(golden_path(), exist_ok=True)
            for k, v in got.items():
                with open(golden_path(k), "w", encoding="utf8", newline="\n") as f:
                    json.dump(v, f, ensure_ascii=False, indent=1, sort_keys=True)
            self.skipTest("기준 결과를 새로 썼습니다")
        for k, v in got.items():
            with open(golden_path(k), encoding="utf8") as f:
                want = json.load(f)
            self.assertEqual(json.loads(json.dumps(v)), want, f"{k} 가 기준과 다릅니다")

    def test_items_have_required_fields(self):
        items = H.page_data(self.out)["items"]
        self.assertGreater(len(items), 0)
        for it in items:
            for k in ("no", "name", "band_hi", "underwriters", "stage"):
                self.assertTrue(it.get(k), f"{it.get('name')} 에 {k} 없음")

    def test_scored_items_consistent(self):
        """점수는 점수 내역의 합이다."""
        for it in H.page_data(self.out)["items"]:
            if it.get("score") is not None:
                self.assertEqual(it["score"], sum(it["score_parts"].values()), it["name"])


class ScreenCalc(unittest.TestCase):
    """화면(JS) 계산이 파이썬과 같은지. CI 에서는 node 가 반드시 있어야 한다."""

    def test_js_matches_python(self):
        node = shutil.which("node")
        if not node:
            if os.environ.get("CI"):
                self.fail("CI 에 node 가 없습니다")
            self.skipTest("node 없음")
        rc, err, out = H.run_update(CASE)
        self.assertEqual(rc, 0, err)
        r = subprocess.run([node, os.path.join(H.HERE, "calc_check.js"), out], capture_output=True, timeout=60)
        msg = r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")
        self.assertEqual(r.returncode, 0, msg)
        self.assertGreater(json.loads(r.stdout.decode("utf-8"))["checked_items"], 0, msg)


class Isolation(unittest.TestCase):
    def test_repo_files_untouched(self):
        """시험 실행은 저장소의 index.html·data 파일을 건드리지 않는다."""
        files = [os.path.join(H.ROOT, p) for p in ("index.html", "data/events.json", "data/board.json", "data/predictions.json")]
        before = {p: os.path.getmtime(p) if os.path.exists(p) else None for p in files}
        rc, err, _ = H.run_update(CASE)
        self.assertEqual(rc, 0, err)
        self.assertEqual(before, {p: os.path.getmtime(p) if os.path.exists(p) else None for p in files})


class Failures(unittest.TestCase):
    def test_missing_details_keeps_previous_outputs(self):
        """상세 페이지를 절반 넘게 못 받으면 실패로 끝나고 이전 결과를 그대로 둔다."""
        fx = tempfile.mkdtemp(prefix="ipo_fx_")
        src = os.path.join(H.FIXTURES, CASE)
        for f in os.listdir(src):
            if os.path.isfile(os.path.join(src, f)) and not f.startswith("38_v_"):
                shutil.copy(os.path.join(src, f), fx)
        shutil.copy(os.path.join(src, "meta.json"), fx)
        out = tempfile.mkdtemp(prefix="ipo_out_")
        H.seed_out(CASE, out)
        before = open(os.path.join(out, "index.html"), "rb").read()
        ev_before = open(os.path.join(out, "data", "events.json"), "rb").read()
        rc, err, _ = H.run_update(CASE, out=out, fixture_dir=fx)
        self.assertNotEqual(rc, 0)
        self.assertEqual(before, open(os.path.join(out, "index.html"), "rb").read())
        self.assertEqual(ev_before, open(os.path.join(out, "data", "events.json"), "rb").read())
        self.assertFalse(os.path.exists(os.path.join(out, "data", "board.json")))

    def test_no_index_data_exits(self):
        fx = tempfile.mkdtemp(prefix="ipo_fx_")
        shutil.copy(os.path.join(H.FIXTURES, CASE, "meta.json"), fx)
        rc, err, _ = H.run_update(CASE, fixture_dir=fx)
        self.assertNotEqual(rc, 0)
        self.assertIn("지수", err)


if __name__ == "__main__":
    unittest.main()
