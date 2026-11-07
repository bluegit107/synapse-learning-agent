"""인용 무결성 검증 — 불변식 I1의 실행 가능한 스펙.

설계 원칙(참조):
    "생성"은 LLM이 하되, "검증"은 결정적 코드가 한다.
    검증에 LLM을 쓰지 않는 이유는 비용 때문만이 아니다. 검증 기준(검색된 컨텍스트)이
    이미 확정되어 있으므로 집합 연산이 LLM 판정보다 더 엄격하고 재현 가능하다.

이 모듈은 두 층위의 검증을 제공한다.
    1) GROUNDING  : 인용된 id가 실제로 이번 질의에 검색된 컨텍스트에 속하는가? (필수, 무료)
    2) ENTAILMENT : 문장 내용이 그 근거 문서로 뒷받침되는가? (선택, 임베딩 유사도)

1)을 통과하지 못한 문장은 어떤 경우에도 사용자에게 노출하지 않는다.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from enum import Enum
from uuid import UUID


class Verdict(str, Enum):
    OK = "ok"
    NO_CITATION = "no_citation"          # source_ids가 비어 있음
    UNKNOWN_SOURCE = "unknown_source"    # 검색 컨텍스트 밖의 id를 인용 (환각 인용)
    WEAK_SUPPORT = "weak_support"        # id는 유효하나 내용 유사도가 임계치 미만
    # 문장 언어와 인용 문서 언어가 달라 ENTAILMENT를 적용하지 않았다 — GROUNDING만 통과.
    # 검증을 느슨하게 한 것이 아니라, 교차 언어 임베딩 유사도라는 적용할 수 없는 검사를 억지로 적용하지 않은 것이다.
    # 게시 가능하지만 OK와 구분해 센다(평가·관측에서 얼마나 많은 문장이 내용 검사 없이 나가는지 보이게).
    OK_GROUNDING_ONLY = "ok_grounding_only"


@dataclass(frozen=True)
class Claim:
    """LLM이 반환해야 하는 최소 단위. 자유 텍스트 응답은 허용하지 않는다."""
    text: str
    source_ids: tuple[UUID, ...]


@dataclass(frozen=True)
class CheckedClaim:
    claim: Claim
    verdict: Verdict
    support: float | None = None  # ENTAILMENT 수행 시 최대 유사도

    @property
    def is_publishable(self) -> bool:
        return self.verdict in (Verdict.OK, Verdict.OK_GROUNDING_ONLY)


@dataclass
class VerificationResult:
    claims: list[CheckedClaim] = field(default_factory=list)

    @property
    def publishable(self) -> list[CheckedClaim]:
        return [c for c in self.claims if c.is_publishable]

    @property
    def rejected(self) -> list[CheckedClaim]:
        return [c for c in self.claims if not c.is_publishable]

    @property
    def citation_precision(self) -> float:
        """전체 문장 중 근거를 통과한 비율. eval의 1차 지표."""
        if not self.claims:
            return 0.0
        return len(self.publishable) / len(self.claims)

    def render(self) -> str:
        """사용자 노출용 텍스트. 거부된 문장은 애초에 포함되지 않는다."""
        return " ".join(c.claim.text for c in self.publishable)


# 임베딩 유사도 임계치. 낮추면 환각 통과율이 올라간다 — 근거 없이 완화하지 말 것.
ENTAILMENT_THRESHOLD = 0.62

SimilarityFn = Callable[[str, Sequence[str]], Sequence[float]]
"""(문장, 근거 텍스트들) -> 각 근거와의 유사도. app/core/embedding.py가 주입한다."""

LangFn = Callable[[str], "str | None"]
"""텍스트 -> ISO 639-1 언어 코드(모르면 None). core/lang.detect_language가 주입한다."""


def verify(
    claims: Iterable[Claim],
    retrieved: dict[UUID, str],
    *,
    similarity_fn: SimilarityFn | None = None,
    threshold: float = ENTAILMENT_THRESHOLD,
    lang_fn: LangFn | None = None,
) -> VerificationResult:
    """생성 결과를 검증한다.

    Args:
        claims: LLM이 반환한 문장 단위 주장들.
        retrieved: 이번 질의에서 **실제로 검색기가 반환한** {원자문서 id: 본문}.
            주의: 전체 코퍼스를 넘기면 검증이 무력화된다. 반드시 이번 턴의 컨텍스트만.
        similarity_fn: None이면 GROUNDING만 수행한다.
        lang_fn: 주면 적용한다 — 문장 언어와 인용 문서 언어를 **둘 다 확실히** 알고(None 아님)
            문장 언어가 인용 문서 어느 것과도 다르면 ENTAILMENT를 건너뛰고 OK_GROUNDING_ONLY로 판정한다.
            언어를 모르는 쪽이 하나라도 있으면 기존대로 ENTAILMENT를 적용한다(확실할 때만 검사를 뺀다).

    Returns:
        VerificationResult. 호출자는 반드시 `.render()` 또는 `.publishable`만 사용한다.
    """
    valid_ids = set(retrieved.keys())
    out: list[CheckedClaim] = []

    for claim in claims:
        if not claim.source_ids:
            out.append(CheckedClaim(claim, Verdict.NO_CITATION))
            continue

        if not set(claim.source_ids).issubset(valid_ids):
            # LLM이 존재하지 않거나 이번 턴에 검색되지 않은 id를 지어낸 경우.
            out.append(CheckedClaim(claim, Verdict.UNKNOWN_SOURCE))
            continue

        if similarity_fn is None:
            out.append(CheckedClaim(claim, Verdict.OK))
            continue

        evidence = [retrieved[sid] for sid in claim.source_ids]
        if lang_fn is not None and _cross_lingual(claim.text, evidence, lang_fn):
            out.append(CheckedClaim(claim, Verdict.OK_GROUNDING_ONLY))
            continue
        scores = similarity_fn(claim.text, evidence)
        best = max(scores) if scores else 0.0
        verdict = Verdict.OK if best >= threshold else Verdict.WEAK_SUPPORT
        out.append(CheckedClaim(claim, verdict, support=best))

    return VerificationResult(out)


# 화면 확신도 점(높음/보통)의 경계 — 표시용일 뿐 게시 여부와 무관하다(게시 기준은 ENTAILMENT_THRESHOLD 그대로).
# 게시된 문장은 이미 0.62 이상이라 "낮음"은 없다. 0.75는 bge-m3에서 문장이 근거의 한 구절을 거의 그대로 옮긴 수준(2026-10-14 설정, 실측 보정 대상).
HIGH_SUPPORT = 0.75


def confidence_level(checked: CheckedClaim) -> str | None:
    """게시 가능한 문장의 확신도 — "high" | "medium". 교차 언어(내용 검사 생략)는 "medium", 게시 불가면 None."""
    if not checked.is_publishable:
        return None
    if checked.verdict is Verdict.OK_GROUNDING_ONLY or checked.support is None:
        return "medium"
    return "high" if checked.support >= HIGH_SUPPORT else "medium"


def _cross_lingual(text: str, evidence: Sequence[str], lang_fn: LangFn) -> bool:
    claim_lang = lang_fn(text)
    if claim_lang is None:
        return False
    evidence_langs = [lang_fn(e) for e in evidence]
    if not evidence_langs or any(lang is None for lang in evidence_langs):
        return False
    return claim_lang not in evidence_langs


def verify_generated_card(
    answer: str,
    source_ids: Sequence[UUID],
    retrieved: dict[UUID, str],
    similarity_fn: SimilarityFn,
    *,
    threshold: float = ENTAILMENT_THRESHOLD,
) -> CheckedClaim:
    """문제 자동생성 시 answer가 근거 문서로부터 실제로 도출되는지 검증.

    실패한 카드는 저장하지 않는다(1회 재생성 후에도 실패하면 수동 검토 큐로).
    """
    result = verify(
        [Claim(text=answer, source_ids=tuple(source_ids))],
        retrieved,
        similarity_fn=similarity_fn,
        threshold=threshold,
    )
    return result.claims[0]
