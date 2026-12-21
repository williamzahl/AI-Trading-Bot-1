"""Lager en PDF i samme stil som «WZ Trade Case»: mørk forside, oversikt, ett steg per side,
tabell «What I saw / What it means», og en side for hva som gikk galt på tapere."""
import io
import os
from xml.sax.saxutils import escape

import reportlab
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, Flowable, Frame, Image, NextPageTemplate,
                                PageBreak, PageTemplate, Paragraph, Spacer, Table, TableStyle)

from jbot import texts as T
from jbot.store import oslo

W, H = A4
BG = colors.HexColor("#111418")
PANEL = colors.HexColor("#1b2027")
ORANGE = colors.HexColor("#F5A623")
MUTED = colors.HexColor("#8a919b")
INK = colors.HexColor("#1d232b")
GRID = colors.HexColor("#d9dde2")
HEAD = colors.HexColor("#eef0f3")
GREEN = colors.HexColor("#1f9d55")
RED = colors.HexColor("#d64545")

_fonts = False


def _register_fonts() -> tuple[str, str]:
    """Bitstream Vera følger med reportlab (DejaVu bygger på den), så vi trenger ingen fontfiler i repoet."""
    global _fonts
    if not _fonts:
        d = os.path.join(os.path.dirname(reportlab.__file__), "fonts")
        try:
            pdfmetrics.registerFont(TTFont("JR", os.path.join(d, "Vera.ttf")))
            pdfmetrics.registerFont(TTFont("JR-B", os.path.join(d, "VeraBd.ttf")))
            _fonts = True
        except Exception:
            return "Helvetica", "Helvetica-Bold"
    return "JR", "JR-B"


def _styles():
    f, fb = _register_fonts()
    return {
        "label": ParagraphStyle("label", fontName=fb, fontSize=8, textColor=ORANGE, leading=10),
        "h1": ParagraphStyle("h1", fontName=fb, fontSize=20, textColor=INK, leading=24, spaceBefore=2),
        "sub": ParagraphStyle("sub", fontName=f, fontSize=9.5, textColor=MUTED, leading=13, spaceAfter=8),
        "body": ParagraphStyle("body", fontName=f, fontSize=9, textColor=INK, leading=12.5),
        "bodyb": ParagraphStyle("bodyb", fontName=fb, fontSize=9, textColor=INK, leading=12.5),
        "th": ParagraphStyle("th", fontName=fb, fontSize=8, textColor=INK, leading=10),
        "cap": ParagraphStyle("cap", fontName=f, fontSize=8, textColor=MUTED, leading=10, spaceBefore=3),
        "box": ParagraphStyle("box", fontName=f, fontSize=9, textColor=INK, leading=12.5),
        "fonts": (f, fb),
    }


def _p(text, style) -> Paragraph:
    return Paragraph(escape(str(text or "")).replace("\n", "<br/>"), style)


def _num(x, nd=2) -> str:
    if x is None:
        return "-"
    s = f"{x:,.{nd}f}".replace(",", " ")
    return s.rstrip("0").rstrip(".") if "." in s else s


def _pnl(t) -> str:
    if t.pnl is None:
        return "-"
    cur = f" {t.currency}" if t.currency else ""
    return f"{'+' if t.pnl >= 0 else ''}{t.pnl:,.2f}{cur}".replace(",", " ")


def _date_en(dt) -> str:
    return dt.strftime("%d %b %Y").lstrip("0") if dt else ""


def title_for(t) -> str:
    if t.title:
        return t.title
    setup = T.label(T.SETUPS, t.setup) if t.setup else t.symbol
    side = (t.side or "").lower()
    return f"{setup} {side}".strip()


def _table(rows, widths, st, header=True, zebra=False):
    tbl = Table(rows, colWidths=widths, hAlign="LEFT")
    cmds = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.4, GRID),
            ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (0, 0), (-1, -1), 6)]
    if header:
        cmds += [("BACKGROUND", (0, 0), (-1, 0), HEAD)]
    tbl.setStyle(TableStyle(cmds))
    return tbl


