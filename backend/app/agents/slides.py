"""슬라이드 덱·영상 개요(11-30, 스튜디오 비교 품질 — docs/plans/studio-parity.md). 규칙·SVG 템플릿은 core/slides.

슬라이드: 노트북 원자문서를 DECK_PARTS 묶음으로 나눠 묶음마다 2~3장(병렬) → 글머리·내레이션 문장마다 인용 검증 → 표지·목차·정리를 붙여
SVG(화면) · PDF(rsvg-convert) · PPTX(python-pptx, 글자 편집 가능 + 발표자 노트에 내레이션)로 저장.
영상: 같은 덱 + 장마다 내레이션을 음성 합성(core/tts, 한 목소리) → 장 PNG를 소리 길이만큼 보여 주는 mp4(ffmpeg).
도구(rsvg-convert·ffmpeg)가 없으면 그 파일만 빠지고 덱(화면 SVG)은 남는다. 파일은 storage/studio/{문서 id}/.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import tempfile
import time
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import UUID

from sqlalchemy.orm import Session

from app.agents._shared import default_embedding_provider, default_tts_provider, llm_call_row
from app.agents.cards import make_similarity_fn
from app.config import get_settings
from app.core import citation
from app.core import quiz as quiz_rules
from app.core import slides as rules
from app.core import studio as studio_rules
from app.core.lang import detect_language
from app.core.llm import LLMProvider, StructuredOutputError
from app.core.providers import EmbeddingProvider
from app.core.tts import TTSProvider, assemble, has_ffmpeg
from app.models import StudioDoc
from app.schemas import DeckGen

log = logging.getLogger(__name__)
AGENT = "studio"
WORKERS = 6
ASSETS = {"poster.png": "image/png", "poster.svg": "image/svg+xml", "deck.pdf": "application/pdf", "deck.pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
          "video.mp4": "video/mp4"}


def asset_dir(doc_id: UUID) -> Path:
    return Path(get_settings().storage_dir) / "studio" / str(doc_id)


def _verify(gen: DeckGen, picked: Sequence[quiz_rules.Atom], embedder: EmbeddingProvider | None) -> tuple[list[dict], int]:
    """글머리마다·내레이션 문장마다 근거 대조. 통과한 것만 — 내레이션이 다 빠지면 통과한 글머리를 읽는다(작업 스레드에서도 부른다 — DB 없음)."""
    ids = lambda refs: tuple(picked[rules.ref_index(r)].id for r in refs)
    point_text = lambda p: f"{p.label}: {p.text.strip()}" if p.label and p.label.strip() else p.text.strip()
    claims = []
    for s in gen.slides:
        claims += [citation.Claim(point_text(p), ids(p.refs)) for p in s.points if p.refs]
        if s.narration_refs:
            claims += [citation.Claim(x, ids(s.narration_refs)) for x in rules.sentences(s.narration)]
    verified = citation.verify(claims, {a.id: a.body for a in picked},
                               similarity_fn=make_similarity_fn(embedder or default_embedding_provider()), lang_fn=detect_language)
    ok = {(c.claim.text, c.claim.source_ids) for c in verified.claims if c.is_publishable}
    out, dropped = [], 0
    for s in gen.slides:
        pts = []
        for p in s.points:
            if p.refs and (point_text(p), ids(p.refs)) in ok:
                pts.append({"text": p.text.strip(), "label": (p.label or "").strip() or None, "atomic_id": str(ids(p.refs)[0])})
            else:
                dropped += 1
        said = [x for x in rules.sentences(s.narration) if s.narration_refs and (x, ids(s.narration_refs)) in ok]
        dropped += len(rules.sentences(s.narration)) - len(said)
        narration = " ".join(said) or " ".join(p["text"] for p in pts)
        slide = rules.settle({"layout": s.layout, "heading": s.heading.strip(), "icon": s.icon if s.icon in rules.ICONS else "sparkle",
                              "points": pts, "narration": narration})
        if slide:
            out.append(slide)
    return out, dropped


def build_deck(db: Session, user_id: UUID, notebook: str, atoms: Sequence[quiz_rules.Atom], llm: LLMProvider,
               embedder: EmbeddingProvider | None, purpose: str) -> tuple[list[dict], int, int]:
    """(덱, 빠진 문장 수, 묶음 수) — 표지·목차·정리를 붙인 슬라이드 덱."""
    parts, dropped, n = generate_parts(db, user_id, notebook, atoms, llm, embedder, purpose, rules.DECK_PARTS, rules.build_prompt)
    if not any(slides for _t, slides in parts):
        return [], dropped, n
    return rules.assemble_deck(notebook, parts), dropped, n


def build_infographic(db: Session, user_id: UUID, notebook: str, atoms: Sequence[quiz_rules.Atom], llm: LLMProvider,
                      embedder: EmbeddingProvider | None, purpose: str) -> tuple[list[dict], int, int]:
    """(포스터 칸들, 빠진 문장 수, 묶음 수) — 묶음마다 칸 하나(배치가 겹치지 않게 고른 첫 장)."""
    parts, dropped, n = generate_parts(db, user_id, notebook, atoms, llm, embedder, purpose, rules.INFO_PARTS, rules.build_info_prompt)
    return [slides[0] for _t, slides in parts if slides], dropped, n


def generate_parts(db: Session, user_id: UUID, notebook: str, atoms: Sequence[quiz_rules.Atom], llm: LLMProvider,
                   embedder: EmbeddingProvider | None, purpose: str, max_parts: int, prompt) -> tuple[list[tuple[str, list[dict]]], int, int]:
    """묶음마다 병렬로 장(칸)을 쓰고 검증 → [(묶음 주제, 장들)], 빠진 문장 수, 묶음 수. DB 기록은 이 스레드에서만."""
    chunks = studio_rules.chunk_atoms(atoms, max_parts)
    model = getattr(llm, "model", "?")

    def work(i: int, part: list[quiz_rules.Atom]):
        t0 = time.monotonic()
        try:
            res = llm.structured(DeckGen, system=rules.SYSTEM_PROMPT, user=prompt(notebook, i + 1, len(chunks), part),
                                 check=lambda o: rules.problem(o, len(part)), max_tokens=rules.DECK_MAX_TOKENS)
        except StructuredOutputError as exc:
            return i, "", [], 0, None, int((time.monotonic() - t0) * 1000), 0, str(exc)[:500]
        slides, dropped = _verify(res.parsed, part, embedder)
        return i, res.parsed.title.strip(), slides, dropped, res.usage, int((time.monotonic() - t0) * 1000), res.attempts, None

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        results = sorted(pool.map(lambda a: work(*a), enumerate(chunks)), key=lambda r: r[0])
    parts, dropped = [], 0
    for _i, title, slides, dr, usage, ms, attempts, err in results:
        db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose=purpose, model=model, usage=usage,
                            latency_ms=ms, attempts=attempts or 1, ok=err is None, error=err))
        parts.append((title, slides))
        dropped += dr
    return parts, dropped, len(chunks)


def deck_sections(deck: list[dict]) -> list[dict]:
    """화면·Word·목록이 쓰는 칸 모양 — 장 = 칸, 글머리 = 줄(근거 쪽 링크 그대로)."""
    return [{"heading": s["heading"], "lines": [{"text": p["text"], "label": p.get("label"), "atomic_id": p.get("atomic_id")}
                                                 for p in s["points"]]}
            for s in deck if s["layout"] not in ("title", "agenda")]   # 표지·목차는 구성이지 내용이 아니다


def _run(*args: str) -> None:
    subprocess.run(list(args), check=True, timeout=300, capture_output=True)


def render(doc_id: UUID, deck: list[dict], notebook: str) -> list[str]:
    """SVG(장마다) + PDF + PPTX. 돌려주는 값 = 만든 내려받기 파일 이름."""
    d = asset_dir(doc_id)
    d.mkdir(parents=True, exist_ok=True)
    svgs = []
    for i, s in enumerate(deck, 1):
        p = d / f"slide-{i:02d}.svg"
        p.write_text(rules.render_svg(s, i, len(deck), notebook), encoding="utf-8")
        svgs.append(p)
    made = []
    if shutil.which("rsvg-convert"):
        try:
            _run("rsvg-convert", "-f", "pdf", "-o", str(d / "deck.pdf"), *map(str, svgs))
            made.append("deck.pdf")
        except (subprocess.SubprocessError, OSError) as exc:
            log.warning("pdf render failed: %s", exc)
    try:
        (d / "deck.pptx").write_bytes(to_pptx(deck, notebook))
        made.append("deck.pptx")
    except Exception as exc:  # noqa: BLE001 — PPTX가 없어도 덱은 남긴다
        log.warning("pptx failed: %s", exc)
    return made


def render_poster(doc_id: UUID, blocks: list[dict], notebook: str, sources: int) -> list[str]:
    """인포그래픽 포스터 — SVG(화면) + PNG(내려받기, rsvg-convert가 있으면)."""
    d = asset_dir(doc_id)
    d.mkdir(parents=True, exist_ok=True)
    svg = d / "poster.svg"
    svg.write_text(rules.render_poster(notebook, blocks, sources), encoding="utf-8")
    made = ["poster.svg"]
    if shutil.which("rsvg-convert"):
        try:
            _run("rsvg-convert", "-o", str(d / "poster.png"), str(svg))
            made.append("poster.png")
        except (subprocess.SubprocessError, OSError) as exc:
            log.warning("poster png failed: %s", exc)
    return made


def _icon_png(name: str, px: int = 96) -> bytes | None:
    if not shutil.which("rsvg-convert"):
        return None
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{px}" height="{px}" viewBox="0 0 24 24">'
           + rules._icon(name, 0, 0, 24) + "</svg>")
    try:
        return subprocess.run(["rsvg-convert", "-f", "png"], input=svg.encode(), capture_output=True, check=True, timeout=30).stdout
    except (subprocess.SubprocessError, OSError):
        return None


def to_pptx(deck: list[dict], notebook: str) -> bytes:
    """글자를 고칠 수 있는 PPTX — SVG와 같은 배치를 도형·글상자로. 내레이션은 발표자 노트에."""
    from io import BytesIO

    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Emu, Pt

    px = lambda v: Emu(int(v * 6350))
    rgb = lambda h: RGBColor.from_string(h.lstrip("#"))
    prs = Presentation()
    prs.slide_width, prs.slide_height = px(rules.W), px(rules.H)
    blank = prs.slide_layouts[6]

    def box(sl, x, y, w, h, fill, radius=True):
        shp = sl.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE if radius else MSO_SHAPE.RECTANGLE, px(x), px(y), px(w), px(h))
        shp.fill.solid()
        shp.fill.fore_color.rgb = rgb(fill)
        shp.line.fill.background()
        shp.shadow.inherit = False
        if radius:
            shp.adjustments[0] = 0.08
        return shp

    def text(sl, x, y, w, h, s, size, color=rules.INK, bold=False, align=None):
        tb = sl.shapes.add_textbox(px(x), px(y), px(w), px(h))
        tf = tb.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        if align:
            p.alignment = align
        r = p.add_run()
        r.text = s
        r.font.size = Pt(size / 2)
        r.font.bold = bold
        r.font.name = "Malgun Gothic"
        r.font.color.rgb = rgb(color)
        return tb

    from pptx.enum.text import PP_ALIGN
    for i, s in enumerate(deck, 1):
        sl = prs.slides.add_slide(blank)
        if s.get("narration"):
            sl.notes_slide.notes_text_frame.text = s["narration"]
        pts, lay = s.get("points", []), s["layout"]
        if lay == "title":
            box(sl, 0, 0, rules.W, rules.H, rules.CARD, radius=False)
            text(sl, 120, 520, 1680, 260, s["heading"], 96, bold=True)
            text(sl, 120, 800, 1680, 80, "Synapse 학습 슬라이드 · 모든 문장은 강의 자료로 검증", 34, rules.MUTED)
            continue
        box(sl, 120, 120, 88, 88, rules.ACCENT_SOFT)
        if png := _icon_png(s.get("icon", "sparkle")):
            sl.shapes.add_picture(BytesIO(png), px(140), px(140), px(48), px(48))
        text(sl, 240, 120, 1560, 100, s["heading"], 60, bold=True)
        text(sl, 1500, rules.H - 100, 300, 50, f"{i} / {len(deck)}", 24, rules.FAINT, align=PP_ALIGN.RIGHT)
        top, left, right = 290, 120, rules.W - 120
        if lay in ("bullets", "agenda", "summary"):
            gap = min(150, (rules.H - 200 - top) / max(len(pts), 1))
            for k, p in enumerate(pts):
                y = top + k * gap
                mark = box(sl, left + 6, y + 10, 36, 36, rules.ACCENT if lay == "bullets" else rules.ACCENT_SOFT)
                if lay != "bullets":
                    mark.text_frame.text = str(k + 1)
                text(sl, left + 84, y, 1600, gap, (f"{p['label']} — " if p.get("label") else "") + p["text"], 44)
        elif lay == "flow":
            n = len(pts)
            bw = (right - left - (n - 1) * 60) / n
            for k, p in enumerate(pts):
                x = left + k * (bw + 60)
                box(sl, x, top + 60, bw, 420, rules.CARD)
                text(sl, x + 30, top + 90, 100, 80, str(k + 1), 56, rules.ACCENT, bold=True)
                text(sl, x + 30, top + 190, bw - 60, 280, p["text"], 38)
                if k < n - 1:
                    arrow = sl.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW, px(x + bw + 10), px(top + 250), px(40), px(40))
                    arrow.fill.solid()
                    arrow.fill.fore_color.rgb = rgb(rules.FAINT)
                    arrow.line.fill.background()
        elif lay == "compare":
            labels = list(dict.fromkeys((p.get("label") or "") for p in pts))[:2]
            cw = (right - left - 60) / 2
            for k, lab in enumerate(labels):
                x = left + k * (cw + 60)
                box(sl, x, top, cw, 600, rules.CARD)
                text(sl, x + 48, top + 40, cw - 96, 80, lab, 48, rules.ACCENT if k == 0 else rules.BLUE, bold=True)
                body = "\n".join(f"• {p['text']}" for p in pts if (p.get("label") or "") == lab)
                text(sl, x + 48, top + 150, cw - 96, 420, body, 38)
        elif lay == "stat":
            n = len(pts)
            bw = (right - left - (n - 1) * 48) / n
            for k, p in enumerate(pts):
                x = left + k * (bw + 48)
                box(sl, x, top + 40, bw, 480, rules.CARD)
                text(sl, x + 30, top + 120, bw - 60, 160, p.get("label") or "", 100, rules.ACCENT, bold=True, align=PP_ALIGN.CENTER)
                text(sl, x + 40, top + 300, bw - 80, 200, p["text"], 36, rules.MUTED, align=PP_ALIGN.CENTER)
    buf = BytesIO()
    prs.save(buf)
    return buf.getvalue()


VIDEO_W, VIDEO_H, VIDEO_GAP = 1280, 720, 0.8


def make_video(db: Session, user_id: UUID, doc: StudioDoc, deck: list[dict], tts: TTSProvider | None) -> dict | None:
    """장마다 내레이션 합성(병렬, 한 목소리) → 장 PNG를 그 소리 길이만큼 → mp4. 실패하면 None(덱은 남는다)."""
    s = get_settings()
    tts = tts or default_tts_provider()
    if tts.name == "none" or not has_ffmpeg() or not shutil.which("rsvg-convert"):
        return None
    voice = s.tts_voices.split(",")[0].strip()
    d = asset_dir(doc.id)

    def say(text: str) -> bytes | None:
        for _ in range(2):
            try:
                return tts.synth(text, voice)
            except Exception as exc:  # noqa: BLE001
                log.warning("tts slide failed: %s", str(exc)[:200])
        return None

    t0 = time.monotonic()
    texts = [x.get("narration") or x["heading"] for x in deck]
    with ThreadPoolExecutor(max_workers=8) as pool:
        parts = list(pool.map(say, texts))
    chars = sum(len(t) for t, p in zip(texts, parts, strict=True) if p)
    failed = sum(p is None for p in parts)
    db.add(llm_call_row(user_id=user_id, agent=AGENT, purpose="studio_video_tts", model=getattr(tts, "model", tts.name),
                        latency_ms=int((time.monotonic() - t0) * 1000), ok=failed < len(parts),
                        error=f"{failed} slides failed" if failed else None,
                        cost_usd=round(chars * s.tts_usd_per_char, 6) if tts.name == "openrouter" else 0.0))
    try:
        mp3, starts, seconds = assemble([p or b"" for p in parts], gap=VIDEO_GAP)
        if not mp3:
            return None
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "voice.mp3").write_bytes(mp3)
            listing = []
            for i in range(len(deck)):
                png = root / f"{i:02d}.png"
                _run("rsvg-convert", "-w", str(VIDEO_W), "-h", str(VIDEO_H), "-o", str(png), str(d / f"slide-{i + 1:02d}.svg"))
                end = starts[i + 1] if i + 1 < len(starts) else seconds
                listing += [f"file '{png}'", f"duration {max(0.5, end - starts[i]):.2f}"]
            listing.append(listing[-2])   # concat 이미지 목록은 마지막 장을 한 번 더 적어야 그 길이가 지켜진다
            (root / "imgs.txt").write_text("\n".join(listing))
            _run("ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(root / "imgs.txt"),
                 "-i", str(root / "voice.mp3"), "-vf", "fps=10,format=yuv420p", "-c:v", "libx264", "-tune", "stillimage",
                 "-c:a", "aac", "-b:a", "96k", "-shortest", "-movflags", "+faststart", str(d / "video.mp4"))
    except (subprocess.SubprocessError, OSError) as exc:
        log.warning("video failed: %s", exc)
        return None
    return {"starts": starts, "seconds": seconds, "failed": failed, "chars": chars, "voice": voice}
