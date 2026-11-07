"""프론트엔드 픽스처 생성기 — 실제 백엔드 없이 UI를 끝까지 만들기 위한 데이터.

설계 요구사항(사용자 지정):
  - 최소 3레벨 계층 (도메인 → 하위영역 → 주제 → 개념)
  - 최소 3단계 선행관계 체인
  - 3개 상위 노드군, 노드군을 넘나드는 연관은 점선으로 연하게
  - 각 단위문서에 추적 가능한 태그 (원본문서 / 대분류 / 소분류 / 출처신뢰도 / 기능태그)

주의: 이 파일은 개발용 픽스처이지 제품 데이터가 아니다.
      실제 파이프라인이 붙으면 같은 스키마를 백엔드가 생성한다(계약).
"""

from __future__ import annotations

import json
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "frontend/src/fixtures/graph-sample.json"

# --- 원본 문서 (단위문서의 출처 추적용) ---------------------------------------
SOURCES = {
    "csapp": {
        "doc_id": "doc_csapp",
        "title": "Computer Systems: A Programmer's Perspective (3rd ed.)",
        "type": "textbook",        # textbook | paper | lecture | web | user_note
        "credibility": "high",
        "authors": "Bryant & O'Hallaron",
        "year": 2015,
    },
    "hp": {
        "doc_id": "doc_hennessy",
        "title": "Computer Architecture: A Quantitative Approach (6th ed.)",
        "type": "textbook",
        "credibility": "high",
        "authors": "Hennessy & Patterson",
        "year": 2017,
    },
    "osc": {
        "doc_id": "doc_osconcepts",
        "title": "Operating System Concepts (10th ed.)",
        "type": "textbook",
        "credibility": "high",
        "authors": "Silberschatz et al.",
        "year": 2018,
    },
    "clrs": {
        "doc_id": "doc_clrs",
        "title": "Introduction to Algorithms (4th ed.)",
        "type": "textbook",
        "credibility": "high",
        "authors": "Cormen et al.",
        "year": 2022,
    },
    "paper_tomasulo": {
        "doc_id": "doc_tomasulo1967",
        "title": "An Efficient Algorithm for Exploiting Multiple Arithmetic Units",
        "type": "paper",
        "credibility": "high",
        "authors": "R. M. Tomasulo",
        "year": 1967,
    },
    "lecture_ca": {
        "doc_id": "doc_lecture_ca_w7",
        "title": "컴퓨터구조 7주차 강의노트",
        "type": "lecture",
        "credibility": "medium",
        "authors": "담당교수",
        "year": 2026,
    },
    "web_blog": {
        "doc_id": "doc_web_cachelatency",
        "title": "캐시 지연 시간 실측 정리 (개인 블로그)",
        "type": "web",
        "credibility": "low",
        "authors": "unknown",
        "year": 2024,
    },
    "mynote": {
        "doc_id": "doc_usernote_0912",
        "title": "내 생각 정리 — 파이프라인과 스케줄링의 유사성",
        "type": "user_note",
        "credibility": "unverified",
        "authors": "me",
        "year": 2026,
    },
}

