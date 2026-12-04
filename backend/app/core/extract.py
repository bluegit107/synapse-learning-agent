"""1차 후보 추출 — 비용은 통계에 맡기고 판단은 LLM에 남긴다.

이전에는 KeyBERT(임베딩 유사도)를 썼다. 후보 하나를 고르려고 원자문서마다 본문+후보 n-gram 전체를 임베딩해서
임베딩 왕복이 인제스천 누적 시간의 가장 큰 몫(109분/3,737회)이 됐다 — "LLM에게 줄 힌트"에 쓰던 비용이다.
지금은 YAKE(Campos et al., 2020) 방식의 **단일 문서 통계 특징**만 쓴다: 임베딩·모델·외부 호출 없음, 결정적.
YAKE 패키지(LGPL)를 의존성으로 들이지 않고 필요한 특징만 옮겼다 — 후보 어휘를 만드는 용도라 순위의 미세한
차이는 결과에 영향이 없다(빈도 집계는 core/candidates.py, 노드·카드 대상은 개념 지도 agents/skeleton이 정한다).

개체 후보(spaCy/Kiwi NER)는 여기 없다 — 이유는 이전과 같다(known_gaps).
"""
from __future__ import annotations

import math
import re
from collections import defaultdict

# 영어 기능어 + 강의·교재 본문에 흔한 서술 동사. 후보의 앞뒤에 오면 그 n-gram은 버린다.
_STOP = frozenset(["a", "an", "the", "and", "or", "but", "if", "then", "else", "when", "while", "of", "to", "in", "on", "at", "by", "for", "with", "from", "into", "onto", "over", "under", "about", "as", "is", "are", "was", "were", "be", "been", "being", "do", "does", "did", "done", "has", "have", "had", "having", "can", "could", "may", "might", "must", "shall", "should", "will", "would", "not", "no", "nor", "so", "than", "too", "very", "just", "only", "also", "each", "every", "all", "any", "both", "either", "neither", "some", "such", "same", "other", "another", "more", "most", "less", "least", "few", "many", "much", "this", "that", "these", "those", "it", "its", "it's", "they", "them", "their", "there", "here", "what", "which", "who", "whom", "whose", "why", "how", "where", "i", "we", "you", "he", "she", "his", "her", "our", "your", "my", "me", "us", "one", "two", "three", "first", "second", "third", "new", "use", "used", "uses", "using", "via", "per", "etc", "e.g", "i.e", "eg", "ie", "vs", "get", "gets", "got", "make", "makes", "made", "call", "calls", "called", "return", "returns", "returned", "run", "runs", "running", "go", "goes", "see", "show", "shows", "shown", "let", "lets", "like", "need", "needs", "needed", "give", "gives", "given", "take", "takes", "taken", "way", "ways", "thing", "things", "example", "examples", "following", "follow", "case", "cases", "part", "note", "notes", "slide", "slides", "page", "chapter", "figure", "fig", "table", "today", "lecture", "next", "previous", "now", "later", "again", "still", "after", "before", "however", "since", "because", "thus", "therefore", "although", "though", "until", "during", "within", "without", "between", "among", "across", "whether", "either", "instead", "rather", "also", "yet", "even", "ever", "never", "always", "often", "usually", "typically", "generally", "simply", "actually", "already"])
_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9_\-'/]*[A-Za-z0-9]|[A-Za-z]|[0-9]+|[가-힣]+")  # "I/O"는 한 단어
_SENT_SPLIT = re.compile(r"(?<=[.!?;:])\s+|\n+")
MAX_NGRAM = 3


def _sentences(text: str) -> list[list[str]]:
    return [toks for toks in (_TOKEN.findall(s) for s in _SENT_SPLIT.split(text)) if toks]


