from __future__ import annotations

from uuid import UUID

from app.llm.schemas import FailureReportLLMOutput


def verify_and_filter_citations(
    report: FailureReportLLMOutput,
    valid_evidence_ids: set[UUID],
) -> tuple[FailureReportLLMOutput | None, list[str]]:
    """Reject fabricated UUID citations; return None if zero grounded claims remain."""
    rejected: list[str] = []
    valid_claims = []
    for claim in report.claims:
        bad = [cid for cid in claim.cited_evidence_ids if cid not in valid_evidence_ids]
        if bad:
            rejected.append(
                f"Dropped claim referencing non-existent evidence ID(s): {[str(x) for x in bad]}"
            )
            continue
        valid_claims.append(claim)

    if not valid_claims:
        return None, rejected

    valid_hints = []
    for hint in report.minimal_fix_hints:
        bad = [cid for cid in hint.cited_evidence_ids if cid not in valid_evidence_ids]
        if bad:
            rejected.append(
                f"Dropped fix hint referencing non-existent evidence ID(s): {[str(x) for x in bad]}"
            )
            continue
        valid_hints.append(hint)

    filtered = FailureReportLLMOutput(
        root_cause_summary=report.root_cause_summary,
        claims=valid_claims,
        suggested_next_steps=report.suggested_next_steps,
        minimal_fix_hints=valid_hints,
        limitations_and_uncertainty=report.limitations_and_uncertainty,
    )
    return filtered, rejected
