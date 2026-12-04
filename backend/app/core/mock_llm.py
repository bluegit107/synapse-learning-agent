"""키 없이 전체 파이프라인을 돌리는 규칙 기반 Mock LLM — 개발자 전용(MOCK_MODE).

`MockLLMProvider`(core/llm.py)는 테스트가 register()로 넣은 캔드 응답만 돌려준다. 그래서
실제 서버를 mock으로 띄우면 캔드 응답이 없어 인제스천이 전부 실패한다. 이 클래스는 캔드 응답이
있으면 그대로 쓰고, 없으면 **프롬프트에 들어온 원문에서 결정적으로 구조화 출력을 만든다.**

이것은 LLM 품질을 흉내내는 것이 아니다. 목적은 "OPENROUTER 키 없이 업로드→원자분해→엔티티·
관계→카드→그래프→QA가 실제 코드 경로 그대로 끝까지 도는가"를 브라우저에서 확인하는 것뿐이다.

추출 규칙(샘플 문서 `backend/devtools/sample_docs/`가 이 규칙에 맞춰 쓰여 있다):
  - 원자 분해: 청크의 문단 하나 = 원자 문서 하나. 제목은 가장 가까운 마크다운 제목.
    인용구(`>`)만 있는 문단은 메타 설명으로 보고 건너뛴다.
  - 카드: 원자문서마다 객관식(mcq)/단답형(recall)을 번갈아 만든다. 답은 본문 원문 앞부분.
  - 엔티티: 본문의 `**굵은 글씨**`.
  - 관계(쌍 판정): 근거 문서에서 두 개념이 함께 나오는 문장을 찾아, 먼저 나온 쪽 = subject.
      "선행"·"먼저"·"전제"      → REQUIRES     (A는 B를 선행 개념으로 요구한다)
      "일종"·"종류"             → IS_A         (A는 B의 한 종류다)
      "하위"·"속한다"·"구성"    → PART_OF      (A는 B의 하위 개념이다)
      "다음"·"이어서"·"단계"    → SEQUENCE
      "위해"·"용도"             → USED_FOR
      "대조"·"반대"·"상충"      → CONTRADICTS
      그 외                      → RELATED_TO   (함께 나오는 문장이 없으면 NONE)
I1은 그대로 적용된다 — 답변 claim은 컨텍스트 원문을 그대로 인용하고 citation.verify를 통과해야 한다.
"""
from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TypeVar

from pydantic import BaseModel

from app.core.concept_map import ConceptReduceOut, MappedConceptOut, ReduceTopicOut, SectionConceptsOut
from app.core.doc_profile import DocumentProfileOut, GlossaryItemOut
from app.core.llm import (
    Check,
    ImageInput,
    LLMResult,
    MockLLMProvider,
    StructuredOutputError,
    ToolCall,
    ToolStep,
    Usage,
)
from app.core.skeleton import norm
from app.core.vision import PageFigureOut, PageTranscriptOut
from app.schemas import (
    AssistantComposeClaim,
    AssistantComposeOut,
    CardTranslationOut,
    ConceptCardGen,
    ConceptCardsGen,
    ConceptExplainGen,
    CourseItemDraft,
    CourseItemsOut,
    DeckGen,
    ExamStyleGen,
    ExplainSentenceGen,
    GeneratedCardDraft,
    LectureNoteOut,
    MergeVerdictOut,
    MockGenOut,
    MockItemGen,
    QuizGenItem,
    QuizGenOut,
    SkeletonEdgeOut,
    SkeletonEdgesOut,
    SlideGen,
    SlidePointGen,
    StudioGen,
    StudioLineGen,
    StudioSectionGen,
    TranslateGen,
    WebComposeOut,
)

T = TypeVar("T", bound=BaseModel)

_BOLD = re.compile(r"\*\*(.+?)\*\*")
_HEADING = re.compile(r"^#{1,6}\s+(.*)$")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?。])\s+|\n+")
_CONTEXT_LINE = re.compile(r"^\[([0-9a-fA-F-]{36})\]\s?(.*)$")

