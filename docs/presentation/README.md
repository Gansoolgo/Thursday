# 발표 자료 (12/18)

결론: 발표 슬라이드에 넣을 그림 5장과 숫자표다. 그림은 PR #297 코드와 `config/` 기본값을 대조해 그렸다.

| 그림 | 파일 | 내용 |
|---|---|---|
| 시스템 구조 | [img/architecture.png](img/architecture.png) | 입력 → 인식 → 판단 → 가드레일 → 실행, Pico 비상 정지 |
| 조립 흐름 | [img/assembly-flow.png](img/assembly-flow.png) | 판독기 주도 조립 (`reader_led`), 못 집었을 때 이어 가기 |
| 비상 정지 | [img/estop.png](img/estop.png) | Pico 배선 · 정지 → 다시 켜기 순서, 정지 시간 3.16 vs 20.34ms |
| 장치 배치 | [img/deployment.png](img/deployment.png) | 노트북 칩(iGPU · CPU · NPU)별 모델, USB 장치 |
| 작업대 배치 | [img/workspace.png](img/workspace.png) | 구역 · 건넴 띠 y 110~230 · 칸 S1~S7 · H1 · H2 |

- 숫자: [numbers.md](numbers.md). 발표에서 쓸 숫자와 조건을 같이 적었다.
- PNG 는 1600×900 의 2배 해상도(3200×1800)다. SVG 는 슬라이드에서 크기를 바꿔도 깨지지 않는다.

## 다시 그리기

```powershell
cd docs/presentation/src
python gen_arch.py ../img/architecture.svg
python render_svg.py ../img/architecture.svg   # Edge 로 PNG 만들기
```

- 그림마다 `gen_*.py` 하나다 (`gen_flow.py` → assembly-flow, `gen_stop.py` → estop, `gen_deploy.py` → deployment, `gen_workspace.py` → workspace).
- 값을 바꾸면 스크립트를 고치고 SVG · PNG 를 다시 만든다.
