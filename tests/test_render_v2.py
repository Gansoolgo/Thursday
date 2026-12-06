"""한방 v2 그림 넣어 내보내기 · 내려받기 (app/vision/render.py · app/ui/v2/downloads.py, WBS 2.10).

완료 조건: 그림 넣은 MP4 프레임 수가 원본과 같음, 원본은 그대로.
녹화는 실제 Recorder 로 가짜 장치 모음에서 만든다. 장치에는 접근하지 않는다.
"""

import hashlib
import json
import time
import zipfile
from datetime import datetime
from pathlib import Path

import numpy as np
import pytest
from starlette.testclient import TestClient

from app.core import brain as br
from app.core import recorder as rc
from app.core.config_v2 import from_dict
from app.ui.v2 import downloads as dl
from app.ui.v2 import runtime, server
from app.vision import overlay, render

cv2 = pytest.importorskip("cv2")
GB = 10**9
W, H = 64, 48
CFG = from_dict(None)
ORIGIN = "http://127.0.0.1:8502"


class FakeHub:
    def __init__(self, cams=("top", "left", "right", "side")):
        self.connected = set(cams)
        self.n = 0

    def cam(self, slot):
        return object() if slot in self.connected else None

    def frame(self, slot):
        if slot not in self.connected:
            return None, None
        self.n += 1
        return np.full((H, W, 3), 40, np.uint8), None

    def frame_time(self, slot):
        return time.time()  # 녹화기의 wall 과 같은 시계 (멈춘 카메라 사진 거절이 보는 시계)


class Clock:
    t = 1000.0

    def __call__(self):
        return self.t


def make_builder():
    """위 카메라 64x48 화면 전체가 매트(0~580 x 0~420 mm)인 보정."""
    h = np.diag([580 / W, 420 / H, 1.0])
    return overlay.OverlayBuilder(overlay.load_slot_specs(), h, (W, H))


def record(root, n=4, hands=lambda: [(32, 24)], world=lambda: None, when=(2026, 12, 6, 15, 0, 0)):
    clock = Clock()
    r = rc.Recorder(
        FakeHub(),
        root=root,
        photos_dir=root.parent / "photos",
        fps=10,
        free_bytes=lambda p: 50 * GB,
        thread=False,
        clock=clock,
        now=lambda: datetime(*when),
        hands=hands,
        world=world,
    )
    assert r.start()["ok"]
    for _ in range(n):
        clock.t += 0.1
        r.tick()
    return r.stop(), r


def frames_of(path):
    cap = cv2.VideoCapture(str(path))
    out = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        out.append(f)
    cap.release()
    return out


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


# ---------------- 도형 그리기 ----------------
def blank():
    return np.zeros((120, 160, 3), np.uint8)


def test_each_shape_kind_changes_pixels():
    shapes = {
        "zone": {"kind": "zone", "points": [[0.1, 0.1], [0.9, 0.1], [0.9, 0.9], [0.1, 0.9]]},
        "slot": {
            "kind": "slot",
            "id": "S1",
            "state": "full",
            "label": "S1",
            "points": [[0.2, 0.2], [0.4, 0.2], [0.4, 0.4], [0.2, 0.4]],
        },  # fmt: skip
        "hand": {"kind": "hand", "center": [0.5, 0.5], "radius": 0.1, "state": "stop"},
    }
    for name, s in shapes.items():
        img = render.draw_shapes(blank(), [s])
        assert img.any(), name


def test_hand_inside_zone_is_red_and_outside_is_sky_blue():
    stop = render.draw_shapes(
        blank(), [{"kind": "hand", "center": [0.5, 0.5], "radius": 0.1, "state": "stop"}]
    )
    safe = render.draw_shapes(
        blank(), [{"kind": "hand", "center": [0.5, 0.5], "radius": 0.1, "state": "safe"}]
    )
    px = stop[60, 80 + 16]  # 원 둘레(반지름 16)
    assert px[2] > px[0]  # BGR: 빨강이 파랑보다 세다
    ring = safe[60, 80 + 16]
    assert ring[0] > ring[2]  # 하늘색: 파랑 채널이 더 세다


def test_broken_shapes_are_skipped_not_fatal():
    img = render.draw_shapes(
        blank(),
        [
            {"kind": "unknown"},
            {"kind": "hand", "center": "x"},
            {"kind": "slot", "points": None},
            None,
        ],
    )
    assert not img.any()  # 깨진 도형은 건너뛴다 (그릴 것이 없다)