# --- 계층: 도메인 > 하위영역 > 주제 (개념 노드는 주제 아래 리프) ----------------
# cluster_path가 계층을 표현한다. 간선으로 계층을 그리지 않는다(semantic zoom).
CLUSTERS = {
    "cs.arch":            {"label": "컴퓨터구조",   "depth": 0, "parent": None},
    "cs.arch.pipeline":   {"label": "파이프라인",   "depth": 1, "parent": "cs.arch"},
    "cs.arch.memory":     {"label": "메모리 계층",  "depth": 1, "parent": "cs.arch"},
    "cs.arch.pipeline.hazard":  {"label": "해저드",     "depth": 2, "parent": "cs.arch.pipeline"},
    "cs.arch.pipeline.ooo":     {"label": "비순차 실행", "depth": 2, "parent": "cs.arch.pipeline"},
    "cs.arch.memory.cache":     {"label": "캐시",       "depth": 2, "parent": "cs.arch.memory"},
    "cs.arch.memory.vm":        {"label": "가상 메모리", "depth": 2, "parent": "cs.arch.memory"},

    "cs.os":              {"label": "운영체제",     "depth": 0, "parent": None},
    "cs.os.sched":        {"label": "스케줄링",     "depth": 1, "parent": "cs.os"},
    "cs.os.mem":          {"label": "메모리 관리",  "depth": 1, "parent": "cs.os"},
    "cs.os.conc":         {"label": "동시성",       "depth": 1, "parent": "cs.os"},
    "cs.os.sched.algo":   {"label": "스케줄링 알고리즘", "depth": 2, "parent": "cs.os.sched"},
    "cs.os.mem.paging":   {"label": "페이징",       "depth": 2, "parent": "cs.os.mem"},
    "cs.os.conc.sync":    {"label": "동기화",       "depth": 2, "parent": "cs.os.conc"},

    "cs.algo":            {"label": "알고리즘·자료구조", "depth": 0, "parent": None},
    "cs.algo.complexity": {"label": "복잡도",       "depth": 1, "parent": "cs.algo"},
    "cs.algo.graph":      {"label": "그래프 알고리즘", "depth": 1, "parent": "cs.algo"},
    "cs.algo.ds":         {"label": "자료구조",     "depth": 1, "parent": "cs.algo"},
    "cs.algo.graph.short": {"label": "최단경로",    "depth": 2, "parent": "cs.algo.graph"},
    "cs.algo.ds.tree":    {"label": "트리",         "depth": 2, "parent": "cs.algo.ds"},
    "cs.algo.complexity.amortized": {"label": "상각분석", "depth": 2, "parent": "cs.algo.complexity"},
}