def _img(data: bytes, max_w: float, max_h: float):
    try:
        r = ImageReader(io.BytesIO(data))
        iw, ih = r.getSize()
    except Exception:
        return None
    k = min(max_w / iw, max_h / ih)
    return Image(io.BytesIO(data), width=iw * k, height=ih * k)


class _Title(Flowable):
    """Usynlig: setter teksten øverst til høyre på siden den havner på."""
    def __init__(self, holder: dict, text: str):
        super().__init__()
        self.holder, self.text = holder, text

    def wrap(self, aw, ah):
        return 0, 0

    def draw(self):
        self.holder["title"] = self.text


def _bar(st):
    """Kort oransje strek over seksjonsnavnet, som i malen."""
    t = Table([[""]], colWidths=[14 * mm], rowHeights=[1.6 * mm], hAlign="LEFT")
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), ORANGE)]))
    return t


def _section(no: int, label: str, title: str, sub: str, st) -> list:
    return [_bar(st), Spacer(1, 3), _p(f"{no:02d} · {label}", st["label"]), _p(title, st["h1"]), _p(sub, st["sub"])]


def build_pdf(t, photos: dict[str, list[bytes]] | None = None, author: str = "") -> bytes:
    """t = JournalTrade (kan være frakoblet databasen). photos: steg ("1".."5") -> bildebytes."""
    photos = photos or {}
    st = _styles()
    f, fb = st["fonts"]
    closed = oslo(t.closed_at)
    opened = oslo(t.opened_at)
    dstr = _date_en(closed)
    title = title_for(t)
    market = t.symbol or "-"
    author = author or os.getenv("JOURNAL_AUTHOR", "").strip() or "WZ"
    footer = f"WZ Trade Case · {market} · {dstr} · Created by {author}"
    steps = t.steps or {}
    hero = next((photos[k][0] for k in ("5", "1", "2", "3", "4") if photos.get(k)), None)
    cur = {"title": ""}

    def cover(c, doc):
        c.saveState()
        c.setFillColor(BG)
        c.rect(0, 0, W, H, stroke=0, fill=1)
        x = 22 * mm
        c.setFillColor(ORANGE)
        c.rect(x, H - 40 * mm, 18 * mm, 1.8 * mm, stroke=0, fill=1)
        c.setFont(fb, 8.5)
        c.drawString(x, H - 48 * mm, f"TRADE CASE  ·  {market.upper()}  ·  {(closed.strftime('%d %B %Y') if closed else '').upper()}")
        c.setFillColor(colors.white)
        c.setFont(fb, 26)
        c.drawString(x, H - 60 * mm, title[:40])
        c.setFillColor(MUTED)
        c.setFont(f, 10.5)
        res = "" if t.pnl is None else "Winner" if t.pnl > 0 else "Loser" if t.pnl < 0 else "Break-even"
        plan = {True: "followed the plan", False: "did NOT follow the plan", None: ""}[t.followed_plan]
        c.drawString(x, H - 68 * mm, " · ".join(v for v in (f"{res} {_pnl(t)}".strip() if res else "", f"{t.side.title() if t.side else ''} {plan}".strip()) if v))
        box_top, box_h = H - 76 * mm, 92 * mm
        if hero:
            try:
                r = ImageReader(io.BytesIO(hero))
                iw, ih = r.getSize()
                k = min((W - 2 * x) / iw, box_h / ih)
                c.drawImage(r, x, box_top - ih * k, iw * k, ih * k)
            except Exception:
                pass
        else:
            c.setFillColor(PANEL)
            c.rect(x, box_top - box_h, W - 2 * x, box_h, stroke=0, fill=1)
        # fem steg-bokser
        bw = (W - 2 * x - 4 * 3 * mm) / 5
        by = box_top - box_h - 22 * mm
        for i in range(1, 6):
            bx = x + (i - 1) * (bw + 3 * mm)
            c.setFillColor(PANEL)
            c.rect(bx, by, bw, 14 * mm, stroke=0, fill=1)
            c.setFillColor(ORANGE if str(i) in steps else MUTED)
            c.rect(bx, by + 14 * mm - 0.8 * mm, bw, 0.8 * mm, stroke=0, fill=1)
            c.setFillColor(colors.white)
            c.setFont(fb, 8.5)
            c.drawString(bx + 3 * mm, by + 8 * mm, f"{i}. {T.STEPS[i][0]}")
            c.setFillColor(MUTED)
            c.setFont(f, 7.5)
            c.drawString(bx + 3 * mm, by + 3.5 * mm, T.STEP_SUB[i] if i < 5 else (t.side or "Entry").title())
        c.setFillColor(colors.white)
        c.setFont(fb, 10)
        c.drawString(x, 40 * mm, f"Created by {author}")
        c.setFillColor(MUTED)
        c.setFont(f, 8.5)
        c.drawString(x, 34 * mm, closed.strftime("%B %Y") if closed else "")
        c.setFont(f, 7)
        c.drawString(x, 24 * mm, "Personal trading notes. Not financial advice.")
        c.restoreState()

    def page(c, doc):
        c.saveState()
        c.setFillColor(BG)
        c.rect(0, H - 11 * mm, W, 11 * mm, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont(fb, 7.5)
        c.drawString(15 * mm, H - 7 * mm, "WZ TRADE CASE")
        c.setFont(f, 7.5)
        c.drawRightString(W - 15 * mm, H - 7 * mm, cur["title"])
        c.setStrokeColor(GRID)
        c.line(15 * mm, 14 * mm, W - 15 * mm, 14 * mm)
        c.setFillColor(MUTED)
        c.setFont(f, 7)
        c.drawString(15 * mm, 9 * mm, footer)
        c.drawRightString(W - 15 * mm, 9 * mm, str(doc.page))
        c.restoreState()

    buf = io.BytesIO()
    doc = BaseDocTemplate(buf, pagesize=A4, title=f"WZ Trade Case: {title} ({dstr})", author=author,
                          leftMargin=18 * mm, rightMargin=18 * mm, topMargin=20 * mm, bottomMargin=20 * mm)
    cw = W - 36 * mm
    doc.addPageTemplates([
        PageTemplate(id="cover", frames=[Frame(0, 0, W, H, id="c")], onPage=cover),
        PageTemplate(id="page", frames=[Frame(18 * mm, 18 * mm, cw, H - 38 * mm, id="p")], onPageEnd=page),
    ])
    story: list = [NextPageTemplate("page"), PageBreak()]
    sec = 1

    # ---- 01 oversikt
    story.append(_Title(cur, "The trade in one page"))
    story += _section(sec, "OVERVIEW", "The trade in one page",
                      t.notes.split("\n")[0][:200] if t.notes else f"{title} on {market}.", st)
    src = ("EA (magic %s%s)" % (t.magic, f", {t.comment}" if t.comment else "")) if t.is_ea else \
        ("Manual in MT5" if t.source == "mt5" else "Manual (/trade)")
    dur = ""
    if opened and closed:
        m = int((closed - opened).total_seconds() // 60)
        dur = f"{m // 60} h {m % 60} min" if m >= 60 else f"{m} min"
    data = [("Account", t.account if t.source == "mt5" else "Manual"), ("Source", src),
            ("Market", market), ("Direction", (t.side or "-").title()), ("Size", _num(t.lot)),
            ("Entry", _num(t.entry, 5)), ("Exit", _num(t.exit, 5)), ("Stop", _num(t.sl, 5)),
            ("Target", _num(t.tp, 5)), ("Result", _pnl(t)),
            ("Opened", opened.strftime("%d.%m.%Y %H:%M") if opened else "-"),
            ("Closed", closed.strftime("%d.%m.%Y %H:%M") + " (Oslo)" if closed else "-"), ("Duration", dur or "-")]
    half = (len(data) + 1) // 2
    rows = []
    for i in range(half):
        a = data[i]
        b = data[i + half] if i + half < len(data) else ("", "")
        rows.append([_p(a[0], st["th"]), _p(a[1], st["body"]), _p(b[0], st["th"]), _p(b[1], st["body"])])
    story += [_table(rows, [cw * .17, cw * .33, cw * .17, cw * .33], st, header=False), Spacer(1, 10)]

    jr = [[_p("Followed plan", st["th"]), _p({True: "Yes", False: "No", None: "-"}[t.followed_plan], st["body"]),
           _p("Setup", st["th"]), _p(T.label(T.SETUPS, t.setup) or "-", st["body"])],
          [_p("Emotion", st["th"]), _p(T.EMOTION_EN.get(t.emotion, t.emotion or "-"), st["body"]),
           _p("Execution", st["th"]), _p(f"{t.grade} / 5" if t.grade else "-", st["body"])]]
    story += [_table(jr, [cw * .17, cw * .33, cw * .17, cw * .33], st, header=False), Spacer(1, 12)]

    if steps:
        rows = [[_p("#", st["th"]), _p("Timeframe", st["th"]), _p("What I check", st["th"]), _p("What I saw", st["th"])]]
        for i in range(1, 6):
            s = steps.get(str(i)) or {}
            first = next((T.split_point(ln)[0] for tx in s.get("texts", []) for ln in tx.split("\n") if ln.strip()), "")
            rows.append([_p(i, st["body"]), _p(T.STEPS[i][0], st["body"]), _p(T.STEPS[i][6], st["body"]),
                         _p(first or ("(voice note)" if s.get("voices") else "-"), st["body"])])
        story += [_table(rows, [cw * .06, cw * .14, cw * .38, cw * .42], st), Spacer(1, 12)]

    story.append(_p("Checklist", st["bodyb"]))
    story.append(Spacer(1, 4))
    rows = []
    for k, _, en in T.CHECKLIST:
        v = (t.checklist or {}).get(k)
        mark = "YES" if v else "NO"
        rows.append([_p(mark, ParagraphStyle("m", parent=st["th"], textColor=GREEN if v else RED)),
                     _p(en, st["body"])])
    story.append(_table(rows, [cw * .1, cw * .9], st, header=False))

    # ---- steg-sider
    for i in range(1, 6):
        s = steps.get(str(i))
        if not s:
            continue
        sec += 1
        story.append(PageBreak())
        story.append(_Title(cur, T.STEPS[i][4]))
        story += _section(sec, T.STEPS[i][3], T.STEPS[i][4], T.STEPS[i][5], st)
        pics = photos.get(str(i), [])[:3]
        max_h = {1: 130 * mm, 2: 78 * mm}.get(len(pics), 50 * mm)
        imgs = [im for im in (_img(b, cw, max_h) for b in pics) if im]
        for n, im in enumerate(imgs):
            story.append(im)
            caps = s.get("captions") or []
            if n < len(caps) and caps[n]:
                story.append(_p(caps[n], st["cap"]))
            story.append(Spacer(1, 6))
        lines = [ln for x in s.get("texts", []) for ln in x.split("\n") if ln.strip()]
        if lines:
            rows = [[_p("Step", st["th"]), _p("What I saw", st["th"]), _p("What it means", st["th"])]]
            for n, ln in enumerate(lines, 1):
                a, b = T.split_point(ln)
                rows.append([_p(n, st["bodyb"]), _p(a, st["body"]), _p(b, st["body"])])
            story.append(_table(rows, [cw * .1, cw * .45, cw * .45], st))
        if s.get("voices"):
            story.append(_p(f"Voice notes: {s['voices']} (saved in Telegram).", st["cap"]))

    # ---- taper / review
    if t.loser or t.wrong or t.differently:
        sec += 1
        story.append(PageBreak())
        story.append(_Title(cur, "What went wrong"))
        story += _section(sec, "REVIEW", "What went wrong", "A losing trade is data. What do I take with me?", st)
        rows = [[_p("What went wrong", st["th"]), _p(t.wrong or "-", st["body"])],
                [_p("Checklist point I broke", st["th"]),
                 _p(T.check_en(t.broke) if t.broke and t.broke != "none" else "None (the setup was valid)", st["body"])],
                [_p("What I do differently", st["th"]), _p(t.differently or "-", st["body"])]]
        story.append(_table(rows, [cw * .28, cw * .72], st, header=False))

    if t.thoughts:
        sec += 1
        story.append(PageBreak())
        story.append(_Title(cur, "My thoughts"))
        story += _section(sec, "THOUGHTS", "My thoughts", "What I wrote while journaling the trade.", st)
        rows = [[_p(T.THOUGHT_ABOUT_EN.get(x.get("about", ""), x.get("about", "")), st["th"]), _p(x.get("text", ""), st["body"])]
                for x in t.thoughts]
        story.append(_table(rows, [cw * .22, cw * .78], st, header=False))

    if t.notes:
        sec += 1
        story.append(PageBreak())
        story.append(_Title(cur, "Notes"))
        story += _section(sec, "NOTES", "Notes", "Anything else about this trade.", st)
        story.append(_p(t.notes, st["body"]))
        if t.voices:
            story.append(_p(f"Voice notes: {t.voices} (saved in Telegram).", st["cap"]))

    # ---- AI-vurdering
    d = getattr(t, "ai_review", None)
    if d:
        sec += 1
        story.append(PageBreak())
        story.append(_Title(cur, "AI review"))
        who = "Claude Fable" if "fable" in (t.ai_model or "") else "Claude Opus"
        story += _section(sec, "AI REVIEW", "AI review", f"{who}. Judges the decision, not the result.", st)
        story.append(_p(d.get("oppsummering", ""), st["bodyb"]))
        story.append(Spacer(1, 6))
        plan = {"ja": "Yes", "delvis": "Partly", "nei": "No", "uklart": "Unclear"}.get(d.get("fulgte_plan"), "-")

        def bullets(items):
            return "\n".join("• " + str(x) for x in items) if items else "-"

        rows = [[_p("Discipline", st["th"]), _p(f"{d.get('disiplin', '-')} / 10 (independent of P/L)", st["body"])],
                [_p("Followed plan", st["th"]), _p(plan, st["body"])],
                [_p("Facts", st["th"]), _p(bullets(d.get("fakta")), st["body"])],
                [_p("My reasoning", st["th"]), _p((d.get("din_forklaring", "-")), st["body"])],
                [_p("AI view", st["th"]), _p((d.get("ai_vurdering", "-")), st["body"])],
                [_p("Strengths", st["th"]), _p(bullets(d.get("styrker")), st["body"])],
                [_p("Mistakes", st["th"]), _p(bullets(d.get("feil")), st["body"])],
                [_p("Next time", st["th"]), _p((d.get("neste_gang", "-")), st["body"])]]
        if d.get("mangler"):
            rows.append([_p("Missing data", st["th"]), _p(bullets(d.get("mangler")), st["body"])])
        story.append(_table(rows, [cw * .22, cw * .78], st, header=False))

    doc.build(story)
    return buf.getvalue()


def file_name(t) -> str:
    d = oslo(t.closed_at)
    sym = "".join(ch for ch in (t.symbol or "trade") if ch.isalnum() or ch in "-_.")[:20]
    return f"WZ-trade-case-{d.strftime('%Y-%m-%d') if d else 'x'}-{sym}-{t.id}.pdf"
