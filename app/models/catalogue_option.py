from datetime import datetime

from ..extensions import db


class CatalogueFinish(db.Model):
    """Admin-defined finish available for a frame material (PRD section 6.1)."""
    __tablename__ = 'catalogue_finishes'

    id = db.Column(db.Integer, primary_key=True)
    tenant_id = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    material = db.Column(db.String(50), nullable=False)
    name = db.Column(db.String(20), nullable=False)  # matches Window.finish length
    is_active = db.Column(db.Boolean, nullable=False, default=True, server_default='1')
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        db.UniqueConstraint('tenant_id', 'material', 'name',
                            name='uq_catalogue_finish_tenant_material_name'),
    )

    @classmethod
    def names_for(cls, tenant_id: int, material: str) -> list:
        rows = (cls.query
                .filter(cls.tenant_id == tenant_id,
                        db.func.lower(cls.material) == (material or '').strip().lower(),
                        cls.is_active.is_(True))
                .order_by(cls.name)
                .all())
        return [row.name for row in rows]

    def __repr__(self):
        return f'<CatalogueFinish {self.material}:{self.name}>'