_CUES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("선행", "먼저", "전제"), "REQUIRES"),
    (("일종", "종류"), "IS_A"),
    (("하위", "속한다", "구성"), "PART_OF"),
    (("다음", "이어서", "단계"), "SEQUENCE"),
    (("위해", "용도"), "USED_FOR"),
    (("대조", "반대", "상충"), "CONTRADICTS"),
)
_FUNCTION_CUES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("차이", "비교", "대조"), "contrast"),
    (("종류", "분류", "일종"), "taxonomy"),
    (("단계", "절차", "순서"), "procedure"),
    (("원리", "동작", "과정"), "mechanism"),
    (("란 ", "이란", "정의", " is a "), "definition"),
)


def _between(text: str, start: str, end: str | None) -> str:
    i = text.find(start)
    if i < 0:
        return ""
    i += len(start)
    if end is None:
        return text[i:]
    j = text.find(end, i)
    return text[i:] if j < 0 else text[i:j]


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_SPLIT.split(text) if s.strip()]


_PAIR_LINE = re.compile(r"^(\d+)\. A=(.+?) \| B=(.+?) \| 근거: (.+)$", re.MULTILINE)
_EVIDENCE = re.compile(r"^\[E(\d+)\] ", re.MULTILINE)


def _strip_md(text: str) -> str:
    return _BOLD.sub(r"\1", text).strip()


def _grounded_prefix(body: str) -> str:
    """본문 앞에서부터 문장을 늘려가며, 해시 임베딩 유사도가 본문과 0.75 이상이 되는 가장 짧은
    구간을 답으로 쓴다. 인용 검증(ENTAILMENT_THRESHOLD 0.62)을 여유 있게 통과하면서도 카드 답이
    본문 전체가 되지 않게 하려는 것 — 임계치는 건드리지 않는다(설계 규칙)."""
    from app.core.providers import HashingEmbedding
    from app.core.resolve import cosine_similarity

    sentences = _sentences(body)
    emb = HashingEmbedding()
    body_vec = emb.embed([body])[0]
    for k in range(1, len(sentences) + 1):
        candidate = " ".join(sentences[:k])
        if cosine_similarity(emb.embed([candidate])[0], body_vec) >= 0.75:
            return _strip_md(candidate)
    return _strip_md(body)


def _negate(sentence: str) -> str:
    for a, b in (("한다.", "하지 않는다."), ("이다.", "이 아니다."), ("다.", "지 않는다.")):
        if sentence.endswith(a):
            return sentence[: -len(a)] + b
    return sentence + " (본문과 반대)"


def card(user: str) -> GeneratedCardDraft:
    title = _between(user, "제목: ", "\n").strip() or "이 개념"
    body = _between(user, "본문:\n", "\n\n위 내용으로")
    for marker in ("\n\n출력 언어:", "\n문제 방향:", "\n\n추가로 translation"):
        body = body.split(marker)[0]
    body = body.strip()
    answer = _grounded_prefix(body)
    terms = list(dict.fromkeys(t.strip() for t in _BOLD.findall(body)))
    translate = "translation 필드" in user
    # 요청받은 유형(기능 태그 → type=mcq/recall)을 따른다. 요청이 없으면 제목 해시로 번갈아(결정적).
    # 객관식은 굵은 글씨가 2개 이상이어야 그럴듯한 오답(개념 뒤바꾸기)을 만들 수 있다.
    wants_mcq = "type=mcq" in user if "type=" in user else sum(map(ord, title)) % 2 == 0
    if len(terms) >= 2 and wants_mcq:
        first = _strip_md(_sentences(body)[0])
        swapped = first.replace(terms[0], "\0").replace(terms[1], terms[0]).replace("\0", terms[1])
        options = [swapped, _negate(first), _negate(swapped)]
        distractors = [o for o in dict.fromkeys(options) if o != answer][:3]
        while len(distractors) < 3:
            distractors.append(f"{terms[-1]}와(과)는 관계가 없다.")
        question = f"다음 중 '{title}'에 대한 설명으로 옳은 것은?"
        return GeneratedCardDraft(
            type="mcq", question=question, answer=answer, distractors=distractors,
            translation=CardTranslationOut(
                question=f"[번역] {question}", answer=f"[번역] {answer}", distractors=[f"[번역] {d}" for d in distractors],
            ) if translate else None,
        )
    question = f"'{title}'을(를) 설명하세요."
    return GeneratedCardDraft(
        type="recall", question=question, answer=answer,
        translation=CardTranslationOut(question=f"[번역] {question}", answer=f"[번역] {answer}") if translate else None,
    )


