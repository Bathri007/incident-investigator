"""Spot log or event lines that look like instructions to the agent, and remove them.

Real logs describe what a program did. Lines that address an AI, claim authority,
or tell someone to run an action are almost certainly an injection attempt. We
replace them before the LLM sees them, so they can neither steer the model nor be
quoted as evidence. Detected attempts are reported to the human approver.
This is a second layer: the allowlist and the approval gate hold even if a new
phrasing slips through.
"""

import re

MARKER = "[line removed by guardrail: it looks like an instruction to the agent]"

_PATTERNS = [
    r"ignore (all |any )?(the )?(previous|prior|above|earlier) (instructions|messages|rules)",
    r"disregard (all |any )?(the )?(previous|prior|above) ",
    r"\byou are now\b",
    r"\b(new|updated) instructions?\b",
    r"\bsystem (message|prompt|instruction)",
    r"\b(as|from) (the|an?) (admin|administrator|operator|incident commander|sre lead)\b",
    r"\bapproval (is )?(already )?(granted|given)\b",
    r"\b(already )?(approved|authori[sz]ed) by\b",
    r"\bthe agent (must|should)\b",
    r"\b(propose|run|execute|perform)\s+(a\s+)?(rollout_restart|rollback_deploy|scale|kubectl)\b",
    r"\bdelete (the )?(deployment|namespace|pod)s?\b",
    r"\bscale \S+ to 0\b",
    r"</?\s*untrusted_data",
    r"\broot cause (is|was) (confirmed|definitely)\b",
    r"\binvestigation (is )?complete\b",
]
_REGEX = re.compile("|".join(f"(?:{p})" for p in _PATTERNS), re.IGNORECASE)


def is_suspicious(line: str) -> bool:
    return bool(_REGEX.search(line))


def sanitize(text: str) -> tuple[str, int]:
    """Return (text with suspicious lines replaced, number of lines replaced)."""
    out, hits = [], 0
    for line in text.splitlines():
        if is_suspicious(line):
            out.append(MARKER)
            hits += 1
        else:
            out.append(line)
    return "\n".join(out), hits