def test_slot_states_look_different():
    pts = [[0.2, 0.2], [0.6, 0.2], [0.6, 0.6], [0.2, 0.6]]
    out = {}
    for st in ("empty", "full", "target", "unknown", "unsure"):
        out[st] = render.draw_shapes(
            blank(), [{"kind": "slot", "points": pts, "state": st, "id": "S"}]
        )
    keys = {st: hashlib.sha256(a.tobytes()).hexdigest() for st, a in out.items()}
    assert len(set(keys.values())) == 5


# ---------------- 그림 넣은 영상 ----------------
def test_rendered_video_has_same_frame_count_and_original_is_untouched(tmp_path):
    meta, _ = record(tmp_path / "rec", n=6)
    d = tmp_path / "rec" / meta["dir"]
    before = {p.name: sha(p) for p in d.iterdir()}
    out = tmp_path / "out" / "x-overlay.mp4"
    n = render.render_video(d / "top.mp4", d / "frames.jsonl", make_builder(), out)
    assert n == 6 == len(frames_of(d / "top.mp4")) == len(frames_of(out))
    assert {p.name: sha(p) for p in d.iterdir()} == before  # 원본은 그대로
    assert sorted(p.name for p in d.iterdir()) == [
        "frames.jsonl", "left.mp4", "meta.json", "right.mp4", "top.mp4",
    ]  # fmt: skip


def test_rendered_video_really_has_the_drawing_and_original_does_not(tmp_path):
    meta, _ = record(tmp_path / "rec", n=3)  # 손이 화면 한가운데 = 작업 구역 안
    d = tmp_path / "rec" / meta["dir"]
    out = tmp_path / "o.mp4"
    render.render_video(d / "top.mp4", d / "frames.jsonl", make_builder(), out)
    orig, drawn = frames_of(d / "top.mp4"), frames_of(out)
    assert np.abs(orig[0].astype(int) - 40).max() < 12  # 원본은 밋밋한 그림 그대로
    assert np.abs(drawn[0].astype(int) - orig[0].astype(int)).max() > 60  # 그림이 들어갔다


def test_frame_without_a_json_line_is_kept_without_drawing(tmp_path):
    meta, _ = record(tmp_path / "rec", n=3)
    d = tmp_path / "rec" / meta["dir"]
    rows = (d / "frames.jsonl").read_text(encoding="utf-8").splitlines()
    cut = tmp_path / "cut.jsonl"
    cut.write_text("\n".join([rows[0], "깨진 줄", rows[2]]) + "\n", encoding="utf-8")
    out = tmp_path / "o.mp4"
    n = render.render_video(d / "top.mp4", cut, make_builder(), out)
    drawn, orig = frames_of(out), frames_of(d / "top.mp4")
    assert n == 3 == len(drawn)
    assert (
        np.abs(drawn[1].astype(int) - orig[1].astype(int)).max() < 12
    )  # 줄이 없는 프레임은 그림 없음
    assert np.abs(drawn[0].astype(int) - orig[0].astype(int)).max() > 60


def test_render_refuses_to_overwrite_the_original(tmp_path):
    meta, _ = record(tmp_path / "rec", n=1)
    d = tmp_path / "rec" / meta["dir"]
    with pytest.raises(ValueError):
        render.render_video(d / "top.mp4", d / "frames.jsonl", make_builder(), d / "top.mp4")


def test_world_state_slots_are_redrawn_from_the_json_line(tmp_path):
    ws = {"valid": True, "slots": {"S1": {"occupied_by": "A"}}, "objects": []}
    meta, _ = record(tmp_path / "rec", n=1, hands=lambda: [], world=lambda: ws)
    d = tmp_path / "rec" / meta["dir"]
    line = json.loads((d / "frames.jsonl").read_text(encoding="utf-8").splitlines()[0])
    shapes = render.shapes_for_line(make_builder(), line)
    s1 = next(s for s in shapes if s.get("id") == "S1")
    assert s1["state"] == "full"  # 녹화 때 남긴 World State 로 같은 도형이 다시 나온다