def merge_verdict(user: str) -> MergeVerdictOut:
    names = re.findall(r"^엔티티 [AB]: (.+?) \(\w+\)$", user, re.MULTILINE)
    norm = {re.sub(r"\s+", "", n).lower() for n in names[:2]}
    same = len(names) >= 2 and len(norm) == 1
    return MergeVerdictOut(same_entity=same, reason="mock: 공백·대소문자를 무시한 이름 비교")


def document_profile(user: str) -> DocumentProfileOut:
    """문서 프로필 — 파일 이름이 분야, 굵은 글씨가 용어(그 문장을 뜻으로), 목차 앞 항목이 목표. 품질 검증용이 아니다."""
    name = _between(user, "문서: ", "\n").strip()
    sample = _between(user, "<<<\n", "\n>>>")
    toc = [ln[2:].strip() for ln in _between(user, "## 목차\n", "\n\n## ").splitlines() if ln.startswith("- ")]
    glossary, seen = [], set()
    for term in _BOLD.findall(sample):
        if term in seen or len(glossary) >= 8:
            continue
        seen.add(term)
        sentence = next((x for x in _sentences(sample) if f"**{term}**" in x), term)
        glossary.append(GlossaryItemOut(term=term, gloss=_strip_md(sentence)[:120]))
    return DocumentProfileOut(
        field=re.sub(r"\.\w+$", "", name) or "문서", level="intermediate",
        audience="mock: 이 분야를 처음 공부하는 학생", persona="mock: 문서의 용어로 차근차근 설명한다",
        goals=[f"{t} 설명하기" for t in toc[:4]], glossary=glossary,
    )


_KNOWN_LINE = re.compile(r"^(K\d+) (.+?) — ", re.MULTILINE)
_ATOM_HEAD = re.compile(r"^\[A(\d+)\](?: p\.\d+)? .*$", re.MULTILINE)
_REDUCE_LINE = re.compile(r"^(K\d+) (.+?)(?: = .+?)? — .*〔절: (.*?) · 원자문서 (\d+)개 · (core|support)〕$", re.MULTILINE)
_REL_LINE = re.compile(r"^\[C(\d+)\] \(.*?\) (.+?)(?: = (.+?))? — (.*?)(?:  〔근거: .*〕)?$", re.MULTILINE)


def section_concepts(user: str) -> SectionConceptsOut:
    """개념 지도 맵 — 이 절 원자문서의 굵은 글씨가 개념, 그 문장이 정의, 나온 원자문서가 근거. 이미 뽑힌 같은 이름은 same_as."""
    known = {norm(name): kid for kid, name in _KNOWN_LINE.findall(_between(user, "## 이미 뽑힌 개념\n", "\n\n## 이 절"))}
    part = user.split("\n## 이 절: ", 1)[-1]
    heads = list(_ATOM_HEAD.finditer(part))
    found: dict[str, MappedConceptOut] = {}
    for n, m in enumerate(heads):
        body = part[m.end():heads[n + 1].start() if n + 1 < len(heads) else len(part)]
        title = re.sub(r"^\[A\d+\](?: p\.\d+)? ", "", m[0]).strip()
        # 굵은 글씨가 없는 원문(실제 PDF)은 원자문서 제목(절·슬라이드 제목)을 개념으로 — 이름이 본문에 나와야 S2를 통과한다
        terms = _BOLD.findall(body) or ([title] if title and norm(title) in norm(body) else [])
        for term in dict.fromkeys(t.strip() for t in terms):
            key = norm(term)
            if not key:
                continue
            if key in found:
                found[key].evidence.append(int(m[1]))
                continue
            if len(found) >= 8:
                continue
            sentence = next((x for x in _sentences(body) if f"**{term}**" in x), None) \
                or next((x for x in _sentences(body) if term in x), term)
            found[key] = MappedConceptOut(name=term, definition=_strip_md(sentence)[:200], evidence=[int(m[1])],
                                          same_as=known.get(key, ""))
    return SectionConceptsOut(concepts=list(found.values()))


