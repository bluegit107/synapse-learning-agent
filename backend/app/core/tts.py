"""음성 합성(TTS) 포트(11-30, 스튜디오 비교 품질 — docs/plans/studio-parity.md) — 오디오 개요 대본을 mp3로.

구현:
  - `NoTTS`         — 끔. 대본만 남기고 화면이 브라우저 음성으로 읽는다(예전 방식).
  - `MockTTS`       — 네트워크 없이 글자 수에 비례한 무음 mp3(ffmpeg가 있으면). 배선·화면 확인용.
  - `OpenRouterTTS` — OpenRouter `/audio/speech`(OpenAI 호환). 사용자 피드백: 클라우드로 — 온프레미스로 돌리면 NotebookLM과 시간 비교가 의미 없다.
이어 붙이기(`assemble`)는 ffmpeg — 줄마다 같은 형식(24kHz 모노 wav)으로 풀고 사이에 짧은 쉼을 넣어 mp3 하나로. 줄 시작 시각을 같이 돌려준다(대본 따라 읽기).
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import httpx

RATE = 24_000
GAP_S = 0.25


class TTSProvider(Protocol):
    name: str

    def synth(self, text: str, voice: str) -> bytes: ...


def has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


def _ff(*args: str) -> None:
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *args], check=True, timeout=300)


@dataclass
class NoTTS:
    name: str = "none"

    def synth(self, text: str, voice: str) -> bytes:
        return b""


@dataclass
class MockTTS:
    name: str = "mock/tts"

    def synth(self, text: str, voice: str) -> bytes:
        if not has_ffmpeg() or not text.strip():
            return b""
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "x.mp3"
            _ff("-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=mono", "-t", f"{min(8.0, 0.05 * len(text)):.2f}", "-q:a", "9", str(out))
            return out.read_bytes()


@dataclass
class OpenRouterTTS:
    api_key: str
    model: str = "qwen/qwen3-tts-1.7b"
    base_url: str = "https://openrouter.ai/api/v1"
    timeout: float = 90.0
    name: str = field(init=False, default="openrouter")

    def synth(self, text: str, voice: str) -> bytes:
        res = httpx.post(f"{self.base_url.rstrip('/')}/audio/speech", headers={"Authorization": f"Bearer {self.api_key}"},
                         json={"model": self.model, "input": text, "voice": voice, "response_format": "mp3"}, timeout=self.timeout)
        res.raise_for_status()
        return res.content


def build_tts_provider(kind: str, **kwargs) -> TTSProvider:
    if kind == "none":
        return NoTTS()
    if kind == "mock":
        return MockTTS()
    if kind == "openrouter":
        return OpenRouterTTS(**kwargs)
    raise ValueError(f"unknown tts provider: {kind!r} (auto | none | mock | openrouter)")


def assemble(parts: list[bytes], gap: float = GAP_S) -> tuple[bytes, list[float], float]:
    """줄마다 합성한 소리를 mp3 하나로. (mp3, 줄 시작 초, 전체 초). 빈 조각은 길이 0으로 자리만 지킨다."""
    starts: list[float] = []
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        gap_wav = root / "gap.wav"
        _ff("-f", "lavfi", "-i", f"anullsrc=r={RATE}:cl=mono", "-t", str(gap), "-c:a", "pcm_s16le", str(gap_wav))
        listing, t = [], 0.0
        for i, b in enumerate(parts):
            starts.append(round(t, 2))
            if not b:
                continue
            src, wav = root / f"{i}.in", root / f"{i}.wav"
            src.write_bytes(b)
            _ff("-i", str(src), "-ar", str(RATE), "-ac", "1", "-c:a", "pcm_s16le", str(wav))
            t += (wav.stat().st_size - 44) / (RATE * 2) + gap
            listing += [f"file '{wav}'", f"file '{gap_wav}'"]
        if not listing:
            return b"", starts, 0.0
        (root / "list.txt").write_text("\n".join(listing))
        out = root / "out.mp3"
        _ff("-f", "concat", "-safe", "0", "-i", str(root / "list.txt"), "-c:a", "libmp3lame", "-b:a", "64k", str(out))
        return out.read_bytes(), starts, round(t, 2)
