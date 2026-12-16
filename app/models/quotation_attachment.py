from datetime import datetime

from ..extensions import db


class AttachMode:
    EMBED = 'embed'   # images / renders / snapshots: drawn inside the PDF
    LINK  = 'link'    # PDFs: listed with a customer link

    ALL = (EMBED, LINK)


class QuotationAttachment(db.Model):
    """A project file attached to one quotation version.

    The file bytes are copied at attach time (frozen_path), so later edits or
    re-exports of the project file never change a quotation already sent."""

    __tablename__ = 'quotation_attachments'

    id                = db.Column(db.Integer, primary_key=True)
    tenant_id         = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    quotation_id      = db.Column(db.Integer, db.ForeignKey('quotations.id'), nullable=False, index=True)
    quotation_version = db.Column(db.Integer, nullable=False, default=1)
    project_file_id   = db.Column(db.Integer, db.ForeignKey('project_files.id'), nullable=True, index=True)

    name              = db.Column(db.String(200), nullable=False)
    ext               = db.Column(db.String(10), nullable=False)
    category          = db.Column(db.String(20), nullable=False)
    frozen_path       = db.Column(db.String(500), nullable=False)
    size_bytes        = db.Column(db.Integer, nullable=False, default=0)

    mode              = db.Column(db.String(10), nullable=False, default=AttachMode.EMBED)
    sort_order        = db.Column(db.Integer, nullable=False, default=0)
    caption           = db.Column(db.String(200), nullable=True)

    added_by          = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    added_at          = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    removed_at        = db.Column(db.DateTime, nullable=True)

    quotation    = db.relationship(
        'Quotation',
        backref=db.backref('attachments', lazy='dynamic', cascade='all, delete-orphan'),
    )
    project_file = db.relationship('ProjectFile', foreign_keys=[project_file_id])

    @property
    def is_removed(self) -> bool:
        return self.removed_at is not None

    @property
    def is_embed(self) -> bool:
        return self.mode == AttachMode.EMBED

    @property
    def is_image(self) -> bool:
        return self.ext in ('png', 'jpg', 'jpeg', 'webp')

    @property
    def display_name(self) -> str:
        return self.caption or f'{self.name}.{self.ext}'

    def __repr__(self):
        return f'<QuotationAttachment q={self.quotation_id} v{self.quotation_version} {self.name}.{self.ext}>'