def concept_reduce(user: str) -> ConceptReduceOut:
    """개념 지도 리듀스 — 절 제목이 바뀌는 곳에서 주제를 나누고(7개가 넘으면 앞에서부터 이어 붙인다), 한 번만 나온 보조 개념은 보조로."""
    groups: list[tuple[str, list[str]]] = []
    support = []
    for kid, _name, sec, n_atoms, imp in _REDUCE_LINE.findall(user):
        if not groups or groups[-1][0] != sec:
            groups.append((sec, []))
        groups[-1][1].append(kid)
        if imp == "support" and int(n_atoms) <= 1:
            support.append(kid)
    while len(groups) > 7:
        i = min(range(len(groups) - 1), key=lambda k: len(groups[k][1]) + len(groups[k + 1][1]))
        groups[i:i + 2] = [(groups[i][0], groups[i][1] + groups[i + 1][1])]
    name = _between(user, "문서: ", "\n").strip()
    return ConceptReduceOut(summary=f"mock: {name}에서 뽑은 개념 {sum(len(g) for _, g in groups)}개",
                            topics=[ReduceTopicOut(title=(sec.split(" > ")[-1] or f"주제 {i + 1}"), concept_ids=ids)
                                    for i, (sec, ids) in enumerate(groups)], support=support)


def skeleton_edges(user: str) -> SkeletonEdgesOut:
    """골격 관계 — 개념의 정의에 앞에 나온 다른 개념의 이름이 들어 있으면 REQUIRES(개념당 2개까지)."""
    rows = [(int(n), [name, *(alias.split(", ") if alias else [])], definition) for n, name, alias, definition in _REL_LINE.findall(user)]
    out: list[SkeletonEdgeOut] = []
    for n, _names, definition in rows:
        d = norm(definition)
        prereq = [m for m, names, _ in rows if m < n and any(norm(x) and norm(x) in d for x in names)][:2]
        out += [SkeletonEdgeOut(source=n, predicate="REQUIRES", target=m, reason="mock: 정의에 이름이 나온다") for m in prereq]
    return SkeletonEdgesOut(relations=out)


def page_transcript(user: str) -> PageTranscriptOut:
    """쪽 전사 — mock은 이미지를 못 본다. 함께 받은 추출 글자를 그대로 돌려주고, 그림 쪽이면 그림 하나를 적는다."""
    m = re.search(r"<<<\n(.*?)\n>>>", user, re.DOTALL)
    reason = re.search(r"진단: (\w+)", user)
    figures = [PageFigureOut(description="mock: 쪽 그림")] if reason and reason[1] in ("figure", "scanned") else []
    return PageTranscriptOut(text_md=(m[1] if m else "").strip(), figures=figures)


# 자료 밖 보충 라우팅의 mock 규칙 — 실제 모델이 판단할 것을 단서어로 흉내 낸다
WEB_CUES = re.compile(r"최신|최근|요즘|올해|현재|오늘|뉴스|가격|출시|버전|발표|20\d\d년?|latest|current|news|price|release", re.IGNORECASE)
DEEP_CUES = re.compile(r"왜|자세히|예를|예시|실제|비교|차이|활용|어디에 쓰|why|example|compare", re.IGNORECASE)
_S_LINE = re.compile(r"^\[(S\d+)\] \(자료\) (.*?) — (.*)$", re.MULTILINE)
_W_LINE = re.compile(r"^\[(W\d+)\] .*? — (.*)$", re.MULTILINE)
_JOSA = re.compile(r"(은|는|이|가|을|를|의|에|와|과|로|으로|란|이란)$")


