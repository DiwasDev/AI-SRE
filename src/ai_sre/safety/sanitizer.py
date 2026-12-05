"""Deterministic secret/PII scrubbing and untrusted-evidence delimiting."""

from __future__ import annotations

import re

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(sk-[A-Za-z0-9\-_]{16,})\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9\-._~+/]+=*"), r"\1[REDACTED_TOKEN]"),
    (
        re.compile(
            r"(?i)\b([A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|DSN)[A-Z0-9_]*)\s*([=:])\s*([^\s\"',;]+|\"[^\"]*\"|'[^']*')"
        ),
        r"[REDACTED_SECRET_ASSIGNMENT]",
    ),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
)


def scrub_secrets(text: str) -> str:
    """Redact common API keys, tokens, secret assignments, and email PII."""
    cleaned = text
    for pattern, replacement in _SECRET_PATTERNS:
        cleaned = pattern.sub(replacement, cleaned)
    return cleaned


def wrap_untrusted(source: str, content: str) -> str:
    """Scrub secrets/PII and isolate untrusted log/commit text from breaking out of tags."""
    scrubbed = scrub_secrets(content)
    escaped = scrubbed.replace("</untrusted_evidence>", "&lt;/untrusted_evidence&gt;")
    safe_source = re.sub(r"[^A-Za-z0-9_.:/-]", "_", source)
    return f'<untrusted_evidence source="{safe_source}">\n{escaped}\n</untrusted_evidence>'
