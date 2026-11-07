"""언어 감지. 잘못된 분석기를 붙이는 것보다 NULL이 낫다는 것을 회귀 방지한다."""
from app.core.lang import detect_language


def test_korean_detected():
    assert detect_language("안녕하세요 오늘 날씨가 정말 좋네요 산책하러 나가야겠습니다") == "ko"


def test_english_detected():
    assert detect_language("The quick brown fox jumps over the lazy dog near the river") == "en"


def test_japanese_detected():
    assert detect_language("これは日本語のテスト文章です。今日はいい天気ですね。") == "ja"


def test_chinese_detected():
    assert detect_language("这是一个中文测试句子，今天天气非常好。") == "zh"


def test_empty_text_returns_none():
    assert detect_language("") is None
    assert detect_language("   ") is None


def test_iso_code_is_lowercase_two_letter():
    code = detect_language("안녕하세요 오늘 날씨가 정말 좋네요")
    assert code is not None
    assert len(code) == 2 and code == code.lower()