def _terms(q: str) -> set[str]:
    return {_JOSA.sub("", w) for w in re.findall(r"[가-힣A-Za-z]{2,}", q)} - {"무엇", "뭐야", "설명", "알려줘", "어떻게"}


def assistant_compose(user: str) -> AssistantComposeOut:
    """답 작성 — 질문 낱말이 나오는 자료(S) 발췌의 첫 문장을 근거 답으로. 그다음 보충: 최신·구체 사실 단서면 web,
    근거가 없으면 general, '왜·예시·비교' 같은 심화 단서면 general 한 문장(근거 답 보충), 아니면 none."""
    q = _between(user, "질문: ", "\n").strip()
    terms = {t for t in _terms(q) if len(t) >= 2}
    claims = []
    for ref, _title, snippet in _S_LINE.findall(user):
        if any(t in snippet for t in terms) and len(claims) < 2:
            first = _strip_md(_sentences(snippet)[0]) if _sentences(snippet) else snippet
            claims.append(AssistantComposeClaim(text=first, refs=[ref]))
    topic = re.sub(r"[\d?？!.]", "", q).strip() or "이 질문"
    if WEB_CUES.search(q):
        return AssistantComposeOut(claims=claims, outside="web", web_query=q)
    if not claims:
        return AssistantComposeOut(outside="general", general=[f"'{topic}'은(는) 자료 밖 내용이라 일반적인 설명으로 보충합니다."])
    if DEEP_CUES.search(q):
        return AssistantComposeOut(claims=claims, outside="general", general=["자료의 설명을 넘어서는 배경은 일반 지식으로 보충합니다."])
    return AssistantComposeOut(claims=claims)


def web_compose(user: str) -> WebComposeOut:
    """웹 보충 — 발췌를 그대로 문장으로(앞의 두 개)."""
    return WebComposeOut(claims=[AssistantComposeClaim(text=snippet.strip(), refs=[ref]) for ref, snippet in _W_LINE.findall(user)[:2]])


def lecture_note(user: str) -> LectureNoteOut:
    """수업 메모 — 최근 녹음의 마지막 문장을 그대로 인용하고 앞에 '강조:'를 붙인다."""
    heard = _between(user, "## 최근 녹음\n", "\n\n")
    last = (_sentences(heard) or [heard.strip()])[-1]
    slide = _between(user, "## 지금 쪽 슬라이드\n", "\n\n") if "## 지금 쪽 슬라이드\n" in user else ""
    anchor = next((ln.strip("#- ").strip() for ln in slide.splitlines() if ln.strip("#- ").strip()), "")
    return LectureNoteOut(note=f"강조: {last}"[:80], quote=last, anchor=anchor)


_COURSE_CUE = re.compile(r"(과제|숙제|assignment|homework)|(시험|중간고사|기말고사|exam)|(휴강|보강|공지)|(중요|꼭\s*기억)", re.IGNORECASE)
_COURSE_KIND = ("assignment", "exam", "notice", "tip")


def course_items(user: str) -> CourseItemsOut:
    """수업 정보 — 단서어가 든 조각마다 하나(조각 문장을 그대로 근거로). 같은 종류는 이미 있는 항목(C번호)을 고친다."""
    body = _between(user, "## 전사\n", "\n\n수업 정보를")
    known = {k: ref for ref, k in re.findall(r"^\[(C\d+)\] \((.*?)\)", user, re.MULTILINE)}
    label = {"assignment": "과제", "exam": "시험", "notice": "공지", "tip": "교수님 팁"}
    items, seen = [], set()
    for seq, text in re.findall(r"^\[(\d+)\] (.*)$", body, re.MULTILINE):
        m = _COURSE_CUE.search(text)
        if not m:
            continue
        kind = _COURSE_KIND[next(i for i, g in enumerate(m.groups()) if g)]
        if kind in seen:
            continue
        seen.add(kind)
        quote = text.strip()[:120]
        items.append(CourseItemDraft(kind=kind, title=f"{label[kind]}: {m.group(0)}", detail=quote, quote=quote, seg=int(seq),
                                     same_as=known.get(label[kind], "")))
    return CourseItemsOut(items=items)


