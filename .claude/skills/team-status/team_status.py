"""팀 현황 보기: 열린 PR · 진행 중 Issue · 내 작업과 겹치는 파일 · 실제 git 충돌.

읽기만 한다 (fetch 말고는 저장소를 바꾸지 않음). 표준 라이브러리만 씀 → 아무 python 으로 실행.

    python .claude/skills/team-status/team_status.py
    python .claude/skills/team-status/team_status.py --files app/hw/camera.py config/devices.yaml

--files: 아직 안 고쳤지만 고칠 예정인 파일 (task-start 에서 Issue 명세 ③을 넘김).
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

STALE_DAYS = 3  # 이 날수 넘게 push 가 없으면 "멈춘 듯" 표시


def run(*args: str, check: bool = True) -> str:
    p = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if check and p.returncode != 0:
        raise RuntimeError(f"{' '.join(args)} 실패: {p.stderr.strip()}")
    return p.stdout.strip()


def gh_json(*args: str):
    return json.loads(run("gh", *args) or "null")


# ---------- CODEOWNERS (간단 판별: '*', '/폴더/', '/파일' — 이 저장소가 쓰는 모양만) ----------
def load_owners(root: Path) -> list[tuple[str, list[str]]]:
    f = root / ".github" / "CODEOWNERS"
    rules = []
    if f.exists():
        for line in f.read_text(encoding="utf-8").splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                pat, *owners = line.split()
                rules.append((pat, [o.lstrip("@") for o in owners]))
    return rules


def owners_of(path: str, rules: list[tuple[str, list[str]]]) -> list[str]:
    hit: list[str] = []
    for pat, owners in rules:  # 아래 줄이 우선 → 마지막으로 맞은 것
        p = pat.lstrip("/")
        if pat == "*" or (p.endswith("/") and path.startswith(p)) or path == p:
            hit = owners
    return hit


# ---------- git ----------
def my_files(base: str) -> set[str]:
    """main 에서 갈라진 뒤 내가 바꾼 파일 (커밋 + 아직 커밋 안 한 것)."""
    # git status 를 잘라 읽으면 앞 공백 · 따옴표 경로에서 이름이 깨짐 → 이름만 주는 명령을 씀
    # core.quotepath=false: 한글 파일 이름을 "\354..." 로 바꾸지 않게
    git = ("git", "-c", "core.quotepath=false")
    out = "\n".join(
        [
            run(*git, "diff", "--name-only", f"{base}...HEAD"),  # 커밋한 것
            run(*git, "diff", "--name-only", "HEAD"),  # 커밋 안 한 것 (스테이징 포함)
            run(*git, "ls-files", "--others", "--exclude-standard"),  # 새 파일
        ]
    )
    return {f.strip() for f in out.splitlines() if f.strip()}


def conflicts(a: str, b: str) -> list[str] | None:
    """a 와 b 를 합치면 충돌 나는 파일. None = 확인 못 함 (ref 없음 등)."""
    for ref in (a, b):  # 없는 ref 도 종료 코드가 1 이라 충돌과 구분이 안 됨 → 먼저 확인
        if subprocess.run(
            ["git", "rev-parse", "--verify", "-q", ref], capture_output=True
        ).returncode:
            return None
    p = subprocess.run(
        ["git", "merge-tree", "--write-tree", "--name-only", "--no-messages", a, b],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if p.returncode == 0:
        return []
    if p.returncode == 1:  # 충돌: 첫 줄은 tree id, 다음 줄부터 충돌 파일
        return [x for x in p.stdout.splitlines()[1:] if x.strip()]
    return None


def days_ago(ts: str) -> float:
    t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return (datetime.now(UTC) - t).total_seconds() / 86400


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--files", nargs="*", default=[], help="고칠 예정인 파일")
    a = ap.parse_args()

    root = Path(run("git", "rev-parse", "--show-toplevel"))
    me = run("gh", "api", "user", "--jq", ".login")
    branch = run("git", "branch", "--show-current") or "(브랜치 없음)"
    run("git", "fetch", "-q", "origin", "main")
    base = "origin/main"
    rules = load_owners(root)

    mine = my_files(base) | {str(PurePosixPath(f.replace("\\", "/"))) for f in a.files}
    prs = gh_json(
        "pr",
        "list",
        "--state",
        "open",
        "--limit",
        "50",
        "--json",
        "number,title,author,isDraft,headRefName,updatedAt,files,closingIssuesReferences,body",
    )
    # 열린 PR 과 이어진 Issue 번호: "Closes #N" 연결 + 제목 · 본문의 #N + 브랜치 이름의 /N-
    # (정확한 번호로 비교: "#93" 이 #9 로 잘못 맞지 않게)
    linked: set[int] = set()
    for p in prs:
        linked |= {r["number"] for r in p.get("closingIssuesReferences") or []}
        linked |= {int(x) for x in re.findall(r"#(\d+)\b", p["title"] + " " + (p["body"] or ""))}
        linked |= {int(x) for x in re.findall(r"/(\d+)-", p["headRefName"])}
    issues = gh_json(
        "issue",
        "list",
        "--state",
        "open",
        "--limit",
        "100",
        "--json",
        "number,title,assignees",
    )

    print(f"# 팀 현황 (나: {me}, 브랜치: {branch})\n")

    # 1) 열린 PR
    print("## 열린 PR")
    if not prs:
        print("- 없음")
    pr_branches = {}
    for pr in prs:
        n, who = pr["number"], pr["author"]["login"]
        files = [f["path"] for f in pr["files"]]
        state = "작업 중(Draft)" if pr["isDraft"] else "리뷰 대기"
        stale = days_ago(pr["updatedAt"])
        mark = f" ⚠ {stale:.0f}일째 갱신 없음" if stale > STALE_DAYS else ""
        print(f"- #{n} [{state}] {who} · {pr['title']} · 파일 {len(files)}개{mark}")
        pr_branches[n] = (who, pr["headRefName"], files)

    # 2) 담당자는 있는데 PR 이 없는 Issue (진행 중인지 안 보임)
    print("\n## 사람별 맡은 Issue (열린 PR 이 없는 것 — 진행 중인지 GitHub 에서 안 보임)")
    by_who: dict[str, list[str]] = {}
    for i in issues:
        n = i["number"]
        if n in linked:
            continue
        for x in i["assignees"]:
            by_who.setdefault(x["login"], []).append(f"#{n}")
    for who, ns in sorted(by_who.items()):
        print(f"- {who}{' (나)' if who == me else ''}: {' '.join(ns)}")
    if not by_who:
        print("- 없음")

    # 3) 겹침 · 충돌
    print("\n## 내 작업과 겹침")
    if not mine:
        print("- 내가 바꾼 파일·고칠 예정 파일이 없음 (--files 로 예정 파일을 넘길 수 있음)")
    else:
        print("- 내 파일: " + ", ".join(sorted(mine)))
        found = False
        for n, (who, head, files) in pr_branches.items():
            if who == me and head == branch:
                continue  # 내 PR
            same = sorted(mine & set(files))
            real = None
            if branch != "(브랜치 없음)" and run("git", "diff", "--name-only", f"{base}...HEAD"):
                ref = f"refs/remotes/pr/{n}"
                run("git", "fetch", "-q", "origin", f"+pull/{n}/head:{ref}", check=False)
                real = conflicts("HEAD", ref)
            if same or real:
                found = True
                print(f"- ⚠ #{n} ({who}) 와 같은 파일: {', '.join(same) or '없음'}")
                if real:
                    print(f"  - 실제 git 충돌 예상: {', '.join(real)}")
                elif real == [] and same:
                    print("  - 지금 커밋끼리는 git 충돌 없음 (같은 줄은 아님). 그래도 서로 알릴 것")
        if not found:
            print("- 열린 PR 과 겹치는 파일 없음")

        others = {}
        for f in sorted(mine):
            o = owners_of(f, rules)
            if o and me not in o:
                others.setdefault(", ".join(o), []).append(f)
        print("\n## 남의 폴더 (CODEOWNERS) — 고치기 전에 주인에게 먼저 말하기")
        for o, fs in others.items():
            print(f"- {o}: {', '.join(fs)}")
        if not others:
            print("- 없음 (내 폴더이거나 4명 공용)")

    # 4) 내 브랜치 vs main
    if branch not in ("main", "(브랜치 없음)"):
        behind = run("git", "rev-list", "--count", f"HEAD..{base}")
        c = conflicts("HEAD", base)
        print(f"\n## 내 브랜치 vs main\n- main 이 {behind}커밋 앞서 있음", end="")
        print(f" · 합치면 충돌: {', '.join(c)}" if c else " · 합쳐도 충돌 없음" if c == [] else "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
