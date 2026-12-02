"""GenAI 웹 대화와 자료를 로컬 실행 기록에 연결한다."""

import json
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4


def append_event(root, session_id, kind, **fields):
    folder = root / session_id
    folder.mkdir(parents=True, exist_ok=True)
    event = {
        "version": 1,
        "session_id": session_id,
        "event_id": uuid4().hex,
        "time": datetime.now(UTC).isoformat(),
        "kind": kind,
        **fields,
    }
    with (folder / "events.jsonl").open("a", encoding="utf-8") as target:
        target.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event["event_id"]


def collect_file(root, session_id, source, category, turn_id=None):
    media = root / session_id / "media"
    media.mkdir(parents=True, exist_ok=True)
    name = Path(source.name).name
    destination = media / (uuid4().hex + Path(name).suffix.lower())
    with destination.open("xb") as target:
        target.write(source.getbuffer())
    append_event(
        root, session_id, "attachment", category=category, original_name=name,
        path=destination.relative_to(root / session_id).as_posix(),
        size_bytes=destination.stat().st_size, turn_id=turn_id,
    )
    return destination