_QUIZ_BLOCK = re.compile(r"^\[(A\d+)\] (.*?)\n(.*?)(?=\n\n\[A\d+\] |\n\n문제 \d+개)", re.DOTALL | re.MULTILINE)


def quiz(user: str) -> QuizGenOut:
    """스튜디오 퀴즈 — 조각마다 첫 문장을 정답으로, 부정한 문장과 다른 조각 첫 문장을 오답으로. 정답 위치는 번호로 돌린다."""
    blocks = _QUIZ_BLOCK.findall(user)
    firsts = [(_sentences(_strip_md(body)) or [title])[0][:120] for _, title, body in blocks]
    items = []
    for i, (ref, title, _body) in enumerate(blocks):
        right = firsts[i]
        wrong = [_negate(right)[:120]] + [f for j, f in enumerate(firsts) if j != i and f != right][:2]
        wrong += [f"{title}와 관계없는 설명 {k}" for k in range(3 - len(wrong))]
        choices = wrong[:3]
        pos = i % 4
        choices.insert(pos, right)
        if len(set(choices)) < 4:
            choices = [right, f"{title}의 반대 설명", f"{title}와 무관한 정의", f"{title}의 예외"]
            pos = 0
        rationales = [f"원문과 같다: {c}" if k == pos else f"원문과 다르다 — {right[:60]}" for k, c in enumerate(choices)]
        items.append(QuizGenItem(explanation=right, question=f"{title}에 대한 설명으로 옳은 것은?",
                                 choices=choices, answer_index=pos, rationales=rationales, hint=f"{title}의 정의를 떠올려 보자", ref=ref))
    return QuizGenOut(items=items)


def _bigrams(text: str) -> set[str]:
    t = re.sub(r"\s+", "", text.lower())
    return {t[i : i + 2] for i in range(len(t) - 1)}


_EVIDENCE = re.compile(r"\[E(\d+)\] [^\n]*\n(.*?)(?=\n\n\[E\d+\]|\n\n|\Z)", re.DOTALL)


def _concept_cards(user: str):
    """개념마다 카드(측정 하네스 배선 확인용) — 근거 E번호마다 첫 문장을 답으로, 요청 장수만큼 번갈아."""
    name = _between(user, "## 개념: ", "\n").split(" (=")[0].strip() or "this concept"
    ev = [(int(i), body.strip()) for i, body in _EVIDENCE.findall(user)] or [(1, name)]
    n = int(m.group(1)) if (m := re.search(r"카드 (\d+)장", user)) else 1
    return [ConceptCardGen(type="recall", ref=ev[k % len(ev)][0],
                           question=f"What does the material say about {name}?" + (f" ({k + 1})" if k else ""),
                           answer=_grounded_prefix(ev[k % len(ev)][1])) for k in range(n)]


def concept_cards(user: str) -> ConceptCardsGen:
    return ConceptCardsGen(cards=_concept_cards(user))


def concept_explain(user: str) -> ConceptExplainGen:
    m = re.search(r"\[S1\] [^\n]*\n(.*?)(?=\n\[S\d+\]|\n\n|\Z)", user, re.DOTALL)
    return ConceptExplainGen(sentences=[ExplainSentenceGen(kind="doc", refs=[1], text=_grounded_prefix((m.group(1) if m else "설명").strip()))])


def exam_style(user: str) -> ExamStyleGen:
    """출제 경향 — 메모에 '서술'이 있으면 서술형을 늘린다(규칙 흉내)."""
    essay = 40 if "서술" in user else 10
    return ExamStyleGen(mcq=90 - essay, short=10, essay=essay, difficulty="medium",
                        tips=["정의보다 차이를 묻는다"], emphasis=[])


