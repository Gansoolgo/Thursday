---
name: task-start
description: 작업을 시작할 때 쓴다. Issue를 찾고, 겹침을 확인하고, 브랜치와 Draft PR을 만들고, 담당자를 넣어 팀원에게 "이 일을 하는 중"이 보이게 한다. "손목 카메라 짝 저장 시작하자", "#93 시작하자", "뭐 할 거 있어?", "이 작업 PR 열어 둬" 같은 말에 쓴다. Issue 번호를 몰라도 되고, 이미 고치던 중이어도 쓸 수 있다.
---

# 작업 시작: 겹침 확인 → 브랜치 → Draft PR → 담당자

목적: 구현 전에 **Draft PR**을 열어, 팀원이 "누가 무엇을, 어느 파일을" 하는지 바로 보게 한다.
규칙은 [CONTRIBUTING.md](../../../CONTRIBUTING.md)를 따르고, 여기서 새 규칙을 만들지 않는다.

이 스킬을 부른 것 자체가 "브랜치 push와 Draft PR을 열어도 된다"는 허락이다.
그 밖의 것(Ready for review 전환, 병합, main push)은 하지 않는다.

## 1. Issue 찾기 · 확인

사용자는 Issue 번호를 모르는 게 보통이다. 번호를 말하지 않으면 Claude가 찾는다.

| 사용자가 한 말 | 할 일 |
|---|---|
| 번호 ("#93", "93번") | 그 Issue를 연다 |
| 할 일 설명 ("손목 카메라 짝 저장") | `gh issue list --state open --search "<핵심 낱말>" --json number,title,assignees`로 찾는다. 낱말을 바꿔 2~3번 찾아본다 |
| "뭐 할 거 있어?" | 나에게 배정된 Issue(`--assignee @me`)와, 이번 Milestone에서 담당자가 없는 Issue를 보여 준다 |

- 후보가 나오면 **번호·제목·담당자를 보여 주고 사용자가 고르게 한다.** 하나뿐이어도 "#96 '…' 맞나요?"라고 확인한다. 추측으로 고르지 않는다.
- 맞는 Issue가 없으면, 템플릿 모양으로 새 Issue 초안(제목, 명세 6칸)을 보여 주고, 사용자가 좋다고 하면 `gh issue create --body-file`로 만든다 (CONTRIBUTING 1장: Issue부터).

고른 Issue를 연다:

```
gh issue view <번호> --json number,title,body,assignees,labels
```

- **다른 사람이 담당자**면 멈추고 알린다 ("담당자가 있는 Issue는 다른 사람이 손대지 않습니다").
- 본문의 명세 **③ 수정할 파일**을 읽어 "고칠 예정 파일"로 쓴다. 비어 있으면 사용자에게 고칠 파일을 물어보고, Issue에 명세를 채우자고 권한다.
## 2. 겹침 확인

```
python .claude/skills/team-status/team_status.py --files <고칠 예정 파일들>
```

- **같은 파일을 고치는 열린 PR**이나 **실제 git 충돌**이 있으면 여기서 멈춘다. PR 번호·작성자·파일을 알리고, 상대와 먼저 이야기하라고 한다. 사용자가 "그래도 진행"이라고 하면 계속한다.
- **남의 폴더**(CODEOWNERS 주인이 내가 아님)가 있으면 "고치기 전에 ○○에게 Discord로 먼저 말하세요"라고 알리고 계속한다.

## 3. 지금 상태 보고 브랜치 만들기

먼저 세 가지를 본다. 작업 폴더가 깨끗한지만 보면 이미 커밋한 작업이 새 브랜치에서 빠질 수 있다.

```
git fetch origin
gh pr list --state open --search "<번호>" --json number,headRefName,isDraft   # 이 Issue의 PR이 이미 있나
git branch --show-current
git log --oneline origin/main..HEAD   # 지금 브랜치에 main에 없는 커밋이 있나
git status --short                    # 커밋 안 한 변경이 있나
```

위에서부터 처음 맞는 줄을 따른다.

| 상태 | 할 일 |
|---|---|
| **이 Issue의 열린 PR이 이미 있음** | 새로 만들지 않는다. 그 PR의 브랜치로 옮겨(`git switch <브랜치>`, 커밋 안 한 변경이 막으면 사용자에게 묻기) 이어서 한다. 4~5번은 건너뛰고 6번(담당자)부터 |
| main에 없는 커밋이 있고 **이 Issue 작업**임 | 지금 브랜치를 그대로 쓴다. 브랜치 이름이 규칙과 달라도 바꾸지 않는다. 4번에서 빈 커밋 대신 남은 변경만 커밋 |
| main에 없는 커밋이 있는데 **다른 Issue 작업**이 섞여 있음 | 멈추고 사용자에게 묻는다. 두 일을 한 PR에 섞지 않는다 |
| main에 없는 커밋은 없고 고친 것만 있음 (이 Issue 작업) | `git switch -c <브랜치>` (고친 내용이 그대로 따라옴) |
| 아무것도 없음 | `git switch -c <브랜치> origin/main` |

커밋이 이 Issue 작업인지 애매하면 `git log`의 커밋 메시지와 바뀐 파일을 보여 주고 사용자에게 묻는다.

브랜치 이름은 CONTRIBUTING 2장 표를 따른다: `feature/<스토리ID>-<설명>`, `spike/<번호>-<설명>`, `fix/<번호>-<설명>`, `docs/<번호>-<설명>`, `chore/<설명>`. 종류가 애매하면 사용자에게 묻는다.

## 4. 첫 커밋 · push

- 고친 것 없음 → 빈 커밋: `git commit --allow-empty -m "WIP: <할 일> 시작 (#번호)"`
- 고친 것 있음 → 이 Issue 파일만 골라 커밋한다. 형식: `<스토리ID 또는 종류>: <무엇을 했는지> (#번호)`. 비밀 파일(.env 등)이 섞이지 않았는지 확인한다.
- 커밋 끝에 `Co-Authored-By:` 줄을 남긴다 (AGENTS.md).
- `git push -u origin <브랜치>`

## 5. Draft PR 열기

본문은 **UTF-8 파일로 쓰고** `--body-file`로 넘긴다 (Windows에서 한글이 깨지거나 빈 본문이 되는 것을 막음).
[PR 템플릿](../../../.github/pull_request_template.md) 모양을 그대로 두고, 맨 위에 아래를 넣는다.

```markdown
> 🚧 **작업 중 (Draft)** — 끝낼 날: <날짜>
> 고칠 예정 파일: `<파일1>`, `<파일2>`

## 무엇을 했나요
(작업 중) <할 일 한 줄>

Closes #<번호>
```

DoD 체크리스트는 비워 둔다 (task-finish에서 채움).

```
gh pr create --draft --title "<할 일> (#번호)" --body-file <본문 파일>
```

연 뒤 `gh pr view --json body --jq .body`로 본문이 비지 않았는지 확인하고, 본문 파일은 지운다.

## 6. 담당자 넣기

```
gh issue edit <번호> --add-assignee @me
```

## 7. 보고

- Draft PR 링크, 브랜치 이름, 겹침 결과 한 줄
- Discord에 붙일 한 줄 (보내지 않고 문장만 준다): `🚧 #<번호> 시작: <할 일> — <PR 링크> (고칠 파일: …)`
- 끝나면 `task-finish`를 부르면 된다고 알린다.

## 하지 않는 것

- Ready for review 전환, 병합, main에 push, 다른 사람 PR·브랜치 수정
- 겹치는 PR 작성자에게 직접 댓글 달기 (사용자에게 알리기만)
