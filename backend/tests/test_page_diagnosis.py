"""쪽 진단: 수식·그림·깨짐·스캔 쪽만 비전 대상으로 고른다."""
import io

from pypdf import PdfWriter

from app.core.page_diagnosis import diagnose, summarize
from app.core.parsing import parse_source_detailed

PROSE = "운영체제는 하드웨어 자원을 관리하고 응용 프로그램에 서비스를 제공한다. " * 12


def test_plain_prose_page_stays_text():
    d = diagnose(0, PROSE, images=1)
    assert d.reason is None and not d.needs_vision


def test_math_heavy_page_goes_to_vision():
    text = "에너지 고윳값은 다음과 같다. 𝐸 = ∑ ψ∗ Ĥ ψ ∂x ∫ α β ≤ ∞ " * 3
    assert diagnose(3, text).reason == "math"


def test_garbled_font_mapping_goes_to_vision():
    text = "정상 글자 조금 " + "(cid:12)(cid:40)" * 20 + " ���"
    assert diagnose(0, text).reason == "garbled"


def test_slide_bullets_are_not_counted_as_garbled():
    text = "\n".join(f" 항목 {i}은 프로세스 상태 전이를 설명하는 문장이다" for i in range(8))
    assert diagnose(0, text).reason is None


def test_scanned_and_figure_pages():
    assert diagnose(0, "", images=1).reason == "scanned"
    assert diagnose(0, "", images=0).reason is None              # 빈 쪽은 읽을 것이 없다
    assert diagnose(0, "그림 3.1 페이지 테이블 구조와 주소 변환 과정", images=2).reason == "figure"


def test_summarize_lists_only_vision_pages():
    pages = [diagnose(0, PROSE), diagnose(1, "", images=1), diagnose(2, "고윳값 𝐸 = ∑ ψ∗ Ĥ ψ ∂x ∫ α β ≤ ∞ 이다 " * 6)]
    assert summarize(pages) == {"total": 3, "vision": [1, 2], "reasons": {"scanned": 1, "math": 1}}


def test_pdf_parse_carries_one_diagnosis_per_page():
    w = PdfWriter()
    for _ in range(3):
        w.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    w.write(buf)
    parsed = parse_source_detailed(buf.getvalue(), "pdf")
    assert [d.page for d in parsed.page_diagnoses] == [0, 1, 2]
    assert summarize(list(parsed.page_diagnoses))["vision"] == []   # 빈 쪽은 비전으로 보내지 않는다
