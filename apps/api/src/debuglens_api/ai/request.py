"""The request an operator approves: what exactly a provider would receive (ADR-015)."""

import hashlib
import json
from dataclasses import dataclass

from debuglens_api.ai.answer import INSTRUCTIONS, output_schema
from debuglens_api.ai.brief import Brief
from debuglens_api.ai.provider import AnalysisProvider, canonical_json


@dataclass(frozen=True, slots=True)
class PreparedRequest:
    """A provider's request for one brief, as it is shown, approved, stored, and sent.

    Attributes:
        brief: The brief the request carries.
        body: The request body.
        text: The body as stored: compact JSON.
        sha256: The SHA-256 digest of ``text`` encoded as UTF-8, in hex; an
            operator approves the request by quoting it.
        size: The size of ``text`` encoded as UTF-8, in bytes.
    """

    brief: Brief
    body: dict[str, object]
    text: str
    sha256: str
    size: int

    def labels_json(self) -> str:
        """What the brief's labels stand for, as stored with the analysis."""
        return json.dumps(self.brief.labels, separators=(",", ":"), ensure_ascii=False)


def prepare_request(provider: AnalysisProvider, brief: Brief) -> PreparedRequest:
    """The request ``provider`` would receive for ``brief``."""
    body = provider.build_body(INSTRUCTIONS, brief.text(), output_schema(brief))
    data = canonical_json(body)
    return PreparedRequest(
        brief=brief,
        body=body,
        text=data.decode("utf-8"),
        sha256=hashlib.sha256(data).hexdigest(),
        size=len(data),
    )