# (id, 제목, cluster_path, 출처키, 기능태그, 학습상태, 본문요약)
# state: mastered | due | weak | unlearned | (isolated는 degree=0으로 파생)
N = [
    # ===== 컴퓨터구조 / 파이프라인 =====
    ("arch_instr_cycle", "명령어 사이클", "cs.arch.pipeline", "csapp", ["definition"], "mastered",
     "하나의 명령어가 인출·해독·실행·메모리·쓰기 단계를 거치는 기본 주기."),
    ("arch_pipelining", "파이프라이닝", "cs.arch.pipeline", "hp", ["definition", "mechanism"], "mastered",
     "명령어 단계를 겹쳐 실행해 처리량을 높이는 기법. 지연시간은 줄지 않는다."),
    ("arch_pipeline_stage", "파이프라인 5단계", "cs.arch.pipeline", "lecture_ca", ["mechanism"], "due",
     "IF, ID, EX, MEM, WB의 고전적 5단 분할."),
    ("arch_throughput", "처리량과 지연시간", "cs.arch.pipeline", "hp", ["definition", "contrast"], "due",
     "파이프라이닝이 개선하는 것은 처리량이지 개별 명령어의 지연시간이 아니다."),
    ("arch_hazard", "해저드", "cs.arch.pipeline.hazard", "hp", ["definition"], "weak",
     "파이프라인의 다음 사이클 진행을 막는 조건의 총칭."),
    ("arch_data_hazard", "데이터 해저드 (RAW)", "cs.arch.pipeline.hazard", "csapp", ["definition", "example"], "weak",
     "이전 명령의 결과를 쓰기 전에 다음 명령이 읽으려 할 때 발생."),
    ("arch_control_hazard", "제어 해저드", "cs.arch.pipeline.hazard", "hp", ["definition"], "weak",
     "분기 결과가 확정되기 전 다음 명령을 인출해야 해서 발생."),
    ("arch_forwarding", "포워딩", "cs.arch.pipeline.hazard", "csapp", ["mechanism", "solution"], "weak",
     "ALU 결과를 레지스터 파일을 거치지 않고 직접 전달해 RAW 스톨을 줄인다."),
    ("arch_stall", "스톨과 버블", "cs.arch.pipeline.hazard", "lecture_ca", ["mechanism"], "due",
     "해저드 해소를 위해 빈 사이클을 삽입하는 것."),
    ("arch_branch_pred", "분기 예측", "cs.arch.pipeline.hazard", "hp", ["mechanism", "solution"], "weak",
     "분기 방향을 추측해 제어 해저드의 비용을 줄인다."),
    ("arch_ooo", "비순차 실행", "cs.arch.pipeline.ooo", "hp", ["definition", "mechanism"], "unlearned",
     "의존성이 없는 명령을 프로그램 순서와 다르게 실행."),
    ("arch_tomasulo", "토마술로 알고리즘", "cs.arch.pipeline.ooo", "paper_tomasulo", ["mechanism"], "unlearned",
     "예약 스테이션과 공통 데이터 버스로 동적 스케줄링을 구현."),
    ("arch_reg_rename", "레지스터 리네이밍", "cs.arch.pipeline.ooo", "hp", ["mechanism", "solution"], "unlearned",
     "WAR·WAW 거짓 의존성을 물리 레지스터 재매핑으로 제거."),
    ("arch_rob", "재정렬 버퍼", "cs.arch.pipeline.ooo", "hp", ["mechanism"], "unlearned",
     "비순차로 실행하되 순차로 커밋해 정확한 예외를 보장."),

    # ===== 컴퓨터구조 / 메모리 =====
    ("arch_locality", "지역성 원리", "cs.arch.memory", "csapp", ["principle"], "mastered",
     "시간적·공간적 지역성이 캐시가 동작하는 근본 이유."),
    ("arch_mem_hier", "메모리 계층", "cs.arch.memory", "csapp", ["definition"], "mastered",
     "속도·용량·비용의 트레이드오프를 층으로 구성."),
    ("arch_cache", "캐시 메모리", "cs.arch.memory.cache", "csapp", ["definition"], "due",
     "자주 쓰는 데이터를 CPU 가까이 두는 작고 빠른 저장소."),
    ("arch_cache_map", "캐시 사상 방식", "cs.arch.memory.cache", "hp", ["mechanism", "contrast"], "weak",
     "직접 사상, 완전 연관, 집합 연관의 트레이드오프."),
    ("arch_cache_miss", "캐시 미스 3종", "cs.arch.memory.cache", "csapp", ["taxonomy"], "weak",
     "강제·용량·충돌 미스."),
    ("arch_cache_latency", "캐시 계층별 지연시간", "cs.arch.memory.cache", "web_blog", ["data"], "due",
     "L1 약 4사이클, L2 약 12사이클, 메모리 200사이클대. 출처 신뢰도 낮음."),
    ("arch_vm", "가상 메모리", "cs.arch.memory.vm", "csapp", ["definition"], "due",
     "물리 메모리를 추상화해 각 프로세스에 독립 주소공간을 제공."),
    ("arch_tlb", "TLB", "cs.arch.memory.vm", "csapp", ["mechanism"], "weak",
     "페이지 테이블 조회를 캐싱하는 전용 하드웨어."),
    ("arch_page_table", "페이지 테이블", "cs.arch.memory.vm", "csapp", ["mechanism"], "due",
     "가상 페이지를 물리 프레임으로 사상하는 자료구조."),

    # ===== 운영체제 =====
    ("os_process", "프로세스", "cs.os", "osc", ["definition"], "mastered",
     "실행 중인 프로그램의 인스턴스."),
    ("os_thread", "스레드", "cs.os", "osc", ["definition", "contrast"], "mastered",
     "프로세스 내 실행 흐름 단위. 주소공간을 공유한다."),
    ("os_context_switch", "문맥 교환", "cs.os", "osc", ["mechanism"], "due",
     "CPU를 다른 프로세스에 넘길 때 상태를 저장·복원하는 과정."),
    ("os_sched", "CPU 스케줄링", "cs.os.sched", "osc", ["definition"], "due",
     "준비 큐의 프로세스 중 다음 실행 대상을 고르는 문제."),
    ("os_preemption", "선점과 비선점", "cs.os.sched", "osc", ["contrast"], "due",
     "실행 중인 프로세스를 강제로 뺏을 수 있는지 여부."),
    ("os_fcfs", "FCFS 스케줄링", "cs.os.sched.algo", "osc", ["mechanism"], "mastered",
     "도착 순서대로 처리. 호위 효과가 발생한다."),
    ("os_sjf", "SJF 스케줄링", "cs.os.sched.algo", "osc", ["mechanism"], "due",
     "실행시간이 짧은 것부터. 평균 대기시간 최적이나 기아 가능."),
    ("os_rr", "라운드 로빈", "cs.os.sched.algo", "osc", ["mechanism"], "due",
     "타임 퀀텀 단위로 순환. 응답시간이 중요할 때."),
    ("os_mlfq", "다단계 피드백 큐", "cs.os.sched.algo", "osc", ["mechanism"], "weak",
     "우선순위 큐를 여러 개 두고 동적으로 이동."),
    ("os_paging", "페이징", "cs.os.mem.paging", "osc", ["definition"], "due",
     "메모리를 고정 크기 페이지로 나눠 관리."),
    ("os_page_fault", "페이지 폴트", "cs.os.mem.paging", "osc", ["mechanism"], "weak",
     "참조한 페이지가 물리 메모리에 없을 때 발생하는 예외."),
    ("os_page_replace", "페이지 교체 알고리즘", "cs.os.mem.paging", "osc", ["taxonomy"], "weak",
     "FIFO, LRU, Optimal, Clock."),
    ("os_thrashing", "스래싱", "cs.os.mem.paging", "osc", ["definition"], "weak",
     "페이지 교체가 과도해 실질 작업이 진행되지 않는 상태."),
    ("os_race", "경쟁 조건", "cs.os.conc", "osc", ["definition"], "due",
     "실행 순서에 따라 결과가 달라지는 상태."),
    ("os_critical", "임계 구역", "cs.os.conc.sync", "osc", ["definition"], "due",
     "공유 자원에 접근하는 코드 영역."),
    ("os_mutex", "뮤텍스", "cs.os.conc.sync", "osc", ["mechanism"], "due",
     "상호 배제를 보장하는 잠금."),
    ("os_semaphore", "세마포어", "cs.os.conc.sync", "osc", ["mechanism"], "weak",
     "카운터 기반 동기화 원시. P/V 연산."),
    ("os_deadlock", "교착 상태", "cs.os.conc.sync", "osc", ["definition", "taxonomy"], "weak",
     "네 조건이 동시에 성립할 때 발생."),

    # ===== 알고리즘·자료구조 =====
    ("algo_bigo", "점근 표기법", "cs.algo.complexity", "clrs", ["definition"], "mastered",
     "입력 크기에 따른 증가율을 표현하는 표기."),
    ("algo_worst_avg", "최악·평균 분석", "cs.algo.complexity", "clrs", ["contrast"], "due",
     "어떤 입력을 가정하느냐에 따라 달라지는 분석."),
    ("algo_amortized", "상각 분석", "cs.algo.complexity.amortized", "clrs", ["definition"], "weak",
     "연산 시퀀스 전체의 평균 비용을 보는 분석."),
    ("algo_dynamic_array", "동적 배열 확장", "cs.algo.complexity.amortized", "clrs", ["example"], "weak",
     "2배 확장 시 삽입의 상각 비용이 O(1)."),
    ("algo_graph_def", "그래프 표현", "cs.algo.graph", "clrs", ["definition", "contrast"], "mastered",
     "인접 행렬과 인접 리스트의 트레이드오프."),
    ("algo_bfs", "너비 우선 탐색", "cs.algo.graph", "clrs", ["mechanism"], "mastered",
     "큐 기반 레벨 순회. 비가중 최단경로."),
    ("algo_dfs", "깊이 우선 탐색", "cs.algo.graph", "clrs", ["mechanism"], "mastered",
     "스택/재귀 기반 순회."),
    ("algo_topo", "위상 정렬", "cs.algo.graph", "clrs", ["mechanism"], "due",
     "DAG의 선행 순서를 선형화. 사이클이 있으면 불가능."),
    ("algo_dijkstra", "다익스트라", "cs.algo.graph.short", "clrs", ["mechanism"], "due",
     "음이 아닌 가중치 그래프의 단일 출발점 최단경로."),
    ("algo_bellman", "벨만-포드", "cs.algo.graph.short", "clrs", ["mechanism", "contrast"], "weak",
     "음수 간선 허용. 음수 사이클 탐지 가능."),
    ("algo_pq", "우선순위 큐", "cs.algo.ds", "clrs", ["definition"], "due",
     "최솟값/최댓값을 빠르게 꺼내는 추상 자료형."),
    ("algo_heap", "이진 힙", "cs.algo.ds.tree", "clrs", ["mechanism"], "due",
     "완전 이진 트리 기반 우선순위 큐 구현."),
    ("algo_bst", "이진 탐색 트리", "cs.algo.ds.tree", "clrs", ["definition"], "due",
     "좌 < 루트 < 우 불변식을 유지하는 트리."),
    ("algo_balanced", "균형 이진 트리", "cs.algo.ds.tree", "clrs", ["mechanism"], "weak",
     "AVL, 레드-블랙 트리로 최악 O(log n) 보장."),

    # ===== 고립 노드 (degree 0) — 진단 대상 =====
    ("arch_amdahl", "암달의 법칙", "cs.arch", "hp", ["principle"], "weak", None),
    ("os_rtos", "실시간 운영체제", "cs.os", "web_blog", ["definition"], "unlearned", None),
    ("algo_np", "NP-완전", "cs.algo.complexity", "clrs", ["definition"], "unlearned", None),
    ("my_idea_pipeline_sched", "발상: 파이프라인과 스케줄링의 유사성", "cs.arch", "mynote", ["hypothesis"], "unlearned",
     "둘 다 자원 충돌을 해소하며 처리량을 높이는 문제로 볼 수 있지 않을까?"),
]

