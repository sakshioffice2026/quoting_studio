from datetime import datetime
from ..extensions import db
from sqlalchemy import event, inspect
from sqlalchemy.orm.attributes import set_committed_value
from flask import has_request_context
from flask_login import current_user
from .interaction import Interaction
class LeadStatus:
    NEW       = 'LEAD-NEW'
    ASSIGNED  = 'LEAD-ASSIGNED'
    DUPLICATE = 'LEAD-DUPLICATE'
    INVALID   = 'LEAD-INVALID'
    CONTACTED    = 'LEAD-CONTACTED'
    QUALIFIED    = 'LEAD-QUALIFIED'
    DISQUALIFIED = 'LEAD-DISQUALIFIED'
    ALL = [NEW, CONTACTED, QUALIFIED, DISQUALIFIED, ASSIGNED, DUPLICATE, INVALID]
    LABELS = {
        NEW:       'New',
        ASSIGNED:  'Assigned',
        DUPLICATE: 'Duplicate',
        INVALID:   'Invalid',
        CONTACTED:    'Contacted',
        QUALIFIED:    'Qualified',
        DISQUALIFIED: 'Disqualified',
    }


class FollowUpStatus:
    IN_PROGRESS = 'FUP-IN_PROGRESS'
    QUALIFIED   = 'FUP-QUALIFIED'
    NURTURE     = 'FUP-NURTURE'
    LOST        = 'FUP-LOST'

    ALL = [IN_PROGRESS, QUALIFIED, NURTURE, LOST]
    LABELS = {
        IN_PROGRESS: 'In Progress',
        QUALIFIED:   'Qualified',
        NURTURE:     'Nurture',
        LOST:        'Lost',
    }


class ProductInterest:
    DOORS   = 'doors'
    WINDOWS = 'windows'
    ROOF    = 'roof'
    GARAGE  = 'garage'
    GRILL   = 'grill'
    BOTH    = 'both'

    ALL = [DOORS, WINDOWS, ROOF, GARAGE, GRILL, BOTH]

class SourceChannel:
    WEBSITE         = 'website'
    CUSTOMER_PORTAL = 'customer_portal'
    CALL            = 'call'
    REFERRAL        = 'referral'
    META_AD         = 'meta_ad'
    GOOGLE_AD       = 'google_ad'
    WALK_IN         = 'walk_in'
    ARCHITECT       = 'architect'
    EXHIBITION      = 'exhibition'
    SOCIAL          = 'social'

    ALL = [WEBSITE, CUSTOMER_PORTAL, CALL, REFERRAL, META_AD, GOOGLE_AD,
           WALK_IN, ARCHITECT, EXHIBITION, SOCIAL]
    ALL = [WEBSITE, CALL, WALK_IN, REFERRAL, ARCHITECT, EXHIBITION, SOCIAL]
    ALL = [WEBSITE, CALL, WALK_IN, REFERRAL, ARCHITECT, EXHIBITION, SOCIAL]
class PropertyType:
    RESIDENTIAL = 'residential'
    COMMERCIAL  = 'commercial'

    ALL = [RESIDENTIAL, COMMERCIAL]