def _word_scores(sents: list[list[str]]) -> dict[str, float]:
    """YAKE 단어 점수 S(w) — 낮을수록 중요. 특징: 대문자 표기(T_case), 첫 등장 위치(T_pos),
    빈도(T_freq), 좌우 문맥 다양성(T_rel), 여러 문장에 퍼진 정도(T_sent)."""
    tf: dict[str, int] = defaultdict(int)
    upper: dict[str, int] = defaultdict(int)
    positions: dict[str, list[int]] = defaultdict(list)
    left: dict[str, set[str]] = defaultdict(set)
    right: dict[str, set[str]] = defaultdict(set)
    for si, toks in enumerate(sents):
        for ti, tok in enumerate(toks):
            w = tok.lower()
            tf[w] += 1
            positions[w].append(si)
            if tok[0].isupper() and ti > 0 or tok.isupper() and len(tok) > 1:
                upper[w] += 1
            if ti > 0:
                left[w].add(toks[ti - 1].lower())
            if ti + 1 < len(toks):
                right[w].add(toks[ti + 1].lower())
    content = [tf[w] for w in tf if w not in _STOP]
    if not content:
        return {}
    mean = sum(content) / len(content)
    std = math.sqrt(sum((c - mean) ** 2 for c in content) / len(content))
    max_tf = max(content)
    n_sent = len(sents)
    scores: dict[str, float] = {}
    for w, f in tf.items():
        t_case = max(upper[w], 0) / (1 + math.log(f))
        t_pos = math.log(math.log(3 + sorted(positions[w])[len(positions[w]) // 2]))
        t_freq = f / (mean + std)
        t_rel = 1 + (len(left[w]) + len(right[w])) / (2 * f) * (f / max_tf)
        t_sent = len(set(positions[w])) / n_sent
        scores[w] = (t_rel * t_pos) / (t_case + t_freq / t_rel + t_sent / t_rel)
    return scores


def extract_keyword_candidates(text: str, top_n: int = 10) -> list[str]:
    """원자문서 하나에서 키프레이즈 후보(원문 표기). 짧거나 비어 있어도 예외 없이 빈 리스트 —
    이 단계는 후보 어휘를 넓히는 용도라 실패가 파이프라인을 막으면 안 된다."""
    if not text or not text.strip():
        return []
    sents = _sentences(text)
    ws = _word_scores(sents)
    if not ws:
        return []
    cand_tf: dict[str, int] = defaultdict(int)
    surface: dict[str, str] = {}
    for toks in sents:
        for i in range(len(toks)):
            for n in range(1, MAX_NGRAM + 1):
                gram = toks[i:i + n]
                if len(gram) < n:
                    break
                low = [t.lower() for t in gram]
                if low[0] in _STOP or low[-1] in _STOP or any(t in _STOP and t != "of" for t in low[1:-1]):
                    continue
                if all(t.isdigit() for t in low) or (n == 1 and len(low[0]) < 3 and not gram[0].isupper()):
                    continue
                key = " ".join(low)
                cand_tf[key] += 1
                surface.setdefault(key, " ".join(gram))
    scored: list[tuple[float, str]] = []
    for key, f in cand_tf.items():
        words = key.split()
        prod = math.prod(ws.get(w, 1.0) for w in words)
        total = sum(ws.get(w, 1.0) for w in words)
        scored.append((prod / (f * (1 + total)), key))
    scored.sort()
    out: list[str] = []
    chosen: list[str] = []
    for _s, key in scored:
        # 이미 고른 후보와 단어열이 겹치는(한쪽이 다른 쪽에 포함되는) 후보는 다양성을 위해 건너뛴다(MMR 대신 쓰는 단순 규칙)
        padded = f" {key} "
        if any(padded in f" {c} " or f" {c} " in padded for c in chosen) or not is_plausible_entity_name(surface[key]):
            continue
        chosen.append(key)
        out.append(surface[key])
        if len(out) >= top_n:
            break
    return out


# 코드 조각에서나 나오는 기호. 개념 이름에는 거의 쓰이지 않는다("tid[0]", "&val", "n+m1+m2", "x = y").
_CODE_CHARS = set("[]{}&*=+;<>|\\`$#@~^")


def is_plausible_entity_name(name: str) -> bool:
    """LLM이 뽑은 개체 이름 중 명백한 쓰레기를 결정적으로 거른다(비용 0, 판단은 LLM 몫으로 남긴다).

    실제 강의 PDF 점검에서 `x`, `.`, `i`, `tid[0]`, `&val`, `n+m1+m2` 같은 코드 조각이 개념 노드가 되어
    그래프(고립 노드 목록)를 오염시켰다. 다만 대문자 한 글자는 남긴다 — "C"(언어), 세마포어의 "P"/"V" 연산.
    """
    n = name.strip()
    if not n or not any(ch.isalnum() for ch in n):
        return False
    if len(n) == 1 and not n.isupper():
        return False
    return not any(ch in _CODE_CHARS for ch in n)