# --- 선행관계 (REQUIRES): 최소 3단계 체인이 되도록 구성 ------------------------
# 예) 명령어사이클 → 파이프라이닝 → 해저드 → 포워딩  (4단계)
REQUIRES = [
    ("arch_instr_cycle", "arch_pipelining"),
    ("arch_pipelining", "arch_pipeline_stage"),
    ("arch_pipelining", "arch_throughput"),
    ("arch_pipeline_stage", "arch_hazard"),
    ("arch_hazard", "arch_data_hazard"),
    ("arch_hazard", "arch_control_hazard"),
    ("arch_data_hazard", "arch_forwarding"),
    ("arch_data_hazard", "arch_stall"),
    ("arch_control_hazard", "arch_branch_pred"),
    ("arch_forwarding", "arch_ooo"),
    ("arch_ooo", "arch_tomasulo"),
    ("arch_ooo", "arch_reg_rename"),
    ("arch_tomasulo", "arch_rob"),

    ("arch_locality", "arch_mem_hier"),
    ("arch_mem_hier", "arch_cache"),
    ("arch_cache", "arch_cache_map"),
    ("arch_cache", "arch_cache_miss"),
    ("arch_cache_map", "arch_cache_latency"),
    ("arch_mem_hier", "arch_vm"),
    ("arch_vm", "arch_page_table"),
    ("arch_page_table", "arch_tlb"),

    ("os_process", "os_thread"),
    ("os_process", "os_context_switch"),
    ("os_context_switch", "os_sched"),
    ("os_sched", "os_preemption"),
    ("os_sched", "os_fcfs"),
    ("os_fcfs", "os_sjf"),
    ("os_preemption", "os_rr"),
    ("os_rr", "os_mlfq"),
    ("os_sjf", "os_mlfq"),
    ("os_paging", "os_page_fault"),
    ("os_page_fault", "os_page_replace"),
    ("os_page_replace", "os_thrashing"),
    ("os_thread", "os_race"),
    ("os_race", "os_critical"),
    ("os_critical", "os_mutex"),
    ("os_mutex", "os_semaphore"),
    ("os_semaphore", "os_deadlock"),

    ("algo_bigo", "algo_worst_avg"),
    ("algo_worst_avg", "algo_amortized"),
    ("algo_amortized", "algo_dynamic_array"),
    ("algo_graph_def", "algo_bfs"),
    ("algo_graph_def", "algo_dfs"),
    ("algo_dfs", "algo_topo"),
    ("algo_bfs", "algo_dijkstra"),
    ("algo_pq", "algo_dijkstra"),
    ("algo_dijkstra", "algo_bellman"),
    ("algo_pq", "algo_heap"),
    ("algo_bst", "algo_balanced"),
    ("algo_bigo", "algo_pq"),
]

