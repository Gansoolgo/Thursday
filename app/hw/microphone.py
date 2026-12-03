"""노트북 마이크에서 16비트 PCM 블록을 읽는다."""

from contextlib import contextmanager


@contextmanager
def open_microphone(device, sample_rate, block_size):
    import sounddevice

    try:
        with sounddevice.RawInputStream(
            device=device,
            samplerate=sample_rate,
            blocksize=block_size,
            channels=1,
            dtype="int16",
        ) as stream:
            yield stream
    except sounddevice.PortAudioError as error:
        raise OSError(f"마이크 입력 오류: {error}") from error
