"""M8 phase D.1: masking of secret-shaped text in copies of user-provided text that the API layer writes itself.

Used for the run's offline scenario file (``offline/scenarios/RUN-….json``), which the command line reads only for
its stand-in model settings and its run ID; the record that drives the workflow comes from the checkpoint. Also used
(Phase 1 fix C-01) for the operator's decision note or rejection reason before it is stored. The original request is
NOT changed: the M5/M6 workflow keeps it as the record's ``raw_text`` in the team checkpoint, which this module does
not touch. This is therefore exposure reduction, not complete secret removal.

Phase 1 fix C-01: ``redact`` first applies the shared format-independent masking of
``capstone.guardrails.redaction.redact_secrets`` (the values of secret environment variables such as
``PLANTGUARD_API_KEY`` or ``GEMINI_API_KEY`` whatever their format, and the credential formats known there), then
this module's own patterns: private-key blocks, AWS access key IDs, bearer tokens and labelled phrases ("password
is …", "GEMINI_API_KEY=…", "auth token: …"), written so that the sentence punctuation after a value is kept. File
paths are deliberately NOT masked here: in a stored copy of a maintenance request they are ordinary content.
Ordinary maintenance wording is left alone; a secret in another form is not recognised."""

from __future__ import annotations

import re

from capstone.guardrails.redaction import redact_secrets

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
    r"(?i)\b([A-Z0-9_]*(?:password|passwd|passphrase|passcode|pwd|secret|token|api[ _-]?key|access[ _-]?key"
    r"|client[ _-]?secret))"
    r"(\s*(?:is|was|=|:)\s*)(" + _VALUE + ")")


def redact(text: str) -> tuple[str, int]:
    """``text`` with secret-shaped parts replaced by ``[REDACTED]``, and the number of replacements (the shared
    masking counts as one replacement when it changed anything)."""
    shared = redact_secrets(text)
    count = 1 if shared != text else 0
    text = shared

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