# --- 클러스터 내 일반 연관 (RELATED_TO) ---------------------------------------
RELATED = [
    ("arch_forwarding", "arch_stall"),
    ("arch_branch_pred", "arch_stall"),
    ("arch_reg_rename", "arch_rob"),
    ("arch_cache_miss", "arch_cache_map"),
    ("arch_tlb", "arch_cache"),
    ("os_mutex", "os_semaphore"),
    ("os_sjf", "os_rr"),
    ("os_thrashing", "os_sched"),
    ("algo_bfs", "algo_dfs"),
    ("algo_heap", "algo_bst"),
    ("algo_dijkstra", "algo_topo"),
]

# --- 노드군을 넘나드는 연관 (점선, 연하게) ------------------------------------
CROSS = [
    ("arch_cache", "os_page_replace", "같은 교체 정책 문제 — 하드웨어 캐시와 OS 페이지"),
    ("arch_vm", "os_paging", "가상 메모리의 하드웨어 측면과 OS 측면"),
    ("arch_tlb", "os_page_fault", "TLB 미스와 페이지 폴트의 관계"),
    ("arch_locality", "os_thrashing", "지역성이 무너지면 스래싱"),
    ("arch_ooo", "os_sched", "의존성 있는 작업의 동적 스케줄링이라는 공통 구조"),
    ("arch_data_hazard", "algo_topo", "의존성 그래프의 위상 정렬로 해저드를 분석"),
    ("arch_branch_pred", "algo_worst_avg", "예측 정확도에 따른 평균 성능 분석"),
    ("arch_cache_map", "algo_bst", "탐색 구조의 트레이드오프라는 공통점"),
    ("os_page_replace", "algo_amortized", "교체 정책의 상각 비용 분석"),
    ("os_sched", "algo_pq", "우선순위 큐로 구현되는 스케줄러"),
    ("os_deadlock", "algo_graph_def", "자원 할당 그래프의 사이클 탐지"),
    ("my_idea_pipeline_sched", "arch_pipelining", "사용자 발상의 근거 개념"),
    ("my_idea_pipeline_sched", "os_sched", "사용자 발상의 근거 개념"),
]

