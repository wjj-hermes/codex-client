"""Voice I/O: microphone recording, Tencent Cloud ASR and TTS.

Ported from D:\\voice-chat\\voice.py for integration with Codex Desktop.
"""

import base64
import json
import os
import tempfile
import time
from pathlib import Path

import numpy as np
import sounddevice as sd
from tencentcloud.common import credential
from tencentcloud.common.exception.tencent_cloud_sdk_exception import (
    TencentCloudSDKException,
)
from tencentcloud.asr.v20190614 import asr_client, models as asr_models
from tencentcloud.tts.v20190823 import tts_client, models as tts_models

SAMPLE_RATE = 16000
CHANNELS = 1
SILENCE_DURATION = 1.5
INITIAL_TIMEOUT = 10
MAX_RECORD_SECONDS = 60

VOICE_CONFIG_PATH = Path.home() / ".codex" / "voice.json"

DEFAULT_VOICE_CONFIG = {
    "tencent_secret_id": "",
    "tencent_secret_key": "",
    "tts_voice_type": 0,
    "auto_tts": False,
}


def load_voice_config() -> dict:
    cfg = dict(DEFAULT_VOICE_CONFIG)
    if VOICE_CONFIG_PATH.exists():
        try:
            saved = json.loads(VOICE_CONFIG_PATH.read_text("utf-8"))
            cfg.update(saved)
        except (json.JSONDecodeError, OSError):
            pass
    return cfg


def save_voice_config(cfg: dict):
    VOICE_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    VOICE_CONFIG_PATH.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), "utf-8")


def make_tencent_clients(cfg: dict):
    cred = credential.Credential(cfg["tencent_secret_id"], cfg["tencent_secret_key"])
    asr = asr_client.AsrClient(cred, "")
    tts = tts_client.TtsClient(cred, "")
    return asr, tts


def record_audio(threshold: int = 500, status_callback=None):
    """Record audio from microphone with VAD.

    Args:
        threshold: RMS amplitude threshold for voice detection.
        status_callback: Optional callable(str) for status updates.

    Returns:
        numpy array of int16 PCM samples, or None if no audio captured.
    """
    if status_callback:
        status_callback("Listening...")

    recorded_frames = []
    silent_chunks = 0
    started_speaking = False
    chunks_per_second = SAMPLE_RATE // 1024
    silence_chunks_limit = int(SILENCE_DURATION * chunks_per_second)
    initial_timeout_chunks = int(INITIAL_TIMEOUT * chunks_per_second)
    max_chunks = int(MAX_RECORD_SECONDS * chunks_per_second)

    stream = sd.InputStream(
        samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="int16", blocksize=1024
    )
    stream.start()

    try:
        chunk_count = 0
        while chunk_count < max_chunks:
            data, overflowed = stream.read(1024)
            if overflowed:
                continue

            audio_chunk = data[:, 0]
            rms = np.sqrt(np.mean(audio_chunk.astype(np.float32) ** 2))

            if rms > threshold:
                started_speaking = True
                silent_chunks = 0
                recorded_frames.append(audio_chunk)
            elif started_speaking:
                recorded_frames.append(audio_chunk)
                silent_chunks += 1
                if silent_chunks >= silence_chunks_limit:
                    break
            else:
                chunk_count += 1
                if chunk_count >= initial_timeout_chunks:
                    if status_callback:
                        status_callback("No sound detected")
                    return None

            chunk_count += 1
    finally:
        stream.stop()
        stream.close()

    if not recorded_frames:
        if status_callback:
            status_callback("No audio captured")
        return None

    if status_callback:
        status_callback("Recording done")
    return np.concatenate(recorded_frames)


def speech_to_text(np_audio, asr_client_instance):
    """Convert numpy PCM audio to text via Tencent Cloud ASR.

    Returns recognized text, or None on failure.
    """
    pcm_bytes = np_audio.astype(np.int16).tobytes()
    audio_b64 = base64.b64encode(pcm_bytes).decode("utf-8")

    req = asr_models.SentenceRecognitionRequest()
    req.EngSerViceType = "16k_zh"
    req.SourceType = 1
    req.Data = audio_b64
    req.DataLen = len(pcm_bytes)
    req.SubServiceType = 2
    req.ConvertNumMode = 1

    try:
        resp = asr_client_instance.SentenceRecognition(req)
        return resp.Result or None
    except TencentCloudSDKException as e:
        raise RuntimeError(f"ASR error: {e}") from e


def text_to_speech(text, tts_client_instance, voice_type: int = 0):
    """Synthesize text to speech via Tencent Cloud TTS and play via pygame.

    Blocks until playback finishes.
    """
    import pygame

    if len(text) > 2000:
        text = text[:2000] + "...(truncated)"

    req = tts_models.TextToVoiceRequest()
    req.Text = text
    req.VoiceType = voice_type
    req.Codec = "mp3"
    req.SampleRate = 16000
    req.Volume = 5
    req.Speed = 0

    tmp_path = None
    try:
        resp = tts_client_instance.TextToVoice(req)
        audio_bytes = base64.b64decode(resp.Audio)

        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tmp:
            tmp.write(audio_bytes)
            tmp_path = tmp.name

        pygame.mixer.music.load(tmp_path)
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            time.sleep(0.1)
        pygame.mixer.music.unload()

    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def calibrate_microphone(status_callback=None):
    """Calibrate mic threshold from ambient noise. Returns threshold int."""
    if status_callback:
        status_callback("Calibrating microphone (2s)...")
    audio = sd.rec(
        int(2 * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=CHANNELS, dtype="int16"
    )
    sd.wait()
    ambient_rms = np.sqrt(np.mean(audio.astype(np.float32) ** 2))
    threshold = max(int(ambient_rms * 3), 300)
    if status_callback:
        status_callback(f"Calibrated (noise: {ambient_rms:.0f}, threshold: {threshold})")
    return threshold
