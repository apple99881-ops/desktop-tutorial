#!/usr/bin/env python3
"""공모주 토론 준비 — AI토론방(debate 스킬)에 '공모주' 프로필을 등록하고 토론 T00x 를 만든 뒤 brief.md 를 채운다.
PC에서 '공모주_토론_시작.cmd' 로 실행한다. 파이썬 표준 라이브러리만 사용.
"""
import json, os, re, subprocess, sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
HERE = Path(__file__).resolve().parent          # 저장소\ai토론
ROOT = HERE.parent                              # 공모주 저장소 폴더
TOPIC = "공모주 당일매도 보드 전체 검토와 개선 방향"
DATA = Path(os.environ.get("DEBATE_DATA") or Path.home() / ".claude" / "debate-data")


def find_debate():
    home = Path.home()
    cands = [os.environ.get("DEBATE_PY"), home / ".claude/skills/debate/debate.py"]
    for desk in (home / "Desktop", home / "OneDrive/Desktop", home / "OneDrive/바탕 화면", home / "바탕 화면"):
        cands.append(desk / "AI토론방/debate/debate.py")
    for c in cands:
        if c and Path(c).exists():
            return Path(c)
    return None


def main():
    dpy = find_debate()
    if not dpy:
        sys.exit("debate.py 를 찾지 못했습니다. 바탕화면 AI토론방의 '4_다른 PC에 설치.cmd' 를 먼저 실행하세요.")

    # 1) 프로필 등록(루트는 이 저장소 폴더)
    pf = json.loads((HERE / "공모주.json").read_text(encoding="utf-8"))
    pf["root"] = str(ROOT)
    (DATA / "profiles").mkdir(parents=True, exist_ok=True)
    (DATA / "profiles" / "공모주.json").write_text(json.dumps(pf, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"프로필 등록: {DATA / 'profiles' / '공모주.json'}  (프로젝트 폴더 {ROOT})")

    # 2) 같은 주제 토론이 이미 있으면 새로 만들지 않음
    base = ROOT / pf.get("debate_dir", "토론")
    slug = re.sub(r"[^0-9A-Za-z가-힣]+", "_", TOPIC).strip("_")[:30]
    old = sorted(base.glob(f"T[0-9][0-9][0-9]_{slug}")) if base.exists() else []
    if old:
        d = old[-1]
        (DATA / "current.txt").write_text(str(d), encoding="utf-8")
        print(f"이미 있는 토론을 이어서 씁니다: {d}")
    else:
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        r = subprocess.run([sys.executable, str(dpy), "new", TOPIC, "--profile", "공모주", "--mode", "설계", "--level", "L2"],
                           cwd=str(ROOT), env=env)
        if r.returncode:
            sys.exit("토론 만들기 실패 — 위 메시지를 확인하세요.")
        d = Path((DATA / "current.txt").read_text(encoding="utf-8").strip())

        # 3) brief.md 채우기
        tid = d.name.split("_", 1)[0]
        brief = (HERE / "brief.md").read_text(encoding="utf-8").replace("{TID}", tid)
        (d / "brief.md").write_text(brief, encoding="utf-8")
        print(f"brief.md 작성: {d / 'brief.md'}")

    print("\n준비 끝. 다음 순서:")
    print("  1) 바탕화면 AI토론방의 '1_토론방 열기.cmd' → 토론방에서 이 토론이 보입니다")
    print("  2) 이 저장소 폴더에서 클로드 코드에 '토론 이어서 해줘' 라고 말하면 전체 읽기 → 토론이 시작됩니다")


if __name__ == "__main__":
    main()