# --- 대립/충돌 (드물지만 있어야 시각 언어가 완성된다) --------------------------
CONTRADICTS = [
    ("arch_cache_latency", "arch_cache_miss",
     "블로그 실측값이 교재의 미스 페널티 설명과 수치가 어긋남 — 출처 신뢰도 확인 필요"),
]

STATE_FRAGILITY = {"mastered": 0.12, "due": 0.45, "weak": 0.78, "unlearned": None}
STATE_CARDS = {"mastered": 4, "due": 3, "weak": 5, "unlearned": 0}


def build() -> dict:
    nodes = []
    for nid, title, cluster, src, func, state, body in N:
        source = SOURCES[src]
        parts = cluster.split(".")
        domain = CLUSTERS[".".join(parts[:2])]["label"]
        subdomain = CLUSTERS[".".join(parts[:3])]["label"] if len(parts) >= 3 else None
        topic = CLUSTERS[cluster]["label"] if len(parts) >= 4 else subdomain
        nodes.append({
            "id": nid,
            "title": title,
            "body_md": body or f"{title}에 대한 단위 문서입니다.",
            "cluster_path": cluster,
            "tags": {
                "source": {
                    "doc_id": source["doc_id"],
                    "doc_title": source["title"],
                    "type": source["type"],
                    "credibility": source["credibility"],
                    "authors": source["authors"],
                    "year": source["year"],
                },
                "domain": domain,
                "subdomain": subdomain,
                "topic": topic,
                "functional": func,
            },
            "learning": {
                "state": state,
                "fragility": STATE_FRAGILITY[state],
                "card_count": STATE_CARDS[state],
                "next_due": None if state in ("unlearned",) else "2026-09-22T09:00:00Z",
            },
        })

    edges = []
    for a, b in REQUIRES:
        edges.append({"source": a, "target": b, "type": "REQUIRES", "cross_cluster": False})
    for a, b in RELATED:
        edges.append({"source": a, "target": b, "type": "RELATED_TO", "cross_cluster": False})
    for a, b, note in CROSS:
        edges.append({"source": a, "target": b, "type": "RELATED_TO",
                      "cross_cluster": True, "note": note})
    for a, b, note in CONTRADICTS:
        edges.append({"source": a, "target": b, "type": "CONTRADICTS",
                      "cross_cluster": False, "note": note})

    # degree 계산 → 고립 노드 판별
    degree = {n["id"]: 0 for n in nodes}
    for e in edges:
        degree[e["source"]] = degree.get(e["source"], 0) + 1
        degree[e["target"]] = degree.get(e["target"], 0) + 1
    for n in nodes:
        n["graph"] = {"degree": degree[n["id"]], "isolated": degree[n["id"]] == 0}
        if n["graph"]["isolated"]:
            n["learning"]["state"] = "isolated"

    clusters = []
    for path, meta in CLUSTERS.items():
        members = [n["id"] for n in nodes if n["cluster_path"].startswith(path)]
        frag = [n["learning"]["fragility"] for n in nodes
                if n["cluster_path"].startswith(path) and n["learning"]["fragility"] is not None]
        clusters.append({
            "cluster_id": path,
            "label": meta["label"],
            "depth": meta["depth"],
            "parent": meta["parent"],
            "size": len(members),
            "member_ids": members,
            "avg_fragility": round(sum(frag) / len(frag), 3) if frag else 1.0,
            "isolated_count": sum(1 for n in nodes
                                  if n["cluster_path"].startswith(path) and n["graph"]["isolated"]),
            "label_source": "ontology",
        })

    return {
        "generated_for": "frontend fixture — not product data",
        "schema_version": 1,
        "computed_at": "2026-09-21T02:00:00Z",
        "sources": list(SOURCES.values()),
        "clusters": clusters,
        "nodes": nodes,
        "edges": edges,
    }


if __name__ == "__main__":
    data = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"nodes={len(data['nodes'])} edges={len(data['edges'])} clusters={len(data['clusters'])}")
    print(f"isolated={sum(1 for n in data['nodes'] if n['graph']['isolated'])}")
    print(f"cross={sum(1 for e in data['edges'] if e.get('cross_cluster'))}")
    print(f"-> {OUT}")
