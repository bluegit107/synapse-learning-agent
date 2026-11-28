"""검색 3채널의 DB 질의 — dense/sparse/graph. RRF 융합 자체는 core/fusion.py(순수)가 한다.

계층 규칙상 DB 질의는 core/에 두지 않는다. core/fusion.py는 이미 순수 함수라
그대로 두고, 이 모듈이 각 채널의 순위 리스트를 만들어 core.fusion.reciprocal_rank_fusion에
넘기는 접착부 역할만 한다.

밑줄 프리픽스는 "agents/ 안에서만 쓴다"는 뜻이다.
"""
from __future__ import annotations

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

DENSE_TOP_K = 50
SPARSE_TOP_K = 50
GRAPH_TOP_K = 50
GRAPH_MAX_DEPTH = 2  # 토큰 예산 — 2-hop 이상은 노이즈가 더 늘어난다

# 노트북 범위(collection_id) — 채널마다 같은 조건. 예전에는 사용자 전체에서 상위 N개를 뽑은 뒤 노트북으로 걸러,
# 노트북이 많아지면 이 노트북 자료가 상위 N에 못 들어 "자료에는 없습니다"가 났다(11-16 검토).
_IN_COLLECTION = " AND {col} IN (SELECT id FROM source_documents WHERE collection_id = :collection_id)"


def _scope(col: str, collection_id: UUID | None) -> tuple[str, dict]:
    return (_IN_COLLECTION.format(col=col), {"collection_id": str(collection_id)}) if collection_id else ("", {})


def dense_search(db: Session, user_id: UUID, query_vector: list[float], top_k: int = DENSE_TOP_K,
                 collection_id: UUID | None = None) -> list[UUID]:
    """pgvector HNSW 코사인 근접 검색. `<=>`는 코사인 거리(작을수록 유사).
    HNSW는 후보(ef_search)를 먼저 고르고 WHERE로 거르므로, 거르는 조건이 좁으면 결과가 모자란다 — pgvector 0.8의
    iterative scan을 켜 모자라면 더 훑게 한다(그 전 버전에서는 이름만 있는 설정이라 무해하다)."""
    where, extra = _scope("source_id", collection_id)
    db.execute(text("SELECT set_config('hnsw.iterative_scan', 'strict_order', true)"))
    rows = db.execute(
        text(
            f"""
            SELECT id FROM atomic_documents
            WHERE user_id = :user_id AND dense IS NOT NULL{where}
            ORDER BY dense <=> (:qvec)::vector
            LIMIT :top_k
            """
        ),
        {"user_id": str(user_id), "qvec": _vector_literal(query_vector), "top_k": top_k, **extra},
    ).all()
    return [row[0] for row in rows]


def sparse_search(db: Session, user_id: UUID, query_text: str, top_k: int = SPARSE_TOP_K,
                  collection_id: UUID | None = None) -> list[UUID]:
    """tsvector(GIN) 어휘 검색. BGE-M3 lexical weight 대신 이 정한 fallback 채널."""
    if not query_text or not query_text.strip():
        return []
    where, extra = _scope("source_id", collection_id)
    rows = db.execute(
        text(
            f"""
            SELECT id FROM atomic_documents
            WHERE user_id = :user_id AND tsv @@ plainto_tsquery('simple', :q){where}
            ORDER BY ts_rank(tsv, plainto_tsquery('simple', :q)) DESC
            LIMIT :top_k
            """
        ),
        {"user_id": str(user_id), "q": query_text, "top_k": top_k, **extra},
    ).all()
    return [row[0] for row in rows]


def graph_search(db: Session, user_id: UUID, query_text: str, top_k: int = GRAPH_TOP_K,
                 collection_id: UUID | None = None) -> list[UUID]:
    """질의 엔티티 앵커링 → 2-hop 이웃의 원자문서. 관계형 질의가 아니면 빈 리스트.

    앵커링은 규칙 기반 표면형 일치로 한다(4.2: "ML 분류기는 과설계"). 사용자의 엔티티
    이름이 질의 문자열에 그대로 등장하는지만 본다 — 정교한 NER은 여기서 하지 않는다.
    """
    if not query_text or not query_text.strip():
        return []
    anchors = _anchor_entities(db, user_id, query_text)
    if not anchors:
        return []
    where, extra = _scope("ad.source_id", collection_id)
    rows = db.execute(
        text(
            f"""
            WITH RECURSIVE nb(id, depth) AS (
                SELECT unnest((:anchors)::uuid[]), 0
              UNION
                SELECT CASE WHEN r.subject_id = nb.id THEN r.object_id ELSE r.subject_id END, nb.depth + 1
                FROM nb JOIN relations r
                  ON (r.subject_id = nb.id OR r.object_id = nb.id)
                WHERE nb.depth < :max_depth AND r.user_id = :user_id
            )
            SELECT DISTINCT m.atomic_id
            FROM mentions m
            JOIN (SELECT DISTINCT id FROM nb WHERE depth >= 0) AS reachable ON reachable.id = m.entity_id
            JOIN atomic_documents ad ON ad.id = m.atomic_id
            WHERE ad.user_id = :user_id{where}
            LIMIT :top_k
            """
        ),
        {
            "anchors": [str(a) for a in anchors],
            "max_depth": GRAPH_MAX_DEPTH,
            "user_id": str(user_id),
            "top_k": top_k,
            **extra,
        },
    ).all()
    return [row[0] for row in rows]


def fetch_bodies(db: Session, atomic_ids: list[UUID]) -> dict[UUID, str]:
    """citation.verify에 넘길 {id: body_md}. 이번 턴에 검색된 것만 — 전체 코퍼스를 넘기면
    UNKNOWN_SOURCE 검사가 무력화된다(4.3)."""
    if not atomic_ids:
        return {}
    rows = db.execute(
        text("SELECT id, body_md FROM atomic_documents WHERE id = ANY((:ids)::uuid[])"),
        {"ids": [str(i) for i in atomic_ids]},
    ).all()
    return {row[0]: row[1] for row in rows}


def _anchor_entities(db: Session, user_id: UUID, query_text: str) -> list[UUID]:
    """질의 → 앵커 엔티티. 승격 게이트와 같은 표기 정규화(core/normalize)로 맞춘다:
    질의의 정규화 n-gram 키가 엔티티의 norm_key와 같으면 앵커다 — "processes"로 물어도 "process"가 잡힌다.
    정규화 키가 없는 이전 엔티티는 이름 부분일치로 보되, 한 글자 이름("C", "P")은 거의 모든 질의에 우연히 걸려
    무관한 2-hop 이웃을 끌어오므로 제외한다."""
    from app.core.normalize import ngram_keys, tokens

    rows = db.execute(
        text("SELECT id, name, norm_key FROM entities WHERE user_id = :user_id"),
        {"user_id": str(user_id)},
    ).all()
    toks = tokens(query_text)
    keys = ngram_keys(toks)
    joined = "".join(toks)
    lowered = query_text.lower()
    out = []
    for entity_id, name, key in rows:
        if not name or len(name.strip()) < 2:
            continue
        if key and (key in keys or (not key.isascii() and len(key) >= 2 and key in joined)) or not key and name.lower() in lowered:
            out.append(entity_id)
    return out


def _vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(repr(float(x)) for x in vector) + "]"
