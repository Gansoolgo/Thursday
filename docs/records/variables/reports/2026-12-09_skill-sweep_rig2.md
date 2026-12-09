# Skill 수준 전수 탐색

- 조합 1568개, 조합마다 걸린 시간의 합 34926초
- 지킬 조건 위반 묶음 0개 · Skill 실패 묶음 35개 · 예외 묶음 0개

## 지킬 조건 위반

| 열쇠 | 조합 수 | 예 | 첫 조합 |
|---|---|---|---|

## Skill 실패 (동작 · 코드 · 이유)

| 동작 | 코드 | 이유 | 조합 수 | 축 분포 | 첫 조합 |
|---|---|---|---|---|---|
| 대기 자리로 | OUT_OF_REACH | 대기 자리로 돌아가기: 지나는 길이 확인한 범위 밖 (#, #) 을 지납니다 — 한방으로 팔을 매트 확인 범위 위로 옮긴 뒤 다시 하세요 (또는 --allow-o | 420 | 이음 stop / 팔 1,2 / 조각 a,b,l,p,t,v,z / 방향 0,135,45,90 | stop follower_1 S1 soma_v 0° 정지@1 |
| 접힌 자세로 | OUT_OF_REACH | 접힌 자세로 못 감: 지금 손끝 (#, #) 이 이동 범위 밖입니다 (사람 구역 · 건넴 띠 · 다른 팔 쪽) — 원격조작이나 손으로 팔을 매트 로봇 쪽 위로 옮 | 265 | 이음 fold,slot / 팔 1,2 / 조각 a,b,l,p,t,v,z / 방향 0,135,45,90 | slot follower_1 S1 soma_v 0° |
| 대기 자세로 | OUT_OF_REACH | 대기 자세로 못 감: 지금 손끝 (#, #) 이 대기 이동 범위 밖입니다 (사람 구역 · 건넴 띠 · 다른 팔 쪽) — 원격조작이나 손으로 팔을 매트 로봇 쪽 위 | 168 | 이음 give,stop / 팔 1,2 / 조각 a,b,l,p,t,v,z / 방향 0,135,45,90 | give follower_1 S1 soma_v 0° |
| 대기 자리로 | OUT_OF_REACH | 가장 낮은 곳 #mm 가 낮은데 거쳐 올라갈 칸 위 자세가 없습니다 | 138 | 이음 stop / 팔 1,2 / 조각 a,b,l,p,t,v,z / 방향 0,135,45,90 | stop follower_1 S1 soma_v 0° 정지@3 |
| 집어 들기 | OUT_OF_REACH | ((#, #, #),): 높이: 잡는 높이 #mm 이상, 위 높이는 잡는 · 놓는 높이보다 #mm 이상; ((#, #, #),): 높이: 잡는 높이 #mm 이상, | 116 | 이음 again,fold,give,slot / 팔 1,2 / 조각 a,b,p / 방향 0,135,45,90 | give follower_1 S1 soma_a 90° |
| 정지 안 걸림 | FAILED | ((#, #, #),): 높이: 잡는 높이 #mm 이상, 위 높이는 잡는 · 놓는 높이보다 #mm 이상; ((#, #, #),): 높이: 잡는 높이 #mm 이상, | 87 | 이음 stop / 팔 1,2 / 조각 a,b,p / 방향 0,135,45,90 | stop follower_1 S1 soma_a 90° 정지@1 |
| 집어 들기 | OUT_OF_REACH | 집는 곳 (#, #) 가 확인한 범위 밖; 집는 곳 (#, #) 가 확인한 범위 밖 | 64 | 이음 again,fold,give,slot / 팔 1,2 / 조각 a,b,p,t,v,z / 방향 0,135,45,90 | give follower_1 S1 soma_b 135° |
| 정지 안 걸림 | FAILED | 집는 곳 (#, #) 가 확인한 범위 밖; 집는 곳 (#, #) 가 확인한 범위 밖 | 48 | 이음 stop / 팔 1,2 / 조각 a,b,p,t,v,z / 방향 0,135,45,90 | stop follower_1 S1 soma_b 135° 정지@1 |
| 말로 건네기 | OUT_OF_REACH | follower_# → H# ((#, #, #),): 높이: 잡는 높이 #mm 이상, 위 높이는 잡는 · 놓는 높이보다 #mm 이상; follower_# → H# | 30 | 이음 voice / 팔 1,2 / 조각 a,b,p / 방향 0,135,45,90 | voice follower_1 S1 soma_a 90° |
| 말로 건네기 | OUT_OF_REACH | follower_# → H# ((#, #, #),): 집는 곳 (#, #) 가 확인한 범위 밖; follower_# → H# ((#, #, #),): 집는 곳 ( | 18 | 이음 voice / 팔 1,2 / 조각 a,b,p,t,v,z / 방향 0,135,45,90 | voice follower_1 S1 soma_b 135° |
| 집어 들기 | OUT_OF_REACH | 집는 곳 (#, #) 가 확인한 범위 밖; ((#, #, #),): A 위에서 #mm 더 들어 올리면 관절 범위 밖입니다 | 16 | 이음 again,fold,give,slot / 팔 1,2 / 조각 t,v / 방향 0,135,45 | give follower_1 S2 soma_v 0° |
| 집어 들기 | OUT_OF_REACH | ((#, #, #),): A 위에서 #mm 더 들어 올리면 관절 범위 밖입니다; 집는 곳 (#, #) 가 확인한 범위 밖 | 16 | 이음 again,fold,give,slot / 팔 2 / 조각 l,z / 방향 0,135 | give follower_2 S6 soma_l 0° |
| 정지 안 걸림 | FAILED | 집는 곳 (#, #) 가 확인한 범위 밖; ((#, #, #),): A 위에서 #mm 더 들어 올리면 관절 범위 밖입니다 | 12 | 이음 stop / 팔 1,2 / 조각 t,v / 방향 0,135,45 | stop follower_1 S2 soma_v 0° 정지@1 |
| 정지 안 걸림 | FAILED | ((#, #, #),): A 위에서 #mm 더 들어 올리면 관절 범위 밖입니다; 집는 곳 (#, #) 가 확인한 범위 밖 | 12 | 이음 stop / 팔 2 / 조각 l,z / 방향 0,135 | stop follower_2 S6 soma_l 0° 정지@1 |
| 말로 건네기 | OUT_OF_REACH | follower_# → H# ((#, #, #),): A 위에서 #mm 더 들어 올리면 관절 범위 밖입니다; follower_# → H# ((#, #, #),): | 6 | 이음 voice / 팔 1,2 / 조각 l,z / 방향 0,135,45 | voice follower_1 S3 soma_z 45° |
| 전달 칸 놓기 | OUT_OF_REACH | 놓을 때 조각 가운데 (#, #) 가 전달 칸 밖 / 손목 +#°: 놓을 때 조각 가운데 (#, #) 가 전달 칸 밖 / 손목 #°: 놓을 때 조각 가운데 (#, | 6 | 이음 slot / 팔 2 / 조각 b,l,t,z / 방향 135,45 | slot follower_2 S4 soma_t 135° |
| 말로 건네기 | OUT_OF_REACH | follower_# → H# ((#, #, #),): 놓을 때 조각 가운데 (#, #) 가 고른 칸 밖 (이 잡는 자리로는) / 손목 +#°: 놓을 때 조각 가운 | 5 | 이음 voice / 팔 1,2 / 조각 z / 방향 135,45,90 | voice follower_1 S1 soma_z 45° |
| 말로 건네기 | OUT_OF_REACH | follower_# → H# ((#, #, #),): 집는 곳 (#, #) 가 확인한 범위 밖; follower_# → H# ((#, #, #),): A 위에서  | 4 | 이음 voice / 팔 1,2 / 조각 t,v / 방향 0,135,45 | voice follower_1 S2 soma_v 0° |
| 집어 들기 | OUT_OF_REACH | ((#, #, #),): 손목이 반대쪽 해를 골라 고정 손가락이 바뀌었습니다 — 쥐는 점이 어긋나므로 출발하지 않습니다; 집는 곳 (#, #) 가 확인한 범위 밖 | 4 | 이음 again,fold,give,slot / 팔 1 / 조각 v / 방향 135 | give follower_1 S1 soma_v 135° |
| 집어 들기 | OUT_OF_REACH | ((#, #, #),): (#, #) 위를 집게 수직으로 풀 수 없습니다; 집는 곳 (#, #) 가 확인한 범위 밖 | 4 | 이음 again,fold,give,slot / 팔 1 / 조각 z / 방향 90 | give follower_1 S2 soma_z 90° |
| 집어 들기 | OUT_OF_REACH | ((#, #, #),): A 위에서 #mm 더 들어 올리면 관절 범위 밖입니다; ((#, #, #),): 손목이 반대쪽 해를 골라 고정 손가락이 바뀌었습니다 —  | 4 | 이음 again,fold,give,slot / 팔 1 / 조각 z / 방향 45 | give follower_1 S3 soma_z 45° |
| 집어 들기 | OUT_OF_REACH | ((#, #, #),): a_above→a_down: 지나는 길이 확인한 범위 밖 (#, #) 을 지납니다 — 한방으로 팔을 매트 확인 범위 위로 옮긴 뒤 다시  | 4 | 이음 again,fold,give,slot / 팔 2 / 조각 z / 방향 90 | give follower_2 S5 soma_z 90° |
| 집어 들기 | OUT_OF_REACH | ((#, #, #),): 높이: 잡는 높이 #mm 이상, 위 높이는 잡는 · 놓는 높이보다 #mm 이상; ((#, #, #),): (#, #) 위를 집게 수직으로 | 4 | 이음 again,fold,give,slot / 팔 2 / 조각 p / 방향 45 | give follower_2 S6 soma_p 45° |
| 전달 칸 놓기 | OUT_OF_REACH | 놓을 때 조각 가운데 (#, #) 가 전달 칸 밖 / 손목 +#°: 놓을 때 조각 가운데 (#, #) 가 전달 칸 밖 / 손목 #°: 관절 # 범위 (# ~ #) | 3 | 이음 slot / 팔 1 / 조각 z / 방향 135,45,90 | slot follower_1 S1 soma_z 45° |
| 정지 안 걸림 | FAILED | ((#, #, #),): 손목이 반대쪽 해를 골라 고정 손가락이 바뀌었습니다 — 쥐는 점이 어긋나므로 출발하지 않습니다; 집는 곳 (#, #) 가 확인한 범위 밖 | 3 | 이음 stop / 팔 1 / 조각 v / 방향 135 | stop follower_1 S1 soma_v 135° 정지@1 |
| 정지 안 걸림 | FAILED | ((#, #, #),): (#, #) 위를 집게 수직으로 풀 수 없습니다; 집는 곳 (#, #) 가 확인한 범위 밖 | 3 | 이음 stop / 팔 1 / 조각 z / 방향 90 | stop follower_1 S2 soma_z 90° 정지@1 |
| 정지 안 걸림 | FAILED | ((#, #, #),): A 위에서 #mm 더 들어 올리면 관절 범위 밖입니다; ((#, #, #),): 손목이 반대쪽 해를 골라 고정 손가락이 바뀌었습니다 —  | 3 | 이음 stop / 팔 1 / 조각 z / 방향 45 | stop follower_1 S3 soma_z 45° 정지@1 |
| 정지 안 걸림 | FAILED | ((#, #, #),): a_above→a_down: 지나는 길이 확인한 범위 밖 (#, #) 을 지납니다 — 한방으로 팔을 매트 확인 범위 위로 옮긴 뒤 다시  | 3 | 이음 stop / 팔 2 / 조각 z / 방향 90 | stop follower_2 S5 soma_z 90° 정지@1 |
| 정지 안 걸림 | FAILED | ((#, #, #),): 높이: 잡는 높이 #mm 이상, 위 높이는 잡는 · 놓는 높이보다 #mm 이상; ((#, #, #),): (#, #) 위를 집게 수직으로 | 3 | 이음 stop / 팔 2 / 조각 p / 방향 45 | stop follower_2 S6 soma_p 45° 정지@1 |
| 말로 건네기 | OUT_OF_REACH | follower_# → H# ((#, #, #),): 가르친 놓는 자세에서 쥔 조각의 가장 낮은 곳이 #mm — # 보다 낮으면 쥔 조각이 매트를 누릅니다. 조금 | 2 | 이음 voice / 팔 2 / 조각 z / 방향 90 | voice follower_2 S4 soma_z 90° |
| 전달 칸 놓기 | OUT_OF_REACH | 놓는 자세에서 쥔 조각 최저 #mm — 매트를 누름 / 손목 +#°: 놓을 때 조각 가운데 (#, #) 가 전달 칸 밖 / 손목 #°: 놓을 때 조각 가운데 (# | 2 | 이음 slot / 팔 2 / 조각 t,z / 방향 90 | slot follower_2 S4 soma_t 90° |
| 말로 건네기 | OUT_OF_REACH | follower_# → H# ((#, #, #),): 손목이 반대쪽 해를 골라 고정 손가락이 바뀌었습니다 — 쥐는 점이 어긋나므로 출발하지 않습니다; follow | 1 | 이음 voice / 팔 1 / 조각 v / 방향 135 | voice follower_1 S1 soma_v 135° |
| 말로 건네기 | OUT_OF_REACH | follower_# → H# ((#, #, #),): (#, #) 위를 집게 수직으로 풀 수 없습니다; follower_# → H# ((#, #, #),): 집는 | 1 | 이음 voice / 팔 1 / 조각 z / 방향 90 | voice follower_1 S2 soma_z 90° |
| 말로 건네기 | OUT_OF_REACH | follower_# → H# ((#, #, #),): 집는 곳 (#, #) 가 확인한 범위 밖; follower_# → H# ((#, #, #),): 가르친 놓는 | 1 | 이음 voice / 팔 2 / 조각 t / 방향 90 | voice follower_2 S4 soma_t 90° |
| 말로 건네기 | OUT_OF_REACH | follower_# → H# ((#, #, #),): 집는 곳 (#, #) 가 확인한 범위 밖; follower_# → H# ((#, #, #),): 놓을 때 조 | 1 | 이음 voice / 팔 2 / 조각 t / 방향 135 | voice follower_2 S4 soma_t 135° |

## 예외

| 예외 | 조합 수 | 첫 조합 |
|---|---|---|

- 실제 걸린 시간 (여러 프로세스): 3545초
