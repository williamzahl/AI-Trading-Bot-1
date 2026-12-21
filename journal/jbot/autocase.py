"""Automatisk trade-case: William sender bilder + tekst, AI fordeler bildene på stegene og skriver tekstene."""
import logging

from jbot import ai, bot, store
from jbot import texts as T

log = logging.getLogger("journal")
IDEA_ABOUT = "Trade-idé"


def idea_text(t) -> str:
    """All fri tekst han har sendt om traden (hvorfor, idé, tanker)."""
    return "\n".join(f"- {x.get('text', '')}" for x in (t.thoughts or []) if x.get("text"))


def apply(t, d: dict, refs: list[str], hints: list[str]) -> dict:
    """Bygg stegene på nytt ut fra AI-svaret. Bilder AI ikke plasserte havner på steg 5."""
    steps: dict = {str(i): {"texts": [], "captions": [], "photos": [], "voices": 0} for i in range(1, 6)}
    placed = set()
    for im in d.get("images") or []:
        i, n = im.get("index"), im.get("step")
        if not isinstance(i, int) or not 0 <= i < len(refs) or i in placed or n not in range(1, 6):
            continue
        placed.add(i)
        steps[str(n)]["photos"].append(refs[i])
        steps[str(n)]["captions"].append(str(im.get("caption") or "")[:500])
    for i, ref in enumerate(refs):
        if i not in placed:
            steps["5"]["photos"].append(ref)
            steps["5"]["captions"].append(hints[i] if i < len(hints) else "")
    for s in d.get("steps") or []:
        n = s.get("step")
        pts = [str(p).strip() for p in s.get("points") or [] if str(p).strip()]
        if n in range(1, 6) and pts:
            steps[str(n)]["texts"] = ["\n".join(pts)]
    steps = {k: v for k, v in steps.items() if v["photos"] or v["texts"]}
    fields = {"steps": steps}
    if d.get("title") and not t.title:
        fields["title"] = str(d["title"])[:120]
    if d.get("setup") and not t.setup:
        fields["setup"] = d["setup"]
    if d.get("notes"):
        fields["notes"] = (t.notes + "\n" if t.notes else "") + str(d["notes"])
    cl = {c["key"]: bool(c["value"]) for c in d.get("checklist") or [] if c.get("key") in dict((k, 1) for k, _, _ in T.CHECKLIST)}
    if cl and not t.checklist:
        fields["checklist"] = cl
    return fields


async def run(tid: int, text: str = "", new_images: list[tuple[bytes, str]] | None = None, finish: bool = True) -> bool:
    """Samle alle bilder på traden + nye, la AI lage casen, lagre, og (som standard) lag AI-vurdering og PDF."""
    t = store.get(tid)
    if not t:
        return False
    if not ai.enabled():  # uten AI: lagre det som er sendt og lag PDF som vanlig
        if text.strip():
            th = list(t.thoughts or []) + [{"about": IDEA_ABOUT, "text": text.strip(),
                                            "at": store.now_utc().isoformat(timespec="seconds")}]
            store.save(tid, thoughts=th)
        if finish:
            await bot.finish(tid)
        return False
    refs, hints, raws = [], [], []
    for k in sorted((t.steps or {}), key=lambda x: int(x) if str(x).isdigit() else 99):
        s = (t.steps or {})[k]
        caps = list(s.get("captions") or [])
        for n, ref in enumerate(s.get("photos") or []):
            b = await bot.image(ref)
            if b:
                refs.append(ref)
                hints.append(caps[n] if n < len(caps) else "")
                raws.append(b)
    for raw, hint in new_images or []:
        try:
            ref = store.add_image(tid, raw)
        except Exception:
            continue
        b = store.image_bytes(ref)
        refs.append(ref)
        hints.append(hint)
        raws.append(b[0] if b else raw)
    if text.strip():
        th = list(t.thoughts or []) + [{"about": IDEA_ABOUT, "text": text.strip(),
                                        "at": store.now_utc().isoformat(timespec="seconds")}]
        t = store.save(tid, thoughts=th)
    old_texts = " | ".join(x for s in (t.steps or {}).values() for x in s.get("texts") or [] if x)
    d = await ai.auto_case(t, idea_text(t) + (f"\nTidligere steg-tekst: {old_texts}" if old_texts else ""),
                           list(zip(raws, hints)))
    if not d:
        log.warning("Auto-case #%s feilet: %s", tid, ai.last_error)
        await bot.send(f"Klarte ikke å lage casen for #{tid} nå (AI-feil). Bildene og teksten er lagret.",
                       bot.auto_button(tid), silent=True)
        return False
    store.save(tid, last_activity_at=store.now_utc(), **apply(t, d, refs, hints))
    if finish:
        await bot.finish(tid)
    return True
