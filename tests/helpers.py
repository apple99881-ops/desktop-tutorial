"""시험 도우미: 저장해 둔 페이지(fixtures)로 update.py 를 격리된 폴더에서 돌린다."""
import gzip
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
FIXTURES = os.path.join(HERE, "fixtures")
GOLDEN = os.path.join(HERE, "golden")


def meta(name):
    with open(os.path.join(FIXTURES, name, "meta.json"), encoding="utf8") as f:
        return json.load(f)


def seed_out(name, out):
    """이전 보드·기록(prev/)을 결과 폴더에 깔아 둔다."""
    os.makedirs(os.path.join(out, "data"), exist_ok=True)
    prev = os.path.join(FIXTURES, name, "prev")
    if os.path.exists(os.path.join(prev, "index.html.gz")):
        with gzip.open(os.path.join(prev, "index.html.gz"), "rb") as f, open(os.path.join(out, "index.html"), "wb") as g:
            g.write(f.read())
    if os.path.exists(os.path.join(prev, "events.json")):
        shutil.copy(os.path.join(prev, "events.json"), os.path.join(out, "data", "events.json"))


def run_update(name, out=None, fixture_dir=None, extra_env=None):
    """update.py 를 따로 띄워 실행한다. 반환: (returncode, stderr, out 폴더)"""
    m = meta(name)
    if out is None:
        out = tempfile.mkdtemp(prefix="ipo_out_")
        seed_out(name, out)
    env = dict(os.environ, IPO_FIXTURE_DIR=fixture_dir or os.path.join(FIXTURES, name), IPO_TODAY=m["today"],
               IPO_NOW=m["now"], IPO_OUT_DIR=out, PYTHONIOENCODING="utf-8")
    env.pop("IPO_RECORD_DIR", None)
    env.update(extra_env or {})
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "update.py")], env=env,
                       capture_output=True, timeout=300)
    return r.returncode, r.stderr.decode("utf-8", "replace"), out


def page_data(out):
    """index.html 안의 데이터 묶음(JSON)을 꺼낸다."""
    with open(os.path.join(out, "index.html"), encoding="utf8") as f:
        s = f.read()
    m = re.search(r'<script id="data" type="application/json">(.*?)</script>', s, re.S)
    return json.loads(m.group(1).replace("<\\/", "</"))


def read_json(out, rel):
    with open(os.path.join(out, rel), encoding="utf8") as f:
        return json.load(f)