class Lead(db.Model):
    __tablename__ = 'leads'

    id                 = db.Column(db.Integer, primary_key=True)
    tenant_id          = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    customer_id        = db.Column(db.Integer, db.ForeignKey('customers.id'), nullable=True, index=True)
    project_id         = db.Column(db.Integer, db.ForeignKey('projects.id'), nullable=True, index=True)
    project_type_id    = db.Column(db.Integer, db.ForeignKey('project_types.id'), nullable=True, index=True)
    job_id             = db.Column(db.String(20), unique=True, nullable=True, index=True)
    # raw enquiry capture (kept even after dedup/merge into a Customer)
    source_channel     = db.Column(db.String(30), nullable=False, default=SourceChannel.WEBSITE)
    customer_name      = db.Column(db.String(200), nullable=False)
    project_name       = db.Column(db.String(200), nullable=True)
    phone              = db.Column(db.String(30), nullable=True, index=True)
    email              = db.Column(db.String(200), nullable=True, index=True)
    project_city       = db.Column(db.String(120), nullable=True)
    project_address    = db.Column(db.String(500), nullable=True)
    product_interest   = db.Column(db.String(20), nullable=True)
    property_type      = db.Column(db.String(20), nullable=True)
    estimated_dimensions = db.Column(db.String(200), nullable=True)
    approx_quantity    = db.Column(db.Integer, nullable=True)
    budget_band        = db.Column(db.String(60), nullable=True)

    assigned_to        = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True, index=True)

    status              = db.Column(db.String(20), default=LeadStatus.NEW, nullable=False, index=True)
    follow_up_status     = db.Column(db.String(20), nullable=True, index=True)
    duplicate_of_lead_id = db.Column(db.Integer, db.ForeignKey('leads.id'), nullable=True)
    lost_reason           = db.Column(db.Text, nullable=True)

    created_at = db.Column(db.DateTime, default=datetime.utcnow, nullable=False)
    updated_at = db.Column(
        db.DateTime, default=datetime.utcnow,
        onupdate=datetime.utcnow, nullable=False
    )

    assignee = db.relationship('User', foreign_keys=[assigned_to])
    duplicate_of = db.relationship('Lead', remote_side=[id])
    project_type = db.relationship('ProjectType')
    interactions = db.relationship(
        'Interaction', backref='lead', lazy='dynamic',
        cascade='all, delete-orphan',
        order_by='Interaction.created_at'
    )

    @property
    def status_label(self) -> str:
        return LeadStatus.LABELS.get(self.status, self.status)

    @property
    def follow_up_status_label(self) -> str:
        return FollowUpStatus.LABELS.get(self.follow_up_status, self.follow_up_status or '')

    @property
    def display_name(self) -> str:
        """Project name shown everywhere; falls back to the customer name."""
        return (self.project_name or '').strip() or self.customer_name

    def to_dict(self) -> dict:
        return {
            'id':                self.id,
            'tenant_id':         self.tenant_id,
            'customer_id':       self.customer_id,
            'project_id':        self.project_id,
            'project_type_id':   self.project_type_id,
            'source_channel':    self.source_channel,
            'customer_name':     self.customer_name,
            'project_name':      self.project_name,
            'phone':             self.phone,
            'email':             self.email,
            'project_city':      self.project_city,
            'project_address':   self.project_address,
            'product_interest':  self.product_interest,
            'approx_quantity':   self.approx_quantity,
            'budget_band':       self.budget_band,
            'property_type':     self.property_type,
            'estimated_dimensions': self.estimated_dimensions,
            'assigned_to':       self.assigned_to,
            'status':            self.status,
            'follow_up_status':  self.follow_up_status,
            'lost_reason':       self.lost_reason,
            'created_at':        self.created_at.isoformat() if self.created_at else None,
        }

    def __repr__(self):
        return f'<Lead {self.customer_name} {self.status}>'


@event.listens_for(Lead, 'after_insert')
def _set_lead_job_id(mapper, connection, target):
    job_id = f'JOB-LD{target.id:04d}'
    connection.execute(
        Lead.__table__.update()
        .where(Lead.__table__.c.id == target.id)
        .values(job_id=job_id)
    )
    set_committed_value(target, 'job_id', job_id)


@event.listens_for(Lead, 'before_update')
def _lock_lead_job_id(mapper, connection, target):
    """Job ID cannot change once the lead is Qualified (PRD p10)."""
    state = inspect(target)
    job_hist = state.attrs.job_id.history
    if not job_hist.has_changes():
        return
    old_job_id = job_hist.deleted[0] if job_hist.deleted else None
    if old_job_id is None:
        return
    fup_hist = state.attrs.follow_up_status.history
    old_fup = fup_hist.deleted[0] if fup_hist.deleted else (
        fup_hist.unchanged[0] if fup_hist.unchanged else None
    )
    if old_fup == FollowUpStatus.QUALIFIED:
        raise ValueError('Job ID is locked after the lead is Qualified')
    

@event.listens_for(Lead, 'after_update')
def _log_lead_status_change(mapper, connection, target):
    """Record every status change against the lead (PRD p10)."""
    history = inspect(target).attrs.status.history
    if not history.has_changes() or not history.deleted:
        return
    old, new = history.deleted[0], target.status
    if old == new:
        return
    user_id = None
    if has_request_context() and current_user.is_authenticated:
        user_id = current_user.id
    connection.execute(
        Interaction.__table__.insert().values(
            tenant_id=target.tenant_id,
            lead_id=target.id,
            created_by=user_id,
            interaction_type='status_change',
            notes=f'Status changed from {LeadStatus.LABELS.get(old, old)} '
                  f'to {LeadStatus.LABELS.get(new, new)}',
        )
    )
