"""음성 인식(STT) 포트(B) — 수업 녹음 조각을 글로. 노트북 수업 화면이 이 프로토콜에만 의존한다.

구현:
  - `NoSTT`         — 끔. 조각을 받아도 글이 없다(녹음만 계속).
  - `MockSTT`       — 네트워크 없이 결정적 문장. 배선·화면 확인용(내용은 의미 없음).
  - `OpenRouterSTT` — OpenRouter `/audio/transcriptions`(OpenAI 호환). LLM·임베딩과 같은 키 하나로 Whisper(Groq·OpenAI 제공자)를 부른다.
    브라우저는 우리 백엔드로만 보내고, 백엔드가 OpenRouter로 보낸다(외부 전송 — 동의 항목 필요).
  - 나중의 로컬 구현: faster-whisper(MIT)를 같은 프로토콜로 — 백엔드 하나에서 처리.
`prompt` = 직전 전사 끝부분 + 보던 쪽 낱말 — 용어 표기가 조각마다 흔들리지 않게(Whisper prompt).
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Protocol

import httpx

MOCK_LINES = (
    "오늘은 지난 시간에 이어서 이 부분을 조금 더 자세히 보겠습니다.",
    "여기서 중요한 건 왜 이런 방식이 필요한지예요. 시험에도 자주 나옵니다.",
    "이 그림을 보면 순서대로 어떤 일이 일어나는지 알 수 있죠.",
    "이 값을 너무 작게 잡으면 오히려 비용이 커진다는 점을 기억하세요.",
    "질문 있으면 지금 해도 됩니다. 다음 슬라이드로 넘어갈게요.",
)


# Whisper는 무음·잡음에서 말을 지어낸다(한국어 학습 데이터의 방송 끝말). 조각 전체가 이것뿐이면 버린다(실측 2026-10-31)
HALLUCINATIONS = (
    "시청해 주셔서 감사합니다", "시청해주셔서 감사합니다", "구독과 좋아요", "감사합니다", "MBC 뉴스", "KBS 뉴스", "자막 제공",
    "다음 영상에서 만나요", "끝까지 시청해주셔서", "Thank you for watching", "Thanks for watching",
)


def clean_transcript(text: str) -> str:
    """전사 결과 정리 — 글자가 없거나(‘. . .’) 알려진 환각 문장뿐이면 빈 문자열."""
    t = " ".join(text.split())
    if not any(ch.isalnum() for ch in t):
        return ""
    core = t.strip(" .!?…~")
    if any(core == h or core.replace(" ", "") == h.replace(" ", "") for h in HALLUCINATIONS):
        return ""
    return t


_HANGUL = re.compile(r"[가-힣]")
_LATIN = re.compile(r"[A-Za-z]")


def segment_lang(text: str) -> str | None:
    """전사 조각의 언어(12-03) — 한글·라틴 글자 비율로: ko · en · mixed(한 조각에 섞임) · None(글자 없음).
    lingua(문서용)는 조각 하나에 언어 하나를 고르지만, 영어 수업 + 한국어 요약처럼 15초 안에 섞이는 수업이 많아 비율로 본다."""
    h, l = len(_HANGUL.findall(text)), len(_LATIN.findall(text))
    if h + l < 4:
        return None
    r = h / (h + l)
    return "ko" if r >= 0.7 else "en" if r <= 0.15 else "mixed"


class STTProvider(Protocol):
    name: str

    def transcribe(self, audio: bytes, mime: str, *, language: str | None = None, prompt: str = "") -> str: ...


@dataclass
class NoSTT:
    name: str = "none"

    def transcribe(self, audio: bytes, mime: str, *, language: str | None = None, prompt: str = "") -> str:
        return ""


@dataclass
class MockSTT:
    """같은 오디오에는 늘 같은 문장 — 테스트가 결과에 기대어도 흔들리지 않게."""
    name: str = "mock/stt"

    def transcribe(self, audio: bytes, mime: str, *, language: str | None = None, prompt: str = "") -> str:
        if not audio:
            return ""
        return MOCK_LINES[int(hashlib.sha1(audio).hexdigest(), 16) % len(MOCK_LINES)]


_EXT = {"audio/webm": "webm", "audio/mp4": "mp4", "audio/mpeg": "mp3", "audio/ogg": "ogg", "audio/wav": "wav"}


@dataclass
class OpenRouterSTT:
    api_key: str
    model: str = "openai/gpt-4o-mini-transcribe"
    base_url: str = "https://openrouter.ai/api/v1"
    timeout: float = 60.0
    name: str = field(init=False, default="openrouter")

    def transcribe(self, audio: bytes, mime: str, *, language: str | None = None, prompt: str = "") -> str:
        if not audio:
            return ""
        ext = _EXT.get(mime.split(";")[0].strip(), "webm")
        res = httpx.post(
            f"{self.base_url.rstrip('/')}/audio/transcriptions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            # 언어는 주지 않으면 자동 — 한국어 강의 속 영어 용어·영어 슬라이드 낭독을 번역하지 않고 그대로 받는다(실측)
            data={"model": self.model, "prompt": prompt[-400:], **({"language": language} if language else {})},
            files={"file": (f"chunk.{ext}", audio, mime.split(";")[0])},
            timeout=self.timeout,
        )
        res.raise_for_status()
        return clean_transcript(str(res.json().get("text", "")))


def build_stt_provider(kind: str, **kwargs) -> STTProvider:
    if kind == "none":
        return NoSTT()
    if kind == "mock":
        return MockSTT()
    if kind == "openrouter":
        return OpenRouterSTT(**kwargs)
    raise ValueError(f"unknown stt provider: {kind!r} (none | mock | openrouter)")
