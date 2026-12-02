---
name: status-update
description: docs/status.md(현황)를 마지막으로 모은 시각 이후 바뀐 것으로 고치고, 사용자가 허락하면 PR을 올린다. "현황 갱신", "현황 최신화", "현황 업데이트" 같은 말에 쓴다. 현황 담당자(신재석)가 매일 17시에 쓴다. 다른 문서는 고치지 않는다.
---

# 현황 갱신: 바뀐 것 모으기 → 초안 → 확인 → 허락 → PR

push와 PR은 4장에서 사용자가 초안을 보고 "올려"라고 한 뒤에만 한다. 스킬을 부른 것만으로 올리지 않는다.
병합은 하지 않는다 (18시 팀 대화에서 팀원이 승인하고 병합한다).

## 0. 시작 시각 적기 → 이어서 고칠 현황 PR 찾기

1. 맨 먼저 지금 시각을 적어 둔다 (`date -Iseconds`, Windows는 `Get-Date -Format o`). `git fetch`보다 먼저 적어야 한다. fetch와 시각 사이에 병합된 변경을 놓치지 않기 위해서다. 3장에서 `모은 시각:` 줄을 이 값으로 바꾼다.
2. 그다음 가져온다.

```
git fetch origin
gh pr list --state open --limit 1000 --json number,title,headRefName,isDraft,author,files
```

- 결과 개수가 1000이면 잘렸을 수 있다. 멈추고 사용자에게 알린다.

- 브랜치 이름이 `docs/status-`로 시작하고, 바꾼 파일이 `docs/status.md` 하나뿐인 PR만 현황 PR로 본다. 제목만 보고 고르지 않는다.
- 그런 PR이 있으면 새로 만들지 않고 그 브랜치에서 이어서 고친다.
- 없으면 `origin/main`에서 `docs/status-<MMDD>` 브랜치를 만든다.

## 1. 어디서부터 모을지 정하기

`docs/status.md`의 `모은 시각:` 줄을 읽는다. 이어서 고치는 PR이 있으면 그 브랜치의 값을 쓴다.

- 이 시각 이후 바뀐 것만 모은다. 하루 이상 빠졌어도 이 시각부터 모으면 따라잡는다.
- PR이 병합된 시각을 기준으로 쓰지 않는다. 모은 뒤 병합되기 전에 들어온 변경을 놓치기 때문이다.

## 2. 바뀐 것 모으기 (읽기만)

| 무엇 | 명령 |
|---|---|
| 진행 중 (열린 PR) | 0장에서 받은 열린 PR 목록 (현황 PR 자신은 뺀다) |
| 병합된 PR | `gh pr list --state merged --limit 200 --search "merged:>=<시각>" --json number,title,author` |
| 닫히거나 바뀐 Issue | `gh issue list --state all --limit 200 --search "updated:>=<시각>" --json number,title,state,assignees` 로 번호를 찾고, 하나씩 `gh issue view <번호> --json body,comments` 로 본문과 댓글을 읽는다. 모은 시각 이후에 달린 댓글과 본문에서 결정·막힘·해결을 찾는다 (팀은 결정을 Issue 댓글에도 남긴다) |
| 새 실험 기록의 결론 | `git log --since=<시각> --name-status origin/main -- docs/records/experiments/` 로 파일을 찾고, 맨 위 `결론:` 줄(옛 양식은 `결과 한 줄:`)만 읽는다 |
| 결정 변경 | `git log --since=<시각> -p origin/main -- docs/plan/decisions.md docs/records/decisions-log.md docs/plan/proposals/` |

- 결과 개수가 `--limit` 값과 같으면 잘렸을 수 있다. 기간을 반으로 나눠 다시 모은다. 다 모으기 전에는 `모은 시각:`을 바꾸지 않는다.
- GitHub Projects 보드는 읽지 않는다 (보드는 사람만 본다).
- 숫자는 기록에 적힌 값만 옮긴다. 지어내지 않는다. 모르면 `(확인 필요)`.

## 3. 초안 쓰기

`docs/status.md`의 틀을 유지한다: 결론 한 줄 / 기준·모은 시각·갱신 / 정해진 것 / 진행 중 / 막힌 것 / 정할 것.

- [문서 쓰기 규칙](../../../docs/guide/writing.md#2-쓰기-규칙)을 따른다. 빈 줄을 빼고 30줄을 넘기지 않는다.
- 해결된 "막힌 것"은 지운다. 정해진 "정할 것"은 "정해진 것"으로 옮긴다.
- 진행 중은 열린 PR 하나에 한 줄: `무엇 (담당, #번호, Draft/리뷰 대기)`. 보드는 읽지 않는다.
- 각 줄 끝에 근거 링크(Issue 번호, 실험 기록, D-번호)를 단다.
- `기준:` 날짜를 오늘로, `모은 시각:`을 0장에서 적어 둔 시각으로 바꾼다.

## 4. 사용자 확인과 허락

1. 바뀐 부분(diff)을 보여 주고, 틀린 곳이 있는지 묻는다. 고쳐 달라는 대로 고친다.
2. "이대로 PR을 올릴까요?"라고 묻는다. 사용자가 올리라고 답했을 때만 5장으로 간다. 답이 없거나 다른 말이면 올리지 않고 멈춘다.

## 5. 커밋 · PR

1. `docs/status.md`만 커밋한다. 형식: `docs: 현황 <MM/DD>` (끝에 `Co-Authored-By:`).
2. push 하고 PR을 연다 (이미 있으면 push만).
3. PR 본문은 [PR 템플릿](../../../.github/pull_request_template.md)을 복사해서 쓴다. 요약 칸에 바뀐 줄 3줄 이내와 "18시 팀 대화에서 확인 후 승인해 주세요"를 넣고, DoD 체크리스트는 실제로 한 것만 체크한다 (해당 없으면 `해당 없음`).

```
gh pr create --title "docs: 현황 <MM/DD>" --body-file <템플릿을 채운 파일>
```

## 6. 보고

- PR 링크
- 정할 것 목록 (18시 대화 안건)

## 하지 않는 것

- 사용자 허락 없이 push · PR
- 병합, 자기 PR 승인
- docs/status.md 말고 다른 파일 고치기
- Projects 보드 읽기·고치기
