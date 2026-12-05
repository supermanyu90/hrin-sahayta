"""The deterministic core, called by the voice agent's tools and the REST routes.

Nothing here talks to a model. Facts go in; the money analysis and the
compliance report come out — the same code, tests and guarantees as Hrin Vidhi.
"""

from __future__ import annotations

from backend.analysis.rules import RuleContext, evaluate
from backend.finance import analyse_debt
from backend.schemas import (
    ComplianceReport,
    DebtAnalysis,
    DocumentKind,
    LoanFacts,
    NoticeFacts,
    ParsedDocument,
)


def analyse(
    loan: LoanFacts | None, notice: NoticeFacts | None
) -> tuple[DebtAnalysis | None, ComplianceReport]:
    debt = None
    notes: list[str] = []
    if loan and loan.principal and loan.quoted_rate is not None and loan.tenure_months:
        debt = analyse_debt(
            principal=loan.principal,
            quoted_rate=loan.quoted_rate,
            tenure_months=loan.tenure_months,
            rate_type=loan.rate_type,
            processing_fee=loan.processing_fee or 0.0,
            other_fees_total=sum(f.amount or 0.0 for f in loan.other_fees),
        )
    elif loan is not None:
        notes.append(
            "The loan paper did not yield a principal, rate and tenure together, so the "
            "true-cost calculation could not be run."
        )
    report = evaluate(RuleContext(loan=loan, notice=notice, debt=debt, extra_notes=notes))
    return debt, report


def merge_document(
    existing: ParsedDocument | None, parsed: ParsedDocument
) -> tuple[ParsedDocument, DebtAnalysis | None, ComplianceReport]:
    """Fold a newly parsed photo into what the case already holds.

    The loan paper and the notice arrive as separate photographs, so each fills
    its own half of the picture rather than replacing the other.
    """
    loan = parsed.loan_facts or (existing.loan_facts if existing else None)
    notice = parsed.notice_facts or (existing.notice_facts if existing else None)
    kind = parsed.kind
    if loan is not None and notice is not None:
        kind = DocumentKind.UNKNOWN
    combined = ParsedDocument(
        kind=kind,
        loan_facts=loan,
        notice_facts=notice,
        provider=parsed.provider,
        parse_confidence=parsed.parse_confidence,
        unreadable_regions=parsed.unreadable_regions,
    )
    debt, report = analyse(loan, notice)
    return combined, debt, report
