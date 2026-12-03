"""Samme sak fra mange medier: grupperer overskrifter som handler om det samme.

Brukes til å telle en sak én gang i nyhetsscoren, til å vise «+3 kilder» i
/bias og til å varsle bare én gang per sak. Enkel ordlikhet (Jaccard) på
viktige ord, ingen eksterne avhengigheter.
"""
import re

STOP = set("""a an the and or of to in on for at by with from as is are was were be been it its this that these those
after before over under into about amid as says said say new news report reports reportedly live update updates
us u.s. will would could may might than more most up down out off how why what who when where which via vs per""".split())


def tokens(title: str) -> frozenset[str]:
    t = re.sub(r"\s+-\s+[^-]{2,60}$", "", title or "")  # «Tittel - Utgiver»
    words = re.findall(r"[a-z0-9]+", t.lower())
    return frozenset(w for w in words if len(w) > 2 and w not in STOP)


def similar(a: frozenset[str], b: frozenset[str], threshold: float = 0.45) -> bool:
    if not a or not b:
        return False
    inter = len(a & b)
    return inter >= 3 and inter / len(a | b) >= threshold or inter >= 4 and inter / min(len(a), len(b)) >= 0.7


def topic_of(it) -> str | None:
    t = getattr(it, "topic", None)
    return t if t and t != "misc" else None


def cluster(items: list, title=lambda i: i.title) -> list[list]:
    """Grupperer i rekkefølgen de kommer (nyeste først gir nyeste som «hovedsak»).

    Har Claude gitt nyheten et tema (topic), grupperes det på temaet. Ellers ordlikhet.
    To nyheter med ulike temaer slås aldri sammen.
    """
    groups: list[tuple[frozenset[str], list[str | None], list]] = []
    for it in items:
        tk, tp = tokens(title(it)), topic_of(it)
        for g_tk, g_tp, g_items in groups:
            if (tp and g_tp[0] == tp) or (similar(tk, g_tk) and (not tp or not g_tp[0])):
                g_items.append(it)
                if tp and not g_tp[0]:
                    g_tp[0] = tp
                break
        else:
            groups.append((tk, [tp], [it]))
    return [g[2] for g in groups]