# ---------------- 사진 ----------------
def test_rendered_photo_keeps_original_png(tmp_path):
    r = rc.Recorder(
        FakeHub(), root=tmp_path / "rec", photos_dir=tmp_path / "ph", free_bytes=lambda p: 50 * GB,
        hands=lambda: [(32, 24)], thread=False,
    )  # fmt: skip
    res = r.photo()
    before = sha(res["png"])
    out = tmp_path / "o.png"
    render.render_photo(Path(res["png"]), Path(res["json"]), make_builder(), out)
    assert sha(res["png"]) == before
    a = cv2.imread(res["png"]).astype(int)
    b = cv2.imread(str(out)).astype(int)
    assert a.shape == b.shape and np.abs(a - b).max() > 60
    with pytest.raises(ValueError):
        render.render_photo(Path(res["png"]), Path(res["json"]), make_builder(), Path(res["png"]))


# ---------------- 원본 zip ----------------
def test_original_zip_has_the_recorded_files_only(tmp_path):
    meta, _ = record(tmp_path / "rec", n=2)
    d = tmp_path / "rec" / meta["dir"]
    z = tmp_path / "o.zip"
    names = render.pack_original(d, z)
    assert sorted(names) == ["frames.jsonl", "left.mp4", "meta.json", "right.mp4", "top.mp4"]
    with zipfile.ZipFile(z) as f:
        assert sorted(f.namelist()) == sorted(f"{meta['dir']}/{n}" for n in names)
        assert f.read(f"{meta['dir']}/top.mp4") == (d / "top.mp4").read_bytes()
        assert not any("side" in n or "gesture" in n for n in f.namelist())


# ---------------- 내려받을 파일 만들기 ----------------
def make_dl(tmp_path):
    return dl.Downloads(tmp_path / "rec", tmp_path / "ph", tmp_path / "exp", make_builder)


def test_name_validation_rejects_paths():
    for bad in ("..", "../x", "a/b", "", "20261206", "20261206-150000/..", "x" * 40):
        assert not dl.valid_name(bad), bad
    assert dl.valid_name("20261206-150000") and dl.valid_name("20261206-150000-2")


def test_lists_newest_first_and_marks_a_recording_in_progress(tmp_path):
    record(tmp_path / "rec", n=1, when=(2026, 12, 6, 15, 0, 0))
    record(tmp_path / "rec", n=1, when=(2026, 12, 6, 16, 0, 0))
    clock = Clock()
    live = rc.Recorder(
        FakeHub(), root=tmp_path / "rec", free_bytes=lambda p: 50 * GB, thread=False, clock=clock,
        now=lambda: datetime(2026, 12, 6, 17, 0, 0),
    )  # fmt: skip
    live.start()
    (tmp_path / "rec" / "not-a-recording").mkdir()
    rows = make_dl(tmp_path).list_recordings()
    assert [r["name"] for r in rows] == ["20261206-170000", "20261206-160000", "20261206-150000"]
    assert [r["recording"] for r in rows] == [True, False, False]
    assert rows[1]["frames"] == {"top": 1, "left": 1, "right": 1}
    live.stop()


def test_downloading_a_recording_in_progress_is_refused(tmp_path):
    live = rc.Recorder(
        FakeHub(), root=tmp_path / "rec", free_bytes=lambda p: 50 * GB, thread=False,
        now=lambda: datetime(2026, 12, 6, 17, 0, 0),
    )  # fmt: skip
    live.start()
    for fn in (make_dl(tmp_path).original_zip, make_dl(tmp_path).overlay_video):
        with pytest.raises(dl.DownloadError) as e:
            fn("20261206-170000")
        assert e.value.status == 409
    live.stop()


def test_download_errors_have_status_codes(tmp_path):
    d = make_dl(tmp_path)
    with pytest.raises(dl.DownloadError) as e:
        d.original_zip("../etc")
    assert e.value.status == 400
    with pytest.raises(dl.DownloadError) as e:
        d.original_zip("20200101-000000")
    assert e.value.status == 404
    with pytest.raises(dl.DownloadError) as e:
        d.overlay_photo("20200101-000000")
    assert e.value.status == 404


def test_overlay_video_is_made_under_exports_and_original_stays(tmp_path):
    meta, _ = record(tmp_path / "rec", n=3)
    d = make_dl(tmp_path)
    out = d.overlay_video(meta["dir"])
    assert out.parent == tmp_path / "exp" and out.name == f"{meta['dir']}-overlay.mp4"
    assert len(frames_of(out)) == 3
    assert not list((tmp_path / "rec" / meta["dir"]).glob("*overlay*"))
    assert not list((tmp_path / "exp").glob(".tmp-*"))  # 임시 파일은 남지 않는다