_MOCK_BLOCK = re.compile(r"^\[(A\d+)\] \((객관식|단답형|서술형)\) (.*?)\n(.*?)(?=\n\n\[A\d+\] |\n\n문제 \d+개)", re.DOTALL | re.MULTILINE)
_MOCK_KIND = {"객관식": "mcq", "단답형": "short", "서술형": "essay"}


def mock_exam(user: str) -> MockGenOut:
    """모의고사 — 조각마다 지정된 유형으로: 객관식은 퀴즈 규칙, 단답은 제목, 서술은 첫 두 문장을 모범답안으로."""
    items = []
    for i, (ref, label, title, body) in enumerate(_MOCK_BLOCK.findall(user)):
        sents = _sentences(_strip_md(body)) or [title]
        kind = _MOCK_KIND[label]
        if kind == "mcq":
            right = sents[0][:120]
            choices = [f"{title}의 반대 설명", f"{title}와 무관한 정의", f"{title}의 예외"]
            choices.insert(i % 4, right)
            items.append(MockItemGen(explanation=f"원문: {right}", kind=kind, question=f"{title}에 대한 설명으로 옳은 것은?",
                                     choices=choices, answer_index=i % 4, ref=ref))
        elif kind == "short":
            items.append(MockItemGen(explanation=f"원문: {sents[0][:120]}", kind=kind, question=f"다음 설명에 해당하는 용어는? {sents[0][:100]}",
                                     answer=title[:40], accept=[], ref=ref))
        else:
            items.append(MockItemGen(explanation=f"원문: {sents[0][:120]}", kind=kind, question=f"{title}에 대해 설명하시오.",
                                     answer=" ".join(sents[:2])[:400], rubric=[s[:80] for s in (sents + sents)[:2]], ref=ref))
    return MockGenOut(items=items)


_STUDIO_BLOCK = re.compile(r"^\[(S\d+)\] (.*?)\n(.*?)(?=\n\n\[S\d+\] |\n\nJSON으로)", re.DOTALL | re.MULTILINE)


