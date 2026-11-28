"""이용 코드(초대 코드) — 만들기·정규화·해시. 순수 함수(DB 없음).

코드는 `SYN-XXXX-XXXX-XXXX`(헷갈리는 글자 0·O·1·I·L을 뺀 31자 × 12자리 ≈ 59비트). 원문은 발급할 때 한 번만 보여 주고
DB에는 SHA-256 해시만 둔다 — DB가 새어도 쓸 수 있는 코드가 나오지 않는다. 무작위 59비트라 솔트 없이도 되짚을 수 없다.
"""
import hashlib
import secrets

ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
PREFIX = "SYN"
GROUPS, GROUP_LEN = 3, 4
BODY_LEN = GROUPS * GROUP_LEN


def generate() -> str:
    body = "".join(secrets.choice(ALPHABET) for _ in range(BODY_LEN))
    return "-".join([PREFIX, *(body[i:i + GROUP_LEN] for i in range(0, BODY_LEN, GROUP_LEN))])


def normalize(raw: str) -> str | None:
    """입력을 저장 형태(접두어 없는 12자리 대문자)로. 형식이 아니면 None — 틀린 코드와 같은 취급을 한다.
    소문자·공백·줄표 유무는 가리지 않는다. 접두어는 붙여도 빼도 된다."""
    s = "".join(ch for ch in raw.upper() if ch.isalnum())
    if len(s) == len(PREFIX) + BODY_LEN and s.startswith(PREFIX):
        s = s[len(PREFIX):]
    if len(s) != BODY_LEN or any(ch not in ALPHABET for ch in s):
        return None
    return s


def digest(normalized: str) -> str:
    return hashlib.sha256(normalized.encode()).hexdigest()


def hint(normalized: str) -> str:
    """목록에서 코드를 알아볼 끝 4자리 — 원문 전체는 다시 보여 줄 수 없다."""
    return normalized[-GROUP_LEN:]