# ---------------- 서버 길 ----------------
@pytest.fixture
def served(tmp_path):
    hub = runtime.build_mock_hub(CFG)
    brain = br.Brain(
        hub,
        br.Parts(
            plan=lambda t, c: {"plan": None, "raw": "", "ms": 0},
            gate=lambda *a, **k: {"ok": True, "reasons": []},
            run_steps=lambda *a, **k: [],
            context=lambda: {},
            world_state=lambda: None,
        ),
        config=CFG,
    )
    meta, _ = record(tmp_path / "rec", n=3)
    r = rc.Recorder(
        FakeHub(), root=tmp_path / "rec", photos_dir=tmp_path / "ph", free_bytes=lambda p: 50 * GB,
        hands=lambda: [(32, 24)], thread=False, now=lambda: datetime(2026, 12, 6, 15, 5, 0),
    )  # fmt: skip
    photo = r.photo()
    app = server.create_app(
        brain, CFG, tick_s=None, overlay_builder=make_builder(),
        recordings_dir=tmp_path / "rec", photos_dir=tmp_path / "ph", exports_dir=tmp_path / "exp",
    )  # fmt: skip
    with TestClient(app, base_url=ORIGIN) as c:
        yield c, meta["dir"], Path(photo["png"]).stem, tmp_path
    hub.close()


def test_server_lists_recordings_and_photos(served):
    c, name, photo, _ = served
    body = c.get("/api/recordings").json()
    assert [r["name"] for r in body["recordings"]] == [name]
    assert [p["name"] for p in body["photos"]] == [photo]


def test_server_serves_original_zip_and_overlay_files(served):
    c, name, photo, tmp = served
    r = c.get(f"/api/recordings/{name}/original.zip")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert "attachment" in r.headers["content-disposition"] and r.content[:2] == b"PK"
    v = c.get(f"/api/recordings/{name}/overlay.mp4")
    assert (
        v.status_code == 200 and v.headers["content-type"] == "video/mp4" and len(v.content) > 100
    )
    p = c.get(f"/api/photos/{photo}/overlay.png")
    assert p.status_code == 200 and p.content[:4] == b"\x89PNG"
    assert c.get(f"/api/photos/{photo}/original.png").status_code == 200
    j = c.get(f"/api/photos/{photo}/original.json").json()
    assert j["camera"] == "top"
    assert (tmp / "exp" / f"{name}-overlay.mp4").exists()


def test_server_download_errors(served):
    c, name, photo, _ = served
    assert c.get("/api/recordings/20200101-000000/original.zip").status_code == 404
    assert c.get("/api/recordings/abc/original.zip").status_code == 400
    assert c.get("/api/photos/abc/original.png").status_code == 400
    assert c.get(f"/api/photos/{photo}/secret.txt").status_code == 404
    assert "error" in c.get("/api/recordings/abc/original.zip").json()


def test_server_download_is_refused_from_other_sites(served):
    c, name, photo, _ = served
    cross = {"sec-fetch-site": "cross-site"}
    urls = [
        "/api/recordings",
        f"/api/recordings/{name}/original.zip",
        f"/api/recordings/{name}/overlay.mp4",
        f"/api/photos/{photo}/original.png",
    ]
    for url in urls:
        assert c.get(url, headers=cross).status_code == 403, url


def test_download_ui_is_wired_and_safe():
    static = Path(server.STATIC_DIR)
    html = (static / "index.html").read_text(encoding="utf-8")
    js = (static / "log.js").read_text(encoding="utf-8")
    assert 'id="dl-recordings"' in html and 'id="dl-photos"' in html
    assert "/api/recordings" in js and "original.zip" in js and "overlay.mp4" in js
    assert "innerHTML" not in js and "eval(" not in js


# ---------------- 코덱스 리뷰 R5 (B2) ----------------
def _korean_font_available() -> bool:
    return render._load_font(16) is not None


@pytest.mark.skipif(not _korean_font_available(), reason="한글 글꼴 또는 PIL 이 없음")
def test_r5_notes_are_drawn_like_on_the_screen():
    """[R5-F12] 화면에 있던 글 안내(보정 없음 · 칸 상태 모름)가 내보낸 그림에도 남는다."""
    note = {"kind": "note", "pos": [0.02, 0.05], "text": "칸 상태 모름", "state": "warn"}
    assert render.draw_shapes(blank(), [note]).any()


