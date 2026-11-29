"""State-free, bounded local speech confirmation for provisional interruptions."""
import threading
from voice.web.session import AudioError, decode_wav
from voice import tts

_GATE = threading.BoundedSemaphore(1)


class CheckBusy(Exception):
    pass


def speech_check(data: bytes, rate: int, spoken=(), transcribe=None) -> bool:
    """割り込みの候補が声か。VAD が声と判定したら、その音を書き起こして中身を確かめる（上位 spec §3.8 A、ADR-0048）:
    空・雑音の書き起こし・「ありがとうございました」だけ・Jarvis 自身の声（spoken と重なる）なら声ではない。
    書き起こしが使えない（ほかの書き起こしが動いている）・失敗したときは待たず VAD の判定を返す。"""
    audio = decode_wav(data, rate)
    if len(audio) > rate:
        raise AudioError(413, "speech check exceeds one second")
    if not _GATE.acquire(blocking=False):
        raise CheckBusy()
    try:
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        samples = tts.resample(audio, rate)
        voiced = bool(get_speech_timestamps(samples, VadOptions(
            threshold=0.65, min_speech_duration_ms=120,
            min_silence_duration_ms=80, speech_pad_ms=0)))
        if not voiced:
            return False
        return _has_content(samples, spoken, transcribe)
    finally:
        _GATE.release()


def _has_content(samples, spoken, transcribe=None) -> bool:
    if transcribe is None:
        import speech_to_text
        transcribe = speech_to_text.try_transcribe
    try:
        text = transcribe(samples)
    except Exception:  # noqa: BLE001  書き起こしの失敗では、今までどおり VAD の判定にする
        return True
    if text is None:
        return True                        # 書き起こしが空いていない: 待たない
    from voice_chat import is_noise
    from voice.web.echo import is_echo, is_thanks_only
    if is_noise(text) or is_thanks_only(text) or is_echo(text, list(spoken)):
        return False
    return True
