"""
Master Acceptance — customer approval on the Master Quotation page.

A single "Approve" on the Master Quotation page:

  1. approves every visual item
  2. accepts the quotation

Survey scheduling follows quote approval (PRD: Quote -> Survey).

Every step is idempotent: calling accept_everything() again on a
partly-finished quotation only completes the missing steps.
"""
from ...models.quotation import Quotation, QuotationStatus


def _step_visuals(tenant_id: int, quotation: Quotation, share_link, name: str) -> None:
    from . import visual_feedback_service

    state = visual_feedback_service.summary(tenant_id, quotation.id)
    if state.get('open_count'):
        raise ValueError(
            'There are open change requests. Please wait for our update '
            'before approving everything.')
    if state.get('all_approved'):
        return
    visual_feedback_service.approve_all(
        tenant_id, quotation.id, share_link=share_link, author_name=name)


def _step_quotation(tenant_id: int, quotation: Quotation, name: str) -> Quotation:
    from . import quotation_service

    if quotation.status == QuotationStatus.ACCEPTED:
        return quotation
    return quotation_service.accept_quotation(
        tenant_id=tenant_id,
        quotation_id=quotation.id,
        acceptance_method='portal',
        accepted_by_name=name,
    )


def accept_everything(
    tenant_id: int,
    quotation_id: int,
    accepted_by_name: str,
    share_link=None,
) -> dict:
    """Run the one-click approval. Raises ValueError / LookupError with a
    customer-safe message when a step cannot proceed."""
    from . import quotation_service

    name = (accepted_by_name or '').strip()
    if not name:
        raise ValueError('Please enter your full name to approve and proceed.')

    quotation = quotation_service.get_quotation(tenant_id, quotation_id)
    if not quotation:
        raise LookupError('Quotation not found')
    if quotation.status == QuotationStatus.ACCEPTED:
        pass
    elif quotation.status not in (QuotationStatus.SENT, QuotationStatus.NEGOTIATION):
        raise ValueError('This quotation is no longer open for approval.')
    elif quotation.is_expired:
        raise ValueError('This quotation has expired. Please contact us for an updated one.')

    _step_visuals(tenant_id, quotation, share_link, name)
    quotation = _step_quotation(tenant_id, quotation, name)

    return {'quotation': quotation}