from datetime import datetime

from ..extensions import db


class FileCategory:
    IMAGE   = 'image'
    CAD     = 'cad'
    DRAWING = 'drawing'
class FileCategory:
    IMAGE    = 'image'
    CAD      = 'cad'
    DRAWING  = 'drawing'
    VISUAL   = 'visual'
    DOCUMENT = 'document'

    ALL = (IMAGE, CAD, DRAWING, VISUAL, DOCUMENT)

    LABELS = {
        IMAGE:    'Images',
        CAD:      '3D / CAD',
        DRAWING:  'Drawings',
        VISUAL:   'Visuals',
        DOCUMENT: 'Documents',
    }

    # Categories a customer-facing quotation may use (images embed, PDFs link)
    ATTACHABLE = (IMAGE, VISUAL, DOCUMENT)

    # extension -> default category (feeders may override, e.g. renders -> VISUAL)
    BY_EXT = {
        'png':   IMAGE,
        'jpg':   IMAGE,
        'jpeg':  IMAGE,
        'webp':  IMAGE,
        'step':  CAD,
        'stp':   CAD,
        'fcstd': CAD,
        'glb':   CAD,
        'stl':   CAD,
        'dxf':   DRAWING,
        'dwg':   DRAWING,
        'pdf':   DOCUMENT,
    }


class FileSource:
    GENERATED = 'generated'
    UPLOADED  = 'uploaded'
    SNAPSHOT  = 'snapshot'


class PreviewStatus:
    NONE    = 'none'
    PENDING = 'pending'
    READY   = 'ready'
    FAILED  = 'failed'


class ProjectFile(db.Model):
    """One stored asset (image, STEP, FCStd, DXF, PDF ...) linked to a project
    and optionally to one of its door/window units. Originals are kept as-is;
    a cached .glb preview (preview_path) is built for 3D/CAD files."""

    __tablename__ = 'project_files'

    id             = db.Column(db.Integer, primary_key=True)
    tenant_id      = db.Column(db.Integer, db.ForeignKey('tenants.id'), nullable=False, index=True)
    project_id     = db.Column(db.Integer, db.ForeignKey('projects.id'), nullable=False, index=True)
    window_id      = db.Column(db.Integer, db.ForeignKey('windows.id'), nullable=True, index=True)
    source_file_id = db.Column(db.Integer, db.ForeignKey('project_files.id'), nullable=True, index=True)
    category       = db.Column(db.String(20), nullable=False)
    ext            = db.Column(db.String(10), nullable=False)
    name           = db.Column(db.String(200), nullable=False)
    storage_path   = db.Column(db.String(500), nullable=False)
    size_bytes     = db.Column(db.Integer, nullable=False, default=0)
    source         = db.Column(db.String(20), nullable=False, default=FileSource.GENERATED)

    preview_path   = db.Column(db.String(500), nullable=True)
    preview_status = db.Column(db.String(20), nullable=False, default=PreviewStatus.NONE)

    created_by     = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True, index=True)
    created_at     = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)
    deleted_at     = db.Column(db.DateTime, nullable=True)

    project = db.relationship('Project', backref=db.backref('files', lazy='dynamic'))
    window  = db.relationship('Window', backref=db.backref('files', lazy='dynamic'))
    creator = db.relationship('User', foreign_keys=[created_by])

    @property
    def is_deleted(self) -> bool:
        return self.deleted_at is not None

    @property
    def is_viewable_3d(self) -> bool:
        return self.ext in ('step', 'stp', 'fcstd', 'glb', 'stl')

    @property
    def is_image(self) -> bool:
               return self.ext in ('png', 'jpg', 'jpeg', 'webp')

    def __repr__(self):
        return f'<ProjectFile {self.id} {self.name}.{self.ext}>'
