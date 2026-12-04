"""팀 촬영 세션의 로컬 파일과 연결 ID를 읽기 전용으로 점검한다."""

import argparse
import json
from pathlib import Path

PIECE_IDS = {f"soma_{piece}_0" for piece in "vltzabp"}


def inspect_session(manifest: Path) -> tuple[list[str], int]:
    data = json.loads(manifest.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or data.get("schema_version") != 1:
        raise ValueError("schema_version 1 세션 파일이 필요합니다.")
    issues = []
    root = manifest.resolve().parent

    def file_check(ref: object, label: str) -> bool:
        if not isinstance(ref, str) or not ref.strip():
            issues.append(f"{label}: 로컬 파일 경로가 비어 있어요.")
            return False
        path = (root / ref).resolve()
        if Path(ref).is_absolute() or not path.is_relative_to(root) or not path.is_file():
            issues.append(f"{label}: 세션 폴더 안의 파일을 찾을 수 없어요 ({ref}).")
            return False
        return True

    if data.get("record_status") == "template" or not data.get("session_id"):
        issues.append("촬영 세션 ID와 실제 기록 상태를 입력해 주세요.")
    cameras = {}
    for camera in data["setup"]["cameras"]:
        camera_id = camera.get("camera_id")
        if not camera_id or camera_id in cameras:
            issues.append("카메라 ID가 비어 있거나 중복됐어요.")
            continue
        cameras[camera_id] = camera
        for field in ("intrinsics_ref", "camera_to_table_ref"):
            file_check(camera.get(field), f"{camera_id}.{field}")

    frames = set()
    frame_pieces: dict[str, set[str]] = {}
    mask_pairs = 0
    for frame in data["frames"]:
        frame_id = frame.get("frame_id")
        if not frame_id or frame_id in frames:
            issues.append("프레임 ID가 비어 있거나 중복됐어요.")
            continue
        frames.add(frame_id)
        frame_pieces[frame_id] = set()
        if frame.get("camera_id") not in cameras:
            issues.append(f"{frame_id}: 등록된 카메라 ID가 필요해요.")
        rgb_ok = file_check(frame.get("rgb_ref"), f"{frame_id}.rgb_ref")
        if frame.get("depth_ref") is not None:
            file_check(frame["depth_ref"], f"{frame_id}.depth_ref")
        for annotation in frame["annotations"]:
            piece = annotation.get("piece_id")
            if piece not in PIECE_IDS:
                issues.append(f"{frame_id}: 등록된 소마큐브 조각 ID가 필요해요.")
                continue
            mask_ok = file_check(annotation.get("mask_ref"), f"{frame_id}.{piece}.mask_ref")
            if rgb_ok and mask_ok:
                frame_pieces[frame_id].add(piece)
            mask_pairs += int(rgb_ok and mask_ok)
    if not frames:
        issues.append("점검할 촬영 프레임이 없어요.")

    for attempt in data["attempts"]:
        attempt_id = attempt.get("attempt_id")
        if not attempt_id and attempt.get("outcome") is None:
            continue
        if not attempt_id or attempt.get("arm_side") not in ("left", "right"):
            issues.append("집기 시도 ID와 좌우 팔을 확인해 주세요.")
        if attempt.get("piece_id") not in PIECE_IDS:
            issues.append(f"{attempt_id}: 집기 조각 ID를 확인해 주세요.")
        for field in ("before_frame_ids", "after_frame_ids"):
            for frame_id in attempt[field]:
                if frame_id not in frames:
                    issues.append(f"{attempt_id}.{field}: 알 수 없는 프레임 {frame_id}")
        before = attempt["before_frame_ids"]
        if before and not any(
            attempt.get("piece_id") in frame_pieces.get(frame_id, ()) for frame_id in before
        ):
            issues.append(f"{attempt_id}: 집기 전 프레임에 대상 조각의 RGB·마스크 쌍이 없어요.")
    return issues, mask_pairs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path, help="촬영 세션 JSON")
    args = parser.parse_args()
    try:
        issues, mask_pairs = inspect_session(args.manifest)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        parser.exit(2, f"세션 파일을 읽을 수 없어요. {exc}\n")
    print(f"존재가 확인된 RGB·마스크 쌍 {mask_pairs}개")
    for issue in issues:
        print(f"- {issue}")
    return int(bool(issues))


if __name__ == "__main__":
    raise SystemExit(main())