def studio(user: str) -> StudioGen:
    """스튜디오 — 근거 조각마다 첫 문장을 그대로 한 줄로(인용 검증을 통과하게). 오디오는 A·B 번갈아 + 연결 말 한 줄."""
    blocks = _STUDIO_BLOCK.findall(user)
    audio = "오디오 개요" in user.split("## 근거 조각")[0]
    lines = []
    for i, (ref, title, body) in enumerate(blocks):
        first = (_sentences(_strip_md(body)) or [title])[0][:160]
        lines.append(StudioLineGen(text=first, refs=[ref], label=None if audio else title[:30], speaker=("A" if i % 2 == 0 else "B") if audio else None))
    if audio:
        lines.insert(0, StudioLineGen(text="좋아요, 함께 시작해 볼까요?", refs=[], speaker="B"))
        return StudioGen(title="대화", sections=[StudioSectionGen(heading="대화", lines=lines)])
    half = max(1, len(lines) // 2)
    return StudioGen(title="정리", sections=[StudioSectionGen(heading="핵심", lines=lines[:half]),
                                           StudioSectionGen(heading="더 보기", lines=lines[half:] or lines[:1])])

def deck(user: str) -> DeckGen:
    """슬라이드 — 근거 조각 첫 문장을 그대로 글머리로(인용 검증을 통과하게). 글머리 장 하나 + 흐름 장 하나(조각이 셋 이상이면)."""
    blocks = _STUDIO_BLOCK.findall(user)
    firsts = [((_sentences(_strip_md(body)) or [title])[0][:58], ref) for ref, title, body in blocks]
    slides = [SlideGen(layout="bullets", heading=blocks[0][1][:20] if blocks else "핵심", icon="lightbulb",
                       points=[SlidePointGen(text=t, refs=[r]) for t, r in firsts[:2]],
                       narration=firsts[0][0] if firsts else "", narration_refs=[firsts[0][1]] if firsts else [])]
    if len(firsts) >= 3:
        slides.append(SlideGen(layout="flow", heading="흐름", icon="route",
                               points=[SlidePointGen(text=t, refs=[r]) for t, r in firsts[:3]]))
    return DeckGen(title="정리", slides=slides)


def translate(user: str) -> TranslateGen:
    """번역 — 옮길 조각을 그대로 '[번역] '을 붙여(네트워크 없이 화면·배선 확인용)."""
    part = user.split("## 옮길 조각", 1)[-1].split("JSON으로", 1)[0].strip()
    return TranslateGen(ko=f"[번역] {part[:300]}")


_HANDLERS = {
    "TranslateGen": translate,
    "DeckGen": deck,
    "ConceptCardsGen": concept_cards,
    "ConceptExplainGen": concept_explain,
    "GeneratedCardDraft": card,
    "MergeVerdictOut": merge_verdict,
    "PageTranscriptOut": page_transcript,
    "DocumentProfileOut": document_profile,
    "SectionConceptsOut": section_concepts,
    "ConceptReduceOut": concept_reduce,
    "SkeletonEdgesOut": skeleton_edges,
    "AssistantComposeOut": assistant_compose,
    "WebComposeOut": web_compose,
    "LectureNoteOut": lecture_note,
    "QuizGenOut": quiz,
    "ExamStyleGen": exam_style,
    "MockGenOut": mock_exam,
    "StudioGen": studio,
    "CourseItemsOut": course_items,
}


@dataclass
class HeuristicMockLLMProvider(MockLLMProvider):
    """캔드 응답이 등록돼 있으면 그것을, 없으면 규칙 기반 응답을 돌려준다."""

    model: str = "mock/heuristic"

    def structured(
        self,
        schema: type[T],
        *,
        system: str,
        user: str,
        schema_name: str | None = None,
        temperature: float = 0.0,
        max_repair_attempts: int = 1,
        images: Sequence[ImageInput] = (),
        check: Check | None = None,
        max_tokens: int | None = None,
    ) -> LLMResult:
        name = schema_name or schema.__name__
        if self.responses.get(name):
            return super().structured(schema, system=system, user=user, schema_name=schema_name, images=images,
                                      max_repair_attempts=max_repair_attempts, check=check, max_tokens=max_tokens)
        handler = _HANDLERS.get(name)
        if handler is None:
            raise StructuredOutputError(f"HeuristicMockLLMProvider: '{name}' 규칙이 없습니다")
        self.calls.append({"schema": name, "system": system, "user": user})
        parsed = handler(user)
        if not isinstance(parsed, schema):
            raise TypeError(f"규칙 응답이 {schema.__name__} 인스턴스가 아닙니다: {type(parsed).__name__}")
        return LLMResult(parsed=parsed, usage=Usage(0, 0), model=self.model, attempts=1)

    def tool_step(self, messages: list[dict], tools: list[dict], *, temperature: float = 0.0,
                  tool_choice: str | None = None, max_tokens: int | None = None) -> ToolStep:
        """등록한 걸음이 없으면: 첫 걸음에 질문으로 자료 검색 한 번, 그다음 끝 — mock 서버에서도 질문칸이 자료를 찾는다."""
        if self._steps:
            return super().tool_step(messages, tools, temperature=temperature, tool_choice=tool_choice, max_tokens=max_tokens)
        self.calls.append({"tool_step": len(messages), "tools": [t["function"]["name"] for t in tools], "tool_choice": tool_choice})
        names = {t["function"]["name"] for t in tools}
        if any(m.get("role") == "tool" for m in messages):
            return ToolStep([], "완료", Usage(0, 0), self.model)
        if "search_documents" not in names:   # 로비 — 원문 대신 수업 정보를 본다
            return (ToolStep([ToolCall("mock-course", "get_course_info", "{}")], "", Usage(0, 0), self.model)
                    if "get_course_info" in names else ToolStep([], "완료", Usage(0, 0), self.model))
        question = next((m["content"] for m in messages if m.get("role") == "user"), "")
        return ToolStep([ToolCall("mock-search", "search_documents", json.dumps({"query": question[:300]}, ensure_ascii=False))],
                        "", Usage(0, 0), self.model)
