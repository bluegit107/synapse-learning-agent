"""노드 품질 신호 — 코드 식별자처럼 생긴 이름(측정값, 판정 아님)."""
import pytest

from app.core.node_quality import code_like


@pytest.mark.parametrize("name", ["open_listenfd", "/bin/kill", "badcnt.c", "%rdx", "sem_wait()", "jmp_buf", "getAddrInfo", "--verbose"])
def test_code_like(name):
    assert code_like(name)


@pytest.mark.parametrize("name", ["I/O", "Unix I/O", "semaphore", "mutual exclusion", "IPv4", "Re-entrant Function"])
def test_not_code_like(name):
    assert not code_like(name)
