from datetime import datetime
from ..extensions import db


class ConfigRule(db.Model):
    """Admin-defined configurator compatibility rule (PRD p.11-12, p.20).

    Evaluated as:  IF <if_field> <if_op> <if_value>
                   THEN <then_field> <then_op> <then_value>

    Examples
      IF security_rating = RC3        THEN material in [Steel, Aluminium]
      IF fire_rating     = FD30       THEN material not_in [uPVC]
      IF product_subtype = Bi-fold    THEN width_mm max 4200
      IF product_subtype = Bi-fold    THEN width_mm min 1800
      IF add_ons         contains Automation THEN material in [Steel, Aluminium]

    *_value columns hold a JSON scalar or JSON list.
    """
    __tablename__ = 'config_rules'

    # Operators
    OP_EQ       = 'eq'
    OP_NEQ      = 'neq'
    OP_IN       = 'in'
    OP_NOT_IN   = 'not_in'
    OP_CONTAINS = 'contains'
    OP_MIN      = 'min'
    OP_MAX      = 'max'

    IF_OPS   = (OP_EQ, OP_NEQ, OP_IN, OP_NOT_IN, OP_CONTAINS)
    THEN_OPS = (OP_EQ, OP_NEQ, OP_IN, OP_NOT_IN, OP_MIN, OP_MAX)

    FIELDS = (
        'product_type', 'product_subtype', 'width_mm', 'height_mm', 'depth_mm',
        'material', 'glazing_type', 'finish', 'colour',
        'security_rating', 'fire_rating', 'add_ons',
    )

    id          = db.Column(db.Integer, primary_key=True)
    tenant_id   = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    name        = db.Column(db.String(160), nullable=False)

    if_field    = db.Column(db.String(40), nullable=False)
    if_op       = db.Column(db.String(12), nullable=False, default=OP_EQ)
    if_value    = db.Column(db.Text, nullable=False)

    then_field  = db.Column(db.String(40), nullable=False)
    then_op     = db.Column(db.String(12), nullable=False)
    then_value  = db.Column(db.Text, nullable=False)

    message     = db.Column(db.String(255), nullable=True)
    compliance_note = db.Column(db.Text, nullable=True)
    is_active   = db.Column(db.Boolean, nullable=False, default=True, index=True)
    created_at  = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    updated_at  = db.Column(db.DateTime, nullable=False, default=datetime.utcnow,
                            onupdate=datetime.utcnow)

    def to_dict(self) -> dict:
        return {
            'id':              self.id,
            'name':            self.name,
            'if_field':        self.if_field,
            'if_op':           self.if_op,
            'if_value':        self.if_value,
            'then_field':      self.then_field,
            'then_op':         self.then_op,
            'then_value':      self.then_value,
            'message':         self.message,
            'compliance_note': self.compliance_note,
            'is_active':       self.is_active,
        }

    def __repr__(self):
        return f'<ConfigRule {self.name} tenant={self.tenant_id}>'
