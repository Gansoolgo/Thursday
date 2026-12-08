"""녹화 · 사진 목록과 내려받을 파일 만들기 (작업 2.10, PRD F14).

화면 서버(`server.py`)가 부르는 순수한 파일 일이다. 로봇 · 카메라에는 접근하지 않는다.

- 원본(zip · PNG · JSON)은 녹화 폴더에서 읽기만 한다.
- 그림 넣은 영상 · 사진은 내려받을 때 `exports/` 아래에 새로 만든다.
  원본에 그림을 굳혀 저장하지 않는다.
- 이름은 날짜 모양(`20261206-150000`, 같은 초면 `-2`)만 받는다. 경로 조각이나 `..` 은 거절한다.
- 녹화 중인 폴더(meta.json 의 ended 가 비어 있음)는 내려받을 수 없다.
- 링크(심볼릭 링크 등)는 따라가지 않는다. 녹화 폴더 · 그 안의 파일 · 사진 파일이 링크이거나
  실제 위치가 저장 폴더 밖이면 없는 것으로 본다 (저장 폴더 밖 파일을 내주지 않게).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from pathlib import Path

from app.vision import render

NAME_RE = re.compile(r"^\d{8}-\d{6}(-\d{1,2})?$")
LIST_LIMIT = 50


class DownloadError(Exception):
    """사람이 읽을 이유가 든 오류. status 는 HTTP 상태."""

    def __init__(self, msg: str, status: int = 400):
        super().__init__(msg)
        self.status = status


def valid_name(name: str) -> bool:
    return bool(NAME_RE.match(name or ""))


def _inside(path: Path, root: Path) -> bool:
    """path 가 링크가 아니고, 실제 위치가 root 바로 아래(또는 그 아래)인가."""
    try:
        if path.is_symlink():
            return False
        real, base = path.resolve(strict=True), root.resolve(strict=True)
    except OSError:
        return False
    return real != base and real.is_relative_to(base)


def _plain_file(path: Path, root: Path) -> bool:
    """링크가 아니고 root 안의 보통 파일인가 (하드 링크는 원본 밖 파일과 같을 수 있어 뺀다)."""
    try:
        return _inside(path, root) and path.is_file() and path.stat().st_nlink <= 1
    except OSError:
        return False


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


class Downloads:
    def __init__(self, recordings: Path, photos: Path, exports: Path, builder_getter):
        self.recordings, self.photos, self.exports = Path(recordings), Path(photos), Path(exports)
        self._builder = builder_getter  # () → OverlayBuilder (그림 넣을 때만 부른다)
        self._lock = threading.Lock()  # 같은 파일을 동시에 만들지 않게

    # ---------- 목록 ----------
    def list_recordings(self) -> list[dict]:
        rows = []
        for d in sorted(self.recordings.glob("*"), reverse=True):
            if not valid_name(d.name) or not d.is_dir() or not _inside(d, self.recordings):
                continue
            mp = d / "meta.json"
            meta = (_read_json(mp) if _plain_file(mp, self.recordings) else None) or {}
            cams = meta.get("cameras")
            if not isinstance(cams, dict):
                cams = {}
            rows.append(
                {
                    "name": d.name,
                    "started": meta.get("started"),
                    "ended": meta.get("ended"),
                    "reason": meta.get("reason"),
                    "seconds": meta.get("seconds"),
                    "frames": {c: v.get("frames") for c, v in cams.items() if isinstance(v, dict)},
                    "recording": bool(meta) and meta.get("ended") is None,
                    # 녹화기가 깨졌다고 적은 녹화(complete=false)는 정상과 구분해 보인다.
                    # complete 가 없는 예전 녹화는 깨졌다고 하지 않는다 (None).
                    "complete": meta.get("complete"),
                    "broken": meta.get("broken"),
                }
            )
            if len(rows) >= LIST_LIMIT:
                break
        return rows

    def list_photos(self) -> list[dict]:
        rows = []
        for p in sorted(self.photos.glob("*.png"), reverse=True):
            js = self.photos / f"{p.stem}.json"
            if not valid_name(p.stem) or not (
                _plain_file(p, self.photos) and _plain_file(js, self.photos)
            ):
                continue
            rec = _read_json(self.photos / f"{p.stem}.json") or {}
            rows.append({"name": p.stem, "taken": rec.get("taken")})
            if len(rows) >= LIST_LIMIT:
                break
        return rows

    # ---------- 녹화 ----------
    def _recording(self, name: str) -> Path:
        if not valid_name(name):
            raise DownloadError("녹화 이름이 올바르지 않아요")
        d = self.recordings / name
        if not d.is_dir() or not _inside(d, self.recordings):
            raise DownloadError("그 녹화가 없어요", 404)
        # 묶어 내줄 원본 파일 중 하나라도 링크 · 폴더 밖이면 통째로 거절한다
        for n in render.ORIGINAL_FILES:
            f = d / n
            if (f.exists() or f.is_symlink()) and not _plain_file(f, d):
                raise DownloadError("그 녹화가 없어요", 404)
        meta = _read_json(d / "meta.json")
        if meta is None or meta.get("ended") is None:
            raise DownloadError("녹화가 아직 끝나지 않았어요. 끝낸 뒤에 내려받아요", 409)
        return d

    def original_zip(self, name: str) -> Path:
        """원본(카메라별 MP4 + frames.jsonl + meta.json)을 묶은 zip."""
        d = self._recording(name)
        out = self.exports / f"{name}-original.zip"
        with self._lock:
            self._atomic(out, lambda tmp: render.pack_original(d, tmp))
        return out

    def overlay_video(self, name: str) -> Path:
        """위 카메라 영상에 인식 결과 그림을 넣은 MP4 (프레임 수는 원본과 같다)."""
        d = self._recording(name)
        if not (d / "top.mp4").is_file():
            raise DownloadError("이 녹화에는 정면 카메라 영상이 없어요", 404)
        out = self.exports / f"{name}-overlay.mp4"
        with self._lock:
            self._atomic(
                out,
                lambda tmp: render.render_video(
                    d / "top.mp4", d / "frames.jsonl", self._builder(), tmp
                ),
            )
        return out

    # ---------- 사진 ----------
    def _photo(self, name: str) -> tuple[Path, Path]:
        if not valid_name(name):
            raise DownloadError("사진 이름이 올바르지 않아요")
        png, js = self.photos / f"{name}.png", self.photos / f"{name}.json"
        if not _plain_file(png, self.photos) or not _plain_file(js, self.photos):
            raise DownloadError("그 사진이 없어요", 404)
        return png, js

    def photo_original(self, name: str) -> Path:
        return self._photo(name)[0]

    def photo_json(self, name: str) -> Path:
        return self._photo(name)[1]

    def overlay_photo(self, name: str) -> Path:
        png, js = self._photo(name)
        out = self.exports / f"{name}-overlay.png"
        with self._lock:
            self._atomic(out, lambda tmp: render.render_photo(png, js, self._builder(), tmp))
        return out

    # ---------- 공통 ----------
    def _atomic(self, out: Path, make) -> None:
        """임시 이름으로 만든 뒤 바꿔 넣는다 (반쯤 쓴 파일을 내려받지 않게)."""
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp: Path | None = None
        try:
            # 임시 파일은 새로 만들어(이미 있는 이름 · 링크를 따라가지 않는다) 쓴다
            fd, name = tempfile.mkstemp(prefix=".tmp-", suffix=out.suffix, dir=out.parent)
            os.close(fd)
            tmp = Path(name)
            make(tmp)
            tmp.replace(out)
        except (OSError, ValueError) as e:
            raise DownloadError(f"파일을 만들지 못했어요: {e}", 500) from e
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
