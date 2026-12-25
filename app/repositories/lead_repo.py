from ..extensions import db
from ..models import Lead


def get_by_id(tenant_id: int, lead_id: int):
    return Lead.query.filter_by(tenant_id=tenant_id, id=lead_id).first()


def find_open_duplicate(tenant_id: int, phone: str | None, email: str | None,
                        product_interest: str | None = None,
                        project_name: str | None = None):
    """Latest existing lead with the same phone or email (PRD p10)."""
    contact = []
    if phone:
        contact.append(Lead.phone == phone)
    if email:
        contact.append(Lead.email == email)
    if not contact:
        return None

    return (Lead.query
            .filter(Lead.tenant_id == tenant_id, db.or_(*contact))
            .order_by(Lead.created_at.desc(), Lead.id.desc())
            .first())


def list_all(tenant_id: int, status: str | None = None, assigned_to: int | None = None):
    q = Lead.query.filter_by(tenant_id=tenant_id)
    if status:
        q = q.filter_by(status=status)
    if assigned_to:
        q = q.filter_by(assigned_to=assigned_to)
    return q.order_by(Lead.created_at.desc()).all()


def create(tenant_id: int, **fields) -> Lead:
    lead = Lead(tenant_id=tenant_id, **fields)
    db.session.add(lead)
    db.session.flush()
    return lead


def update(lead: Lead, **fields) -> Lead:
    old_status = lead.status
    for key, value in fields.items():
        if hasattr(lead, key):
            setattr(lead, key, value)
    if lead.status != old_status:
        from flask_login import current_user
        from ..models import Interaction
        db.session.add(Interaction(
            tenant_id=lead.tenant_id,
            lead_id=lead.id,
            created_by=current_user.id if current_user and current_user.is_authenticated else None,
            interaction_type='note',
            notes=f'Status changed: {old_status} -> {lead.status}',
        ))
    db.session.flush()
    return lead


def delete(lead: Lead) -> None:
    db.session.delete(lead)
    db.session.flush()
