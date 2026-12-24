"""Stable paragraph references for imported trip guides, including duplicate paragraphs."""

import hashlib
import re


def paragraphs(source, query, limit=6000):
    if not source:
        return {}
    version = hashlib.sha256(source.encode()).hexdigest()[:16]
    parts = re.split(
        r"\n\s*\n|(?=^#{1,4}\s)", source.replace("\r\n", "\n"), flags=re.MULTILINE
    )
    entries = {}
    for index, part in enumerate(filter(None, (p.strip() for p in parts))):
        for pos in range(0, len(part), 1000):
            ref = f"guide-{index}" + (f"-{pos}" if pos else "")
            entries[ref] = {
                "version": version,
                "paragraph": index + 1,
                "offset": pos,
                "text": part[pos : pos + 1000],
            }
    words = set(re.findall(r"[a-zA-Z0-9]{3,}", query.lower()))
    words.update(re.findall(r"(?=([\u4e00-\u9fff]{2}))", query)[:80])
    chosen = set()
    ranked = sorted(
        entries, key=lambda k: -sum(w in entries[k]["text"].lower() for w in words)
    )
    for key in ranked:
        size = len(entries[key]["text"])
        if size <= limit:
            chosen.add(key)
            limit -= size
        if not limit or len(chosen) >= 32:
            break
    return {k: v for k, v in entries.items() if k in chosen}


def documents(guides, query):
    """Split the input budget across sources. Keep IDs distinct for identical place names."""
    evidence = {}
    for i, guide in enumerate(guides, 1):
        for key, section in paragraphs(
            guide["text"], query, 6000 // len(guides)
        ).items():
            evidence[f"guide-{i}-{key[6:]}"] = dict(section, document=i)
    return evidence


def citations(draft, evidence):
    return {
        key: evidence[key]
        for key in draft["refs"]
        if key.startswith("guide-") and key in evidence
    }
