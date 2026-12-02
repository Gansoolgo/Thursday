"""로컬 웹 서버의 마이크 발화를 백그라운드에서 자른다."""

import time
from queue import Full, Queue
from threading import Event, Thread

from app.hw.microphone import open_microphone
from spikes.asr import SAMPLE_RATE
from spikes.voice_listen import BLOCK_SIZE, SpeechSegment


class LiveVoice:
    def __init__(self):
        self.utterances = Queue(maxsize=4)
        self.stopped = Event()
        self.error = None
        self.last_poll = time.monotonic()
        self.thread = Thread(target=self._run, daemon=True)

    def _run(self):
        segment = SpeechSegment(-38)
        try:
            with open_microphone(None, SAMPLE_RATE, BLOCK_SIZE) as stream:
                while not self.stopped.is_set() and time.monotonic() - self.last_poll < 45:
                    data, overflow = stream.read(BLOCK_SIZE)
                    if overflow:
                        segment.reset()
                        continue
                    captured_at = time.monotonic() - stream.read_available / SAMPLE_RATE
                    utterance = segment.feed(bytes(data), captured_at)
                    if utterance:
                        try:
                            self.utterances.put_nowait(utterance)
                        except Full:
                            self.error = "음성 입력이 밀렸어요. 상시 대기를 다시 켜 주세요."
                            break
        except (ImportError, OSError, RuntimeError, ValueError) as error:
            self.error = str(error)
        finally:
            self.stopped.set()
