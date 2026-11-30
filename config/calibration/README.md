# config/calibration/ — SO-101 팔 캘리브레이션 값

LeRobot이 `lerobot-calibrate`로 만든 값을 팀이 같이 쓰도록 복사해 둔 것입니다. (2026-11-27 측정)

| 파일 | 장치 |
|---|---|
| `robots/so_follower/follower_1.json` | 팔로워 1 |
| `robots/so_follower/follower_2.json` | 팔로워 2 |
| `teleoperators/so_leader/leader_1.json` | 리더 1 |
| `teleoperators/so_leader/leader_2.json` | 리더 2 |

## 내 PC에 적용하기

LeRobot은 아래 폴더에서 `--robot.id` / `--teleop.id` 이름과 같은 파일을 읽습니다.

Windows(PowerShell, 저장소 루트에서):

```powershell
Copy-Item -Recurse -Force config\calibration\* "$env:USERPROFILE\.cache\huggingface\lerobot\calibration\"
```

Mac/Linux:

```bash
mkdir -p ~/.cache/huggingface/lerobot/calibration && cp -R config/calibration/robots config/calibration/teleoperators ~/.cache/huggingface/lerobot/calibration/
```

실행할 때 id를 파일 이름과 맞춥니다. 예: `--robot.id=follower_1 --teleop.id=leader_1`

- 값은 **팔 하드웨어마다 다릅니다.** 팔(모터)을 바꾸거나 다시 캘리브레이션하면 이 파일도 갱신해 PR로 올립니다.
