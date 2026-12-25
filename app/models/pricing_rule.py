from ..extensions import db


class PricingRule(db.Model):
    """Per-material frame + glass + fitting rates, one row per tenant+material."""
    __tablename__ = 'pricing_rules'

    id                   = db.Column(db.Integer, primary_key=True)
    tenant_id            = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    material             = db.Column(db.String(50), nullable=False)
    frame_cost_per_metre = db.Column(db.Numeric(8, 2), nullable=False, default=3.20)
    glass_cost_per_m2    = db.Column(db.Numeric(8, 2), nullable=False, default=95.00)
    fitting_fixed        = db.Column(db.Numeric(8, 2), nullable=False, default=140.00)
    is_active            = db.Column(db.Boolean, default=True)

    __table_args__ = (
        db.UniqueConstraint('tenant_id', 'material', name='uq_pricing_tenant_material'),
    )

    def __repr__(self):
        return f'<PricingRule {self.material} tenant={self.tenant_id}>'


class OpenerPricingRule(db.Model):
    """Hardware cost per opener type, one row per tenant+opener."""
    __tablename__ = 'opener_pricing_rules'

    id            = db.Column(db.Integer, primary_key=True)
    tenant_id     = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    opener_type   = db.Column(db.String(80), nullable=False)
    hardware_cost = db.Column(db.Numeric(8, 2), nullable=False, default=0.00)
    is_active     = db.Column(db.Boolean, default=True)

    __table_args__ = (
        db.UniqueConstraint('tenant_id', 'opener_type', name='uq_opener_tenant_type'),
    )

    def __repr__(self):
        return f'<OpenerPricingRule {self.opener_type}>'


class GlazingPricingRule(db.Model):
    """Cost multiplier on glass base price per glazing type."""
    __tablename__ = 'glazing_pricing_rules'

    id               = db.Column(db.Integer, primary_key=True)
    tenant_id        = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    glazing_type     = db.Column(db.String(80), nullable=False)
    cost_multiplier  = db.Column(db.Float, nullable=False, default=0.0)
    is_active        = db.Column(db.Boolean, default=True)

    __table_args__ = (
        db.UniqueConstraint('tenant_id', 'glazing_type', name='uq_glazing_tenant_type'),
    )

    def __repr__(self):
        return f'<GlazingPricingRule {self.glazing_type}>'


# ------------------------------------------------------------------ #
#  Tenant pricing configuration (PRD p.13, p.20: F-145 to F-151)
# ------------------------------------------------------------------ #
import json
from datetime import datetime


def _load_dict(raw) -> dict:
    try:
        data = json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        return {}
    return data if isinstance(data, dict) else {}


class PricingConfig(db.Model):
    __tablename__ = 'pricing_configs'

    id        = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, unique=True, index=True)

    # {"Door|Aluminium": 500.0}
    base_prices_json  = db.Column(db.Text, nullable=True)
    # {"Automation": 350.0}
    addon_prices_json = db.Column(db.Text, nullable=True)

    install_simple   = db.Column(db.Numeric(10, 2), nullable=False, default=0, server_default='0')
    install_standard = db.Column(db.Numeric(10, 2), nullable=False, default=0, server_default='0')
    install_complex  = db.Column(db.Numeric(10, 2), nullable=False, default=0, server_default='0')
    delivery_charge  = db.Column(db.Numeric(10, 2), nullable=False, default=0, server_default='0')

    default_discount_pct    = db.Column(db.Numeric(5, 2), nullable=False, default=0, server_default='0')
    # {"<customer_id>": 5.0}  percentage per customer
    customer_discounts_json = db.Column(db.Text, nullable=True)

    # Internal only: never render on customer-facing pages or PDFs.
    margin_target_pct = db.Column(db.Numeric(5, 2), nullable=True)
    # Internal only. {"Door|Aluminium": 320.0, "Automation": 200.0}
    cost_prices_json = db.Column(db.Text, nullable=True)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    INSTALL_BANDS = ('simple', 'standard', 'complex')

    @property
    def base_prices(self) -> dict:
        return _load_dict(self.base_prices_json)

    @property
    def addon_prices(self) -> dict:
        return _load_dict(self.addon_prices_json)

    @property
    def customer_discounts(self) -> dict:
        return _load_dict(self.customer_discounts_json)

    @property
    def cost_prices(self) -> dict:
        return _load_dict(self.cost_prices_json)
    def base_price_for(self, product_type, material):
        return self.base_prices.get(f'{product_type}|{material}')

    def install_cost(self, band: str):
        band = band if band in self.INSTALL_BANDS else 'standard'
        return getattr(self, f'install_{band}') or 0

    def discount_for(self, customer_id=None):
        value = self.customer_discounts.get(str(customer_id)) if customer_id else None
        return value if value is not None else (self.default_discount_pct or 0)

    @classmethod
    def for_tenant(cls, tenant_id: int):
        return cls.query.filter_by(tenant_id=tenant_id).first()