"""M8 phase D.1: masking of secret-shaped text in copies of a request that the API layer writes itself.

Used for the run's offline scenario file (``offline/scenarios/RUN-….json``), which the command line reads only for
its stand-in model settings and its run ID; the record that drives the workflow comes from the checkpoint. The
original request is NOT changed: the M5/M6 workflow keeps it as the record's ``raw_text`` in the team checkpoint,
which this module does not touch. This is therefore exposure reduction, not complete secret removal.

The patterns are deliberately narrow (well-known token formats and "password is …"-style phrases), so that ordinary
maintenance wording is left alone. A secret in another form is not recognised."""

from __future__ import annotations

import re

MASK = "[REDACTED]"

_VALUE = r"(?:[^\s,;.'\"]|\.(?=[^\s.]))+"  # a value up to whitespace or a trailing full stop
_TOKENS = (
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}"),
    re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"),
    re.compile(r"(?i)\bbearer\s+(?=[A-Za-z0-9._~+/\-]{8,})[A-Za-z0-9_~+/\-]+(?:\.[A-Za-z0-9_~+/\-]+)*=*"),
)
_LABELLED = re.compile(
    r"(?i)\b(password|passwd|passphrase|passcode|secret|token|api[ _-]?key|access[ _-]?key|client[ _-]?secret)"
    r"(\s*(?:is|was|=|:)\s*)(" + _VALUE + ")")


def redact(text: str) -> tuple[str, int]:
    """``text`` with secret-shaped parts replaced by ``[REDACTED]``, and the number of replacements."""
    count = 0

    def labelled(match: re.Match[str]) -> str:
        nonlocal count
        if match.group(3) == MASK:
            return match.group(0)
        count += 1
        return match.group(1) + match.group(2) + MASK

    for pattern in _TOKENS:
        text, n = pattern.subn(MASK, text)
        count += n
    text = _LABELLED.sub(labelled, text)
    return text, count