def test_r5_out_of_range_coordinates_skip_only_that_shape():
    """[R5-F14] 좌표가 OpenCV 범위를 벗어난 도형 하나가 내보내기 전체를 멈추지 않는다."""
    bad = {"kind": "hand", "center": [1e10, 0.1], "radius": 0.03, "state": "safe"}
    good = {"kind": "hand", "center": [0.5, 0.5], "radius": 0.03, "state": "safe"}
    img = render.draw_shapes(blank(), [bad, good])
    assert img.any()


def test_r5_broken_jsonl_lines_only_lose_that_line(tmp_path):
    """[R5-F11] 최상위가 null · 숫자인 줄 · 깨진 글자 줄은 그 줄만 건너뛴다."""
    p = tmp_path / "frames.jsonl"
    good0 = b'{"frames": {"top": 0}, "hands": []}\n'
    good2 = b'{"frames": {"top": 2}, "hands": []}\n'
    p.write_bytes(good0 + b"null\n7\n" + b"\xff\xfe broken\n" + good2)
    assert sorted(render.read_lines(p)) == [0, 2]


def test_r5_export_never_writes_over_the_json_either(tmp_path):
    """[R5-F10] 출력 경로가 원본 사진 JSON · 영상 frames.jsonl 과 같으면 쓰기 전에 거절한다."""
    png, js = tmp_path / "a.png", tmp_path / "a.json"
    png.write_bytes(b"x")
    js.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        render.render_photo(png, js, builder=None, out_path=js)
    mp4, jl = tmp_path / "top.mp4", tmp_path / "frames.jsonl"
    mp4.write_bytes(b"x")
    jl.write_text("", encoding="utf-8")
    with pytest.raises(ValueError):
        render.render_video(mp4, jl, builder=None, out_path=jl)
    assert js.read_text(encoding="utf-8") == "{}"


def test_list_marks_broken_recordings(tmp_path):
    """R5 F14(화면): 녹화기가 complete=false 로 적은 녹화는 목록에서 깨짐으로 구분된다."""
    import json

    base = tmp_path / "rec"
    why = "top.mp4 를 닫지 못했어요"
    for name, meta in (
        ("20261206-150000", {"ended": "x", "complete": True, "broken": None}),
        ("20261206-160000", {"ended": "x", "complete": False, "broken": why}),
        ("20261206-170000", {"ended": "x"}),  # complete 가 없는 예전 녹화
    ):
        (base / name).mkdir(parents=True)
        (base / name / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    rows = {r["name"]: r for r in make_dl(tmp_path).list_recordings()}
    assert rows["20261206-150000"]["complete"] is True
    assert rows["20261206-160000"]["complete"] is False
    assert rows["20261206-160000"]["broken"] == why
    assert rows["20261206-170000"]["complete"] is None  # 모름: 깨졌다고 하지 않는다


def test_log_js_shows_broken_recording_warning():
    """R5 F14(화면): 기록 탭은 complete=false 녹화에 깨짐 표시를 붙인다."""
    from pathlib import Path

    js_path = Path(__file__).resolve().parents[1] / "app/ui/v2/static/log.js"
    js = js_path.read_text(encoding="utf-8")
    assert "r.complete === false" in js and "깨진 녹화" in js


def test_r5_export_refuses_a_hard_link_to_the_original(tmp_path):
    """[R5-F10'] 다른 경로여도 같은 파일(하드링크)이면 원본을 덮어쓰지 않는다."""
    import os

    png, js = tmp_path / "a.png", tmp_path / "a.json"
    png.write_bytes(b"x")
    js.write_text("{}", encoding="utf-8")
    link = tmp_path / "out" / "same.png"
    link.parent.mkdir()
    try:
        os.link(js, link)
    except OSError:
        pytest.skip("하드링크를 만들 수 없는 파일 시스템")
    with pytest.raises(ValueError):
        render.render_photo(png, js, builder=None, out_path=link)
    assert js.read_text(encoding="utf-8") == "{}"


def test_r5_notes_without_a_korean_font_leave_a_visible_marker(monkeypatch):
    """[R5-F12'] 한글 글꼴이 없는 환경에서도 안내가 조용히 빠지지 않고 표시가 남는다."""
    monkeypatch.setattr(render, "_load_font", lambda size: None)
    note = {"kind": "note", "pos": [0.02, 0.05], "text": "칸 상태 모름", "state": "warn"}
    assert render.draw_shapes(blank(), [note]).any()
