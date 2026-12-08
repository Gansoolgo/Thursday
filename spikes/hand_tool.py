"""Thursday standalone hand detector: capture, train, and view."""

import argparse
import json
import sys
import time
from collections import Counter, deque
from pathlib import Path
from uuid import uuid4

import cv2
import numpy as np

CAMERAS = {"top": "top", "side": "side", "arm1": "left", "arm2": "right"}
PEOPLE = ("p01", "p02", "p03", "p04", "no_hand")
ORIENTATIONS = ("palm", "back")
SIZE = 64
WINDOW = "Thursday hand camera"


def make_hog():
    return cv2.HOGDescriptor((SIZE, SIZE), (16, 16), (8, 8), (8, 8), 9)


def square(image, box):
    x, y, w, h = box
    height, width = image.shape[:2]
    size = min(max(w, h), height, width)
    left = max(0, min(x + (w - size) // 2, width - size))
    top = max(0, min(y + (h - size) // 2, height - size))
    return image[top : top + size, left : left + size]


def features(hog, image):
    return hog.compute(cv2.resize(image, (SIZE, SIZE))).reshape(-1)


def save_frame(args, frame, box):
    folder = args.data / args.person / args.camera / args.split / args.session
    folder.mkdir(parents=True, exist_ok=True)
    stem = uuid4().hex
    ok, encoded = cv2.imencode(".jpg", frame)
    if not ok:
        raise ValueError("사진을 JPEG로 바꾸지 못했습니다.")
    (folder / f"{stem}.jpg").write_bytes(encoded.tobytes())
    (folder / f"{stem}.json").write_text(json.dumps({"box": box}), encoding="utf-8")
    print(f"저장됨: {folder / (stem + '.jpg')}", flush=True)


def samples(root):
    for path in sorted(root.glob("*/*/*/*/*.json")):
        person, camera, split, session, _ = path.relative_to(root).parts
        if person not in PEOPLE or camera not in CAMERAS or split not in {"train", "val"}:
            continue
        image = cv2.imdecode(np.frombuffer(path.with_suffix(".jpg").read_bytes(), np.uint8), 1)
        box = json.loads(path.read_text(encoding="utf-8"))["box"]
        if image is None or (box is None) != (person == "no_hand"):
            raise ValueError(f"사진 또는 손 표시를 확인하세요: {path}")
        if box is not None:
            x, y, w, h = box
            if min(x, y) < 0 or min(w, h) < 8 or x + w > image.shape[1] or y + h > image.shape[0]:
                raise ValueError(f"손 표시 범위를 확인하세요: {path}")
        yield person, camera, split, session, image, box


def negatives(image):
    h, w = image.shape[:2]
    for size in {min(h, w), min(h, w) // 2, min(h, w) // 4}:
        for y in {0, (h - size) // 2, h - size}:
            for x in {0, (w - size) // 2, w - size}:
                yield image[y : y + size, x : x + size]


def background_crops(image, box):
    x, y, w, h = box
    for region in (image[:y], image[y + h :], image[:, :x], image[:, x + w :]):
        if min(region.shape[:2]) >= 32:
            yield from negatives(region)


def fit(positive, negative):
    X = np.asarray(positive + negative, np.float32)
    y = np.asarray([1] * len(positive) + [-1] * len(negative), np.int32)
    svm = cv2.ml.SVM_create()
    svm.setType(cv2.ml.SVM_C_SVC)
    svm.setKernel(cv2.ml.SVM_LINEAR)
    svm.train(X, cv2.ml.ROW_SAMPLE, y)
    rho, alpha, indexes = svm.getDecisionFunction(0)
    weight = alpha.reshape(-1) @ svm.getSupportVectors()[indexes.reshape(-1)]
    detector = np.append(weight, -rho).astype(np.float32)
    if (X[y == 1] @ weight).mean() < (X[y == -1] @ weight).mean():
        detector *= -1
    return detector


def boxes(hog, image):
    h, w = image.shape[:2]
    scale = min(1.0, 640 / max(h, w))
    view = cv2.resize(image, None, fx=scale, fy=scale) if scale < 1 else image
    if min(view.shape[:2]) < SIZE:
        return []
    result, _ = hog.detectMultiScale(view, winStride=(8, 8), padding=(0, 0), scale=1.12)
    return [tuple(round(int(value) / scale) for value in box) for box in result]


def overlap(first, second):
    ax, ay, aw, ah = first
    bx, by, bw, bh = second
    shared = max(0, min(ax + aw, bx + bw) - max(ax, bx)) * max(
        0, min(ay + ah, by + bh) - max(ay, by)
    )
    return shared / (aw * ah + bw * bh - shared)


def load_dataset(args):
    rows = [row for row in samples(args.data) if row[1] in args.cameras]
    counts = Counter()
    sessions = set()
    for person, camera, split, session, _, _ in rows:
        counts[person, camera, split] += 1
        sessions.add((person, camera, session, split))
    if any((p, c, s, "val") in sessions for p, c, s, part in sessions if part == "train"):
        raise ValueError("같은 사람·카메라의 촬영 묶음 이름을 train과 val에 같이 쓰지 마세요.")
    return rows, counts


def require_photos(counts, cameras, splits):
    missing = [
        f"{p}/{c}/{s}" for c in cameras for s in splits for p in PEOPLE if not counts[p, c, s]
    ]
    if missing:
        raise ValueError("사진이 없는 폴더: " + ", ".join(missing))


def evaluate(hog, rows):
    hits = Counter()
    false_alarms = Counter()
    totals = Counter()
    for person, camera, split, _, image, box in rows:
        if split != "val":
            continue
        found = boxes(hog, image)
        totals[camera, person] += 1
        if box is None:
            false_alarms[camera] += bool(found)
        elif any(overlap(item, box) >= 0.3 for item in found):
            hits[camera, person] += 1
    for camera in sorted({camera for camera, _ in totals}):
        print(f"[{camera}] 검증 사진")
        for person in PEOPLE[:-1]:
            print(f"  {person} 손 위치 맞힘: {hits[camera, person]}/{totals[camera, person]}")
        print(f"  손 없는 사진 오인식: {false_alarms[camera]}/{totals[camera, 'no_hand']}")


def train(args):
    rows, counts = load_dataset(args)
    if not getattr(args, "preview", False):
        require_photos(counts, args.cameras, ("train", "val"))
    hog = make_hog()
    positive, negative, background = [], [], []
    for _, _, split, _, image, box in rows:
        if split != "train":
            continue
        if box is None:
            negative.extend(features(hog, crop) for crop in negatives(image))
        else:
            crop = square(image, box)
            positive.extend((features(hog, crop), features(hog, cv2.flip(crop, 1))))
            if getattr(args, "preview", False):
                background.extend(features(hog, item) for item in background_crops(image, box))
    if not negative:
        negative = background
        print("시험용 학습: 손 박스 밖의 배경을 사용합니다. 손 없는 사진으로 검증해야 합니다.")
    if not positive or not negative:
        raise ValueError("손 사진과 배경 사진이 모두 필요합니다.")
    detector = fit(positive, negative)
    hog.setSVMDetector(detector)
    evaluate(hog, rows)
    if not any(row[2] == "val" for row in rows):
        print("검증 사진이 없어 인식 성능은 아직 측정하지 않았습니다.")
    folder = args.data / "models"
    folder.mkdir(parents=True, exist_ok=True)
    name = "hand-preview" if getattr(args, "preview", False) else "hand"
    target = folder / f"{name}-{time.strftime('%Y%m%d-%H%M%S')}-{uuid4().hex[:6]}.npy"
    with target.open("xb") as file:
        np.save(file, detector, allow_pickle=False)
    print(f"모델: {target}")


def test_model(args):
    rows, counts = load_dataset(args)
    require_photos(counts, args.cameras, ("val",))
    hog = make_hog()
    hog.setSVMDetector(np.load(args.model, allow_pickle=False))
    evaluate(hog, rows)


def guided_capture(args):
    args.source = None
    session = time.strftime("guided-%Y%m%d-%H%M%S")
    for split, target in (("train", 12), ("val", 5)):
        args.session = f"{session}-{split}"
        for person in PEOPLE:
            directory = args.data / person / args.camera / split
            saved = sum(path.with_suffix(".jpg").is_file() for path in directory.glob("*/*.json"))
            if saved >= target:
                print(f"{split} {person}: 이미 {saved}장")
                continue
            label = "손 없는 작업대" if person == "no_hand" else f"{person[1:]}번 사람 손"
            kind = "학습용" if split == "train" else "검증용(자세를 바꿔 새로 촬영)"
            response = input(f"{kind} {label} · {saved}/{target}장. Enter: 촬영, Q: 중단 ")
            if response.strip().lower() == "q":
                return
            args.person, args.split = person, split
            args.limit = target - saved
            if camera_window(args) < args.limit:
                print("여기까지 저장했습니다. 같은 명령을 다시 실행하면 부족한 곳부터 이어집니다.")
                return
    args.cameras = [args.camera]
    if (
        input("촬영을 완료했습니다. 바로 학습하고 검증하려면 Enter, 끝내려면 Q: ").strip().lower()
        != "q"
    ):
        train(args)


def source_feed(args):
    sys.path.insert(0, str(args.repo))
    from spikes.detect import CAM_PAIRS, DEVICES_YAML, Feed, _read_yaml, default_sources

    slot = CAMERAS[args.camera]
    sources = default_sources(_read_yaml(DEVICES_YAML), _read_yaml(CAM_PAIRS))
    return Feed(slot, args.source or sources[slot])


def open_hand_landmarker(repo):
    sys.path.insert(0, str(repo))
    from mediapipe.tasks.python import BaseOptions, vision

    from app.ui.ai import model_path

    path = model_path("hand")
    if path is None:
        raise ValueError("손 모델이 없습니다. 한방 2-4에서 MediaPipe 모델을 받으세요.")
    return vision.HandLandmarker.create_from_options(
        vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=str(path)),
            num_hands=2,
            min_hand_detection_confidence=0.65,
            min_hand_presence_confidence=0.65,
        )
    )


def joint_pose(hand, side):
    if side not in {"left", "right"}:
        return "unsure"
    wrist, index, little = hand[0], hand[5], hand[17]
    ax, ay = index.x - wrist.x, index.y - wrist.y
    bx, by = little.x - wrist.x, little.y - wrist.y
    length = np.hypot(ax, ay) * np.hypot(bx, by)
    if length < 1e-8:
        return "unsure"
    signed_area = (ax * by - ay * bx) / length
    if abs(signed_area) < 0.08:
        return "unsure"
    if side == "left":
        signed_area = -signed_area
    return "back" if signed_area > 0 else "palm"


def landmark_hands(landmarker, frame):
    import mediapipe as mp

    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    results = landmarker.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
    height, width = frame.shape[:2]
    found = []
    for hand, categories in zip(results.hand_landmarks, results.handedness, strict=True):
        left = max(0, int(min(point.x for point in hand) * width) - 8)
        top = max(0, int(min(point.y for point in hand) * height) - 8)
        right = min(width, int(max(point.x for point in hand) * width) + 8)
        bottom = min(height, int(max(point.y for point in hand) * height) + 8)
        if right > left and bottom > top:
            category = categories[0] if categories else None
            side = (
                category.category_name.lower() if category and category.score >= 0.75 else "unknown"
            )
            found.append(((left, top, right - left, bottom - top), side, joint_pose(hand, side)))
    return found


def camera_landmark_hands(landmarker, frame, camera):
    if camera != "top":
        return landmark_hands(landmarker, frame)
    height = frame.shape[0]
    rotated = landmark_hands(landmarker, cv2.rotate(frame, cv2.ROTATE_90_CLOCKWISE))
    if not rotated:
        return landmark_hands(landmarker, frame)
    return [
        ((y, height - x - width, box_height, width), side, pose)
        for (x, y, width, box_height), side, pose in rotated
    ]


def camera_landmark_boxes(landmarker, frame, camera):
    return [box for box, _, _ in camera_landmark_hands(landmarker, frame, camera)]


def orientation_feature(hog, frame, box):
    return features(hog, square(frame, box))


def orientation_prediction(feature, detector):
    score = float(feature @ detector[:-1] + detector[-1])
    if abs(score) < 0.35:
        return "unsure"
    return "palm" if score > 0 else "back"


def hand_labels(hands, poses, histories):
    counts = Counter(side for _, side in hands)
    for side, history in histories.items():
        if counts[side] != 1:
            history.clear()
    labels = []
    for (box, side), pose in zip(hands, poses, strict=True):
        if side not in histories or counts[side] != 1:
            labels.append((box, "SIDE UNSURE" + (f" / {pose.upper()}" if pose else "")))
            continue
        label = side.upper()
        if pose:
            history = histories[side]
            history.append(pose)
            stable = len(history) == history.maxlen and len(set(history)) == 1
            label += f" / {pose.upper() if stable else 'UNSURE'}"
        labels.append((box, label))
    return labels


def orientation_frames(path):
    clip = cv2.VideoCapture(str(path))
    if not clip.isOpened():
        clip.release()
        raise ValueError(f"영상을 읽을 수 없습니다: {path}")
    try:
        stride = max(1, round((clip.get(cv2.CAP_PROP_FPS) or 10) / 2))
        index = 0
        while True:
            ok, frame = clip.read()
            if not ok:
                break
            if index % stride == 0:
                yield frame
            index += 1
    finally:
        clip.release()


def train_orientation(args):
    root = args.data / "orientation-videos"
    clips = sorted(root.glob("p0[1-4]/top/*/*/*.avi"))
    groups = {(clip.parent.parent.name, clip.parent.name) for clip in clips}
    missing = [
        (split, label)
        for split in ("train", "val")
        for label in ORIENTATIONS
        if (split, label) not in groups
    ]
    if missing:
        raise ValueError(
            "아직 없는 영상: " + ", ".join(f"{split}/{label}" for split, label in missing)
        )
    hog = make_hog()
    both_same = {Path(path).resolve() for path in args.both_same}
    if both_same - {clip.resolve() for clip in clips}:
        raise ValueError("양손 방향이 같다고 표시한 영상이 촬영 폴더에 없습니다.")
    training = {label: [] for label in ORIENTATIONS}
    validation = []
    with open_hand_landmarker(args.repo) as landmarker:
        for clip in clips:
            split, label = clip.parent.parent.name, clip.parent.name
            if split not in {"train", "val"} or label not in ORIENTATIONS:
                continue
            total = accepted = 0
            same_direction = clip.resolve() in both_same
            for frame in orientation_frames(clip):
                total += 1
                found = camera_landmark_boxes(landmarker, frame, "top")
                use = found if same_direction or len(found) == 1 else []
                extracted = [orientation_feature(hog, frame, box) for box in use]
                accepted += len(extracted)
                if split == "val":
                    validation.extend((label, feature) for feature in (extracted or [None]))
                else:
                    training[label].extend(extracted)
            print(
                f"{clip.relative_to(root)}: 영상 프레임 {total}장, 사용한 손 {accepted}개",
                flush=True,
            )
    if min(map(len, training.values())) < 5:
        raise ValueError("학습 영상에서 손이 보이는 프레임이 손바닥·손등 각각 5장 이상 필요합니다.")
    detector = fit(training["palm"], training["back"])
    counts = Counter()
    for label, feature in validation:
        result = orientation_prediction(feature, detector) if feature is not None else "unsure"
        counts[label, result] += 1
    for label in ORIENTATIONS:
        print(
            f"{label}: "
            + ", ".join(f"{result} {counts[label, result]}" for result in (*ORIENTATIONS, "unsure"))
        )
    folder = args.data / "models"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"orientation-{time.strftime('%Y%m%d-%H%M%S')}-{uuid4().hex[:6]}.npy"
    with path.open("xb") as file:
        np.save(file, detector, allow_pickle=False)
    print(f"자세 시험 모델: {path}")


def camera_window(args):
    saved = 0
    hog = None
    landmarker = None
    orientation = None
    histories = {side: deque(maxlen=5) for side in ("left", "right")}
    last_timestamp = None
    labels = []
    if args.command == "view":
        if args.model:
            hog = make_hog()
            hog.setSVMDetector(np.load(args.model, allow_pickle=False))
        else:
            landmarker = open_hand_landmarker(args.repo)
            if args.orientation_model:
                orientation = np.load(args.orientation_model, allow_pickle=False)
                pose_hog = make_hog()
    feed = source_feed(args)
    try:
        if feed.open() != "연결됨":
            raise ValueError(f"{args.camera}: {feed.error or feed.status}")
        print("Q 또는 Esc: 종료 / S: 촬영 후 손 네모 선택 / Enter: 저장", flush=True)
        cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
        waiting = np.zeros((240, 480, 3), np.uint8)
        cv2.putText(
            waiting,
            "Waiting for camera...",
            (24, 80),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (255, 255, 255),
            2,
        )
        cv2.imshow(WINDOW, waiting)
        last_shown = time.monotonic()
        while cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) >= 1:
            frame, timestamp = feed.latest()
            if frame is None or time.time() - timestamp > 2:
                if time.monotonic() - last_shown > 8:
                    raise ValueError(f"{args.camera} 영상이 들어오지 않습니다.")
                if cv2.waitKey(30) & 255 in (27, ord("q")):
                    break
                continue
            last_shown = time.monotonic()
            display = frame.copy()
            if args.command == "view":
                if timestamp != last_timestamp:
                    last_timestamp = timestamp
                    if landmarker is None:
                        labels = [(box, "HAND") for box in boxes(hog, frame)]
                    else:
                        hands = camera_landmark_hands(landmarker, frame, args.camera)
                        if args.joint_pose:
                            poses = [pose for _, _, pose in hands]
                        elif orientation is not None:
                            poses = [
                                orientation_prediction(
                                    orientation_feature(pose_hog, frame, box), orientation
                                )
                                for box, _, _ in hands
                            ]
                        else:
                            poses = [None] * len(hands)
                        labels = hand_labels(
                            [(box, side) for box, side, _ in hands], poses, histories
                        )
                for (x, y, w, h), label in labels:
                    cv2.rectangle(display, (x, y), (x + w, y + h), (0, 255, 0), 2)
                    cv2.putText(
                        display,
                        label,
                        (x, max(48, y - 6)),
                        cv2.FONT_HERSHEY_SIMPLEX,
                        0.55,
                        (0, 255, 0),
                        2,
                    )
                status = f"HANDS: {len(labels)}" if labels else "NO HAND"
            else:
                status = f"{args.person} / {args.split} / S: Save"
            cv2.putText(
                display,
                f"{args.camera}: {status}",
                (12, 28),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.65,
                (0, 255, 255),
                2,
            )
            cv2.imshow(WINDOW, display)
            key = cv2.waitKey(30) & 255
            if key in (27, ord("q")):
                break
            if key == ord("s") and args.command != "view":
                if args.person == "no_hand":
                    save_frame(args, frame, None)
                    saved += 1
                else:
                    box = cv2.selectROI(WINDOW, frame, showCrosshair=True, fromCenter=False)
                    if min(box[2:]) >= 8:
                        save_frame(args, frame, tuple(int(n) for n in box))
                        saved += 1
                    else:
                        print("저장 취소 또는 손 박스가 너무 작습니다.", flush=True)
                if getattr(args, "limit", None):
                    print(f"이번 단계: {saved}/{args.limit}장", flush=True)
                    if saved >= args.limit:
                        break
    finally:
        feed.close()
        if landmarker is not None:
            landmarker.close()
        cv2.destroyAllWindows()
    return saved


def review_clip(args, path):
    clip = cv2.VideoCapture(str(path))
    if not clip.isOpened():
        clip.release()
        raise ValueError(f"영상을 읽을 수 없습니다: {path}")
    stride = max(1, round((clip.get(cv2.CAP_PROP_FPS) or 10) / 2))
    previous = None
    index = 0
    try:
        while True:
            ok, frame = clip.read()
            if not ok:
                break
            index += 1
            if (index - 1) % stride:
                continue
            small = cv2.resize(cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY), (96, 72))
            if previous is not None and cv2.absdiff(previous, small).mean() < 1.5:
                continue
            previous = small
            if args.person == "no_hand":
                save_frame(args, frame, None)
                continue
            print("손을 네모로 선택하고 Enter. 빈 선택은 건너뜁니다.", flush=True)
            box = cv2.selectROI(WINDOW, frame, showCrosshair=True, fromCenter=False)
            if min(box[2:]) >= 8:
                save_frame(args, frame, tuple(int(n) for n in box))
    finally:
        clip.release()


def video_capture(args):
    feed = source_feed(args)
    writer = None
    path = None
    args.session = f"video-{args.split}-{uuid4().hex[:8]}"
    folder = args.data / "videos" / args.person / args.camera / args.split
    video_window = "Thursday video - " + args.person
    if args.orientation:
        folder = (
            args.data
            / "orientation-videos"
            / args.person
            / args.camera
            / args.split
            / args.orientation
        )
        video_window += f" - {args.orientation}"
    clicked = False

    def click_record(event, x, y, flags, param):
        nonlocal clicked
        if event == cv2.EVENT_LBUTTONUP and 10 <= x <= 245 and 8 <= y <= 52:
            clicked = True

    try:
        if feed.open() != "연결됨":
            raise ValueError(f"{args.camera}: {feed.error or feed.status}")
        print("R: 녹화 시작 / R: 녹화 종료 후 프레임 확인 / Q: 종료", flush=True)
        cv2.namedWindow(video_window, cv2.WINDOW_NORMAL)
        cv2.imshow(video_window, np.zeros((240, 480, 3), np.uint8))
        cv2.setMouseCallback(video_window, click_record)
        latest = time.monotonic()
        next_frame = 0.0
        while cv2.getWindowProperty(video_window, cv2.WND_PROP_VISIBLE) >= 1:
            frame, timestamp = feed.latest()
            key = cv2.waitKey(25) & 255
            if key in (27, ord("q")):
                break
            if frame is None or time.time() - timestamp > 2:
                if time.monotonic() - latest > 8:
                    raise ValueError("카메라 영상이 들어오지 않습니다.")
                continue
            latest = time.monotonic()
            if key in (ord("r"), ord("R")) or clicked:
                clicked = False
                if writer is not None:
                    break
                folder.mkdir(parents=True, exist_ok=True)
                path = folder / f"{args.session}.avi"
                writer = cv2.VideoWriter(
                    str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10, frame.shape[1::-1]
                )
                if not writer.isOpened():
                    raise ValueError(f"영상 저장을 시작하지 못했습니다: {path}")
            if writer is not None and latest >= next_frame:
                writer.write(frame)
                next_frame = latest + 0.1
            display = frame.copy()
            status = "REC - CLICK TO STOP" if writer is not None else "CLICK TO RECORD"
            color = (30, 30, 180) if writer is not None else (10, 100, 30)
            cv2.rectangle(display, (10, 8), (245, 52), color, -1)
            cv2.putText(
                display, status, (19, 36), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 2
            )
            if args.orientation:
                cv2.putText(
                    display,
                    f"{args.orientation.upper()} / {args.person} / {args.split}",
                    (19, 80),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.7,
                    (0, 255, 255),
                    2,
                )
            cv2.imshow(video_window, display)
    finally:
        if writer is not None:
            writer.release()
        feed.close()
        cv2.destroyAllWindows()
    if path is not None:
        print(f"영상: {path}", flush=True)
        if not args.orientation:
            try:
                review_clip(args, path)
            finally:
                cv2.destroyAllWindows()
    return path


def orientation_guide(args):
    args.camera = "top"
    args.source = None
    for split in ("train", "val"):
        for label in ORIENTATIONS:
            args.split, args.orientation = split, label
            folder = args.data / "orientation-videos" / args.person / args.camera / split / label
            if any(folder.glob("*.avi")):
                continue
            print(
                f"{args.person}: {split} / {label}. 준비되면 창의 녹화 버튼을 누르세요.", flush=True
            )
            if video_capture(args) is None:
                return
    print("이 사람의 손바닥·손등 학습/검증 영상 촬영을 마쳤습니다.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--data", type=Path, default=Path.home() / "Thursday-hand-data")
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("capture", "video", "view"):
        sub = commands.add_parser(command)
        sub.add_argument("--camera", choices=CAMERAS, required=True)
        sub.add_argument("--source", help="예: usb@4.4.4 또는 hp60c:1")
        if command in {"capture", "video"}:
            sub.add_argument("--person", choices=PEOPLE, required=True)
            sub.add_argument("--split", choices=("train", "val"), required=True)
            if command == "capture":
                sub.add_argument("--session", required=True)
            else:
                sub.add_argument("--orientation", choices=ORIENTATIONS)
        else:
            sub.add_argument(
                "--model", type=Path, help="직접 학습한 모델을 지정. 생략 시 MediaPipe"
            )
            sub.add_argument("--orientation-model", type=Path)
            sub.add_argument(
                "--joint-pose", action="store_true", help="손 관절 배치로 손바닥·손등 표시"
            )
    guide = commands.add_parser("guide")
    guide.add_argument("--camera", choices=CAMERAS, default="top")
    orientation = commands.add_parser("train-orientation")
    orientation.add_argument(
        "--both-same",
        type=Path,
        action="append",
        default=[],
        help="두 손이 같은 방향으로 촬영됐다고 확인한 영상. 여러 번 지정 가능.",
    )
    pose_guide = commands.add_parser("orientation-guide")
    pose_guide.add_argument("--person", choices=PEOPLE[:-1], required=True)
    for command in ("train", "test"):
        sub = commands.add_parser(command)
        sub.add_argument("--cameras", nargs="+", choices=CAMERAS, default=["top"])
        if command == "test":
            sub.add_argument("--model", required=True, type=Path)
        else:
            sub.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    if (
        args.command == "video"
        and args.orientation
        and (args.camera != "top" or args.person == "no_hand")
    ):
        parser.error("손바닥·손등 촬영은 상단 카메라와 p01~p04를 선택하세요.")
    if args.command == "view" and args.orientation_model and (args.model or args.camera != "top"):
        parser.error("자세 모델은 상단 카메라의 MediaPipe 인식과 함께 사용하세요.")
    if (
        args.command == "view"
        and args.joint_pose
        and (args.model or args.orientation_model or args.camera != "top")
    ):
        parser.error("관절 자세 판정은 상단 카메라의 MediaPipe로 단독 실행하세요.")
    if args.command == "capture" and not (
        args.session.isascii() and args.session.replace("-", "").replace("_", "").isalnum()
    ):
        parser.error("촬영 묶음 이름은 영문, 숫자, -, _로 입력하세요.")
    try:
        action = {
            "train": train,
            "test": test_model,
            "guide": guided_capture,
            "video": video_capture,
            "train-orientation": train_orientation,
            "orientation-guide": orientation_guide,
        }
        action.get(args.command, camera_window)(args)
    except (ValueError, OSError, EOFError, cv2.error) as exc:
        parser.exit(1, f"오류: {exc}\n")


if __name__ == "__main__":
    main()
