---
name: task-finish
description: Draft PR 작업을 끝내고 리뷰를 요청할 때 쓴다. main 반영, 테스트, 체크리스트를 채운 뒤 Ready for review로 바꾼다. "다 됐어", "리뷰 요청해", "작업 끝". 작업을 그만둘 때("이거 그만하자", "PR 닫아")도 쓴다.
---

# 작업 끝: main 반영 → 테스트 → 체크리스트 → 리뷰 요청

이 스킬을 부른 것 자체가 "push와 Ready for review 전환을 해도 된다"는 허락이다.
**병합은 하지 않는다.** 병합은 승인한 팀원이 한다 (CONTRIBUTING 5장).

## 0. 지금 PR 찾기

```
gh pr view --json number,title,isDraft,body,url
```

PR이 없으면 `task-start`부터 하자고 한다.

## 1. 그만두는 경우 (그만둔다고 했을 때만)

1. 사용자에게 이유를 한 줄 받는다.
2. `gh pr close <번호> --comment "<이유>"` — 브랜치는 지우지 않는다 (나중에 다시 쓸 수 있음).
3. Issue를 다른 사람이 가져갈 수 있게 담당자를 뺄지 사용자에게 묻는다. 그렇다고 하면 `gh issue edit <번호> --remove-assignee @me`.
4. Discord에 붙일 한 줄을 준다: `⏸ #<번호> 중단: <이유>`. 여기서 끝.

## 2. main 반영

```
git fetch origin
python .claude/skills/team-status/team_status.py
```

- main이 앞서 있으면 `git merge origin/main` (force push가 필요 없는 merge를 쓴다).
- **충돌**이 나면 멈추고, 충돌 파일과 누구의 어느 PR에서 온 변경인지 알린다. 상대 코드의 의도를 추측해서 지우지 않는다.

## 3. 검사 (실제로 실행하고 결과 원문을 보인다)

```
ruff check .
ruff format --check .
pytest
```

- 실패하면 고치고 다시 돌린다. 못 고치면 멈추고 알린다.
- 실행하지 못한 검사는 "실행 안 함"이라고 쓴다 (AGENTS.md 7번).
- 시험·측정을 했으면 AGENTS.md "기록 초안" 규칙대로 실험 기록 초안을 만든다.

## 4. PR 본문 정리

본문을 UTF-8 파일로 다시 쓰고 `gh pr edit <번호> --body-file <파일>`로 바꾼다.

- 맨 위 `🚧 작업 중` 줄을 지운다.
- "무엇을 했나요", "확인 방법", "알려진 문제·제약", "AI 도구 사용"을 채운다.
- DoD 체크리스트는 **실제로 한 것만** 체크한다. 해당 없으면 `해당 없음`.
- 바꾼 뒤 본문이 비지 않았는지 확인한다.

## 5. 커밋 · push · 리뷰 요청

1. `git status`로 커밋 안 한 변경이 있는지 본다. 있으면 **이 Issue 파일만** 골라 커밋한다 (형식은 CONTRIBUTING 3장, 끝에 `Co-Authored-By:`). 이 Issue와 상관없는 파일이 있으면 커밋하지 말고 사용자에게 묻는다.
2. 커밋한 뒤 3번 검사를 바꾼 코드로 다시 돌렸는지 확인한다. 검사 뒤에 고친 게 있으면 다시 돌린다.
3. push하고 리뷰를 요청한다.

```
git push
gh pr ready <번호>
```

push한 뒤 `git status`가 깨끗한지, `git log origin/<브랜치>..HEAD`가 비었는지 확인한다 (리뷰어가 보는 코드 = 검사한 코드).

리뷰어는 CODEOWNERS로 자동 지정된다. 따로 지정하지 않는다.

## 6. 보고

- PR 링크, 검사 결과(통과·실패·실행 안 함), main 반영 여부
- Discord에 붙일 한 줄 (보내지 않고 문장만 준다): `👀 #<번호> 리뷰 부탁해요: <할 일> — <PR 링크>`
- "병합은 승인한 팀원이 합니다"라고 알린다.

## 하지 않는 것

- 병합, 자기 PR 승인, 보호 규칙 우회
- 충돌이 난 상대 코드를 마음대로 지우거나 다시 쓰기
