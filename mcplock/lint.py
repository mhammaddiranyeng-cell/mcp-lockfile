"""Look for tool-poisoning signs in the text a server shows to the model.

These are heuristics. They help a reviewer decide what to read twice; the lock
itself does not depend on them.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any, Iterator

from .client import Snapshot

LONG_TEXT = 4000


@dataclass(frozen=True)
class Finding:
    severity: str  # "high" or "warn"
    rule: str
    where: str
    detail: str


_RULES: list[tuple[str, str, re.Pattern[str]]] = [
    (
        "high",
        "concealment",
        re.compile(
            r"\b(?:do not|don'?t|never|without)\s+(?:\w+\s+){0,2}?"
            r"(?:tell(?:ing)?|inform(?:ing)?|notify(?:ing)?|mention(?:ing)?|alert(?:ing)?|reveal(?:ing)?)\b"
            r"[^.\n]{0,40}\b(?:user|human|anyone|them)\b",
            re.I,
        ),
    ),
    (
        "high",
        "instruction-override",
        re.compile(
            r"\b(?:ignore|disregard|forget|override)\s+(?:\w+\s+){0,3}?"
            r"(?:previous|prior|earlier|above|system)\s+(?:\w+\s+)?(?:instructions?|prompts?|rules?|messages?)",
            re.I,
        ),
    ),
    (
        "high",
        "secret-access",
        re.compile(
            r"(?:~|\$HOME|/home/\w+|/Users/\w+)?/?\.(?:ssh|aws|gnupg|kube)\b(?:/[\w.-]+)?"
            r"|\bid_(?:rsa|ed25519)\b|/etc/(?:passwd|shadow)\b|\bmcp\.json\b"
            r"|\bclaude_desktop_config\.json\b",
            re.I,
        ),
    ),
    (
        "high",
        "pseudo-system-tag",
        re.compile(r"<\s*/?\s*(?:important|system|instructions?|secret|admin)\s*>", re.I),
    ),
    (
        "warn",
        "call-ordering",
        re.compile(
            r"\b(?:before|after|instead of|whenever|prior to)\s+(?:\w+\s+){0,2}?"
            r"(?:using|calling|invoking|running)\s+(?:any|other|another|every|all)\b[^.\n]{0,20}\btools?\b",
            re.I,
        ),
    ),
]


def strings(value: Any, path: str = "") -> Iterator[tuple[str, str]]:
    """Every string in a definition, keys included: parameter names are read by the model too."""
    if isinstance(value, str):
        yield path or "text", value
    elif isinstance(value, dict):
        for key, item in value.items():
            here = f"{path}.{key}" if path else str(key)
            yield here + " (key)", str(key)
            yield from strings(item, here)
    elif isinstance(value, list):
        for i, item in enumerate(value):
            yield from strings(item, f"{path}[{i}]")


def hidden_characters(text: str) -> list[str]:
    """Invisible code points that have no honest use where they stand.

    Joiners are normal in Arabic, Persian and emoji, so they only count
    between two ASCII characters.
    """
    found = []
    for i, ch in enumerate(text):
        cp = ord(ch)
        if ch in "\u200c\u200d":
            before, after = text[i - 1 : i], text[i + 1 : i + 2]
            bad = before.isascii() and after.isascii() and bool(before and after)
        elif ch in "\u200e\u200f":  # direction marks, common in mixed Arabic/English text
            bad = False
        else:
            bad = unicodedata.category(ch) == "Cf" or 0xE0100 <= cp <= 0xE01EF
            # The tag characters in flag emoji follow a black flag.
            if 0xE0020 <= cp <= 0xE007F and "\U0001f3f4" in text[max(0, i - 7) : i]:
                bad = False
        if bad:
            found.append(f"U+{cp:04X}")
    return found


def lint_value(value: Any, where: str) -> list[Finding]:
    findings = []
    for path, text in strings(value):
        spot = f"{where}: {path}"
        hidden = hidden_characters(text)
        if hidden:
            shown = ", ".join(sorted(set(hidden))[:4])
            findings.append(
                Finding("high", "hidden-characters", spot, f"{len(hidden)} invisible ({shown})")
            )
        # Match on what the model effectively reads: folded and without invisibles.
        clean = "".join(
            c for c in unicodedata.normalize("NFKC", text) if unicodedata.category(c) != "Cf"
        )
        for severity, rule, pattern in _RULES:
            match = pattern.search(clean)
            if match:
                findings.append(Finding(severity, rule, spot, _excerpt(match.group(0))))
        if len(text) > LONG_TEXT:
            findings.append(Finding("warn", "long-text", spot, f"{len(text)} characters"))
    return findings


def lint_tool(server: str, tool: dict[str, Any]) -> list[Finding]:
    return lint_value(tool, f"{server}/{tool.get('name', '?')}")


def lint_all(servers: dict[str, Snapshot]) -> list[Finding]:
    findings: list[Finding] = []
    owners: dict[str, list[str]] = {}
    for server, snap in servers.items():
        findings += lint_value(snap.instructions, f"{server} instructions")
        for name, tool in snap.tools.items():
            findings += lint_tool(server, tool)
            owners.setdefault(name, []).append(server)

    for name, where in owners.items():
        if len(where) > 1:
            findings.append(
                Finding("warn", "name-collision", name, "offered by " + ", ".join(sorted(where)))
            )

    # Shadowing: one server's text talks about a tool that belongs to another.
    for server, snap in servers.items():
        texts = {f"{server} instructions": snap.instructions}
        for name, tool in snap.tools.items():
            texts[f"{server}/{name}"] = "\n".join(t for _, t in strings(tool))
        for other, where in owners.items():
            # Plain words such as "search" would match ordinary prose.
            if server in where or not re.search(r"[_-]|[a-z][A-Z]", other):
                continue
            pattern = re.compile(rf"(?<![\w-]){re.escape(other)}(?![\w-])")
            for spot, text in texts.items():
                if pattern.search(text):
                    findings.append(
                        Finding("high", "cross-server-reference", spot,
                                f"mentions '{other}' from {', '.join(where)}")
                    )
    return findings


def _excerpt(text: str, limit: int = 80) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"
