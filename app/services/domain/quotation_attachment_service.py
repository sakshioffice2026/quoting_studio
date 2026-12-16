"""
app/services/domain/quotation_attachment_service.py

Attach customer-safe project files (images, renders, 3D snapshots, PDFs) to a
quotation. Only attachable files are accepted (CAD exports and DXF/DWG are
never allowed). Each attachment keeps its own frozen copy of the file, so a
quotation that was sent never changes when the project file is re-exported.

Errors:  LookupError  -> not found
         ValueError   -> rule violation (shown to the user as a message)
"""
from __future__ import annotations

import logging
import os
import shutil
import uuid
from datetime import datetime

from flask import current_app

from ...extensions import db
from ...models import AttachMode, ProjectFile, Quotation, QuotationAttachment
from .. import project_file_service as pfs

logger = logging.getLogger(__name__)

MAX_ATTACHMENTS = 20
IMAGE_EXTS = ('png', 'jpg', 'jpeg', 'webp')
FROZEN_DIR = 'quotation_attachments'


# ══════════════════════════════════════════════════════════════════════
# LOOKUP
# ══════════════════════════════════════════════════════════════════════

def _quotation(tenant_id: int, quotation_id: int) -> Quotation:
    q = Quotation.query.filter_by(id=quotation_id, tenant_id=tenant_id).first()
    if q is None:
        raise LookupError('Quotation not found')
    return q


def list_attachments(tenant_id: int, quotation_id: int) -> list[QuotationAttachment]:
    return (QuotationAttachment.query
            .filter_by(tenant_id=tenant_id, quotation_id=quotation_id)
            .filter(QuotationAttachment.removed_at.is_(None))
            .order_by(QuotationAttachment.sort_order, QuotationAttachment.id)
            .all())


def get_attachment(tenant_id: int, quotation_id: int, attachment_id: int) -> QuotationAttachment:
    a = (QuotationAttachment.query
         .filter_by(id=attachment_id, tenant_id=tenant_id, quotation_id=quotation_id)
         .filter(QuotationAttachment.removed_at.is_(None))
         .first())
    if a is None:
        raise LookupError('Attachment not found')
    return a


def frozen_abs_path(att: QuotationAttachment) -> str | None:
    return pfs.abs_path(att.frozen_path)


def attachable_files(tenant_id: int, project_id: int) -> list[dict]:
    """Project files the user may pick from (images, renders, snapshots, PDFs)."""
    items = [pf for pf in pfs.list_files(tenant_id, project_id) if pfs.is_attachable(pf)]
    return [{
        'id': pf.id,
        'name': pf.name,
        'ext': pf.ext,
        'filename': f'{pf.name}.{pf.ext}',
        'category': pf.category,
        'unit': (pf.window.label if pf.window is not None else None),
        'size_bytes': pf.size_bytes,
        'is_image': pf.is_image,
    } for pf in items]


# ══════════════════════════════════════════════════════════════════════
# CHANGE
# ══════════════════════════════════════════════════════════════════════

def _require_editable(q: Quotation) -> None:
    if not q.is_editable:
        raise ValueError(
            'Attachments can only be changed while the quotation is a draft. '
            'Create a new version to change what a sent quotation contains.'
        )


def _frozen_copy(src_abs: str, tenant_id: int, quotation_id: int, ext: str) -> str:
    rel = os.path.join(FROZEN_DIR, str(tenant_id), str(quotation_id),
                       f'{uuid.uuid4().hex}.{ext}')
    dest = pfs.abs_path(rel)
    if not dest:
        raise ValueError('Invalid storage path')
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    shutil.copyfile(src_abs, dest)
    return rel.replace('\\', '/')


def attach(tenant_id: int, quotation_id: int, project_file_id: int,
           user_id: int | None = None, caption: str | None = None) -> QuotationAttachment:
    q = _quotation(tenant_id, quotation_id)
    _require_editable(q)

    pf = pfs.get_file(tenant_id, q.project_id, project_file_id)
    if pf is None:
        raise LookupError('File not found in this project')
    if not pfs.is_attachable(pf):
        raise ValueError('Only images, renders, 3D snapshots and PDFs can be attached.')

    existing = list_attachments(tenant_id, q.id)
    for a in existing:
        if a.project_file_id == pf.id:
            return a
    if len(existing) >= MAX_ATTACHMENTS:
        raise ValueError(f'A quotation can have at most {MAX_ATTACHMENTS} attachments.')

    src = pfs.file_abs_path(pf)
    if not src or not os.path.isfile(src):
        raise LookupError('The stored file is missing on disk')

    frozen_rel = _frozen_copy(src, tenant_id, q.id, pf.ext)
    next_order = (max((a.sort_order for a in existing), default=-1) + 1)

    att = QuotationAttachment(
        tenant_id=tenant_id,
        quotation_id=q.id,
        quotation_version=q.quotation_version,
        project_file_id=pf.id,
        name=pf.name,
        ext=pf.ext,
        category=pf.category,
        frozen_path=frozen_rel,
        size_bytes=pf.size_bytes or 0,
        mode=AttachMode.EMBED if pf.ext in IMAGE_EXTS else AttachMode.LINK,
        sort_order=next_order,
        caption=(caption or '').strip()[:200] or None,
        added_by=user_id,
    )
    db.session.add(att)
    db.session.commit()
    return att


def remove(tenant_id: int, quotation_id: int, attachment_id: int) -> None:
    q = _quotation(tenant_id, quotation_id)
    _require_editable(q)
    att = get_attachment(tenant_id, q.id, attachment_id)
    att.removed_at = datetime.utcnow()
    db.session.commit()


def set_caption(tenant_id: int, quotation_id: int, attachment_id: int,
                caption: str | None) -> QuotationAttachment:
    q = _quotation(tenant_id, quotation_id)
    _require_editable(q)
    att = get_attachment(tenant_id, q.id, attachment_id)
    att.caption = (caption or '').strip()[:200] or None
    db.session.commit()
    return att


def reorder(tenant_id: int, quotation_id: int, ordered_ids: list[int]) -> None:
    q = _quotation(tenant_id, quotation_id)
    _require_editable(q)
    current = {a.id: a for a in list_attachments(tenant_id, q.id)}
    position = 0
    for raw in ordered_ids:
        try:
            aid = int(raw)
        except (TypeError, ValueError):
            continue
        att = current.pop(aid, None)
        if att is not None:
            att.sort_order = position
            position += 1
    for att in current.values():          # anything not listed keeps its place at the end
        att.sort_order = position
        position += 1
    db.session.commit()


# ══════════════════════════════════════════════════════════════════════
# VERSIONS / HISTORY
# ══════════════════════════════════════════════════════════════════════

def copy_to_new_version(tenant_id: int, old_quotation_id: int, new_quotation: Quotation) -> int:
    """Carry the attachment list forward to a new quotation version.
    The frozen file is reused (no byte copy). Returns the number copied."""
    count = 0
    for a in list_attachments(tenant_id, old_quotation_id):
        db.session.add(QuotationAttachment(
            tenant_id=tenant_id,
            quotation_id=new_quotation.id,
            quotation_version=new_quotation.quotation_version,
            project_file_id=a.project_file_id,
            name=a.name, ext=a.ext, category=a.category,
            frozen_path=a.frozen_path, size_bytes=a.size_bytes,
            mode=a.mode, sort_order=a.sort_order, caption=a.caption,
            added_by=a.added_by,
        ))
        count += 1
    if count:
        db.session.commit()
    return count


def to_dicts(attachments: list[QuotationAttachment]) -> list[dict]:
    """Compact, JSON-safe list (stored on a Proposal revision for traceability)."""
    return [{
        'id': a.id,
        'name': a.name,
        'ext': a.ext,
        'mode': a.mode,
        'caption': a.caption,
        'sort_order': a.sort_order,
        'project_file_id': a.project_file_id,
        'quotation_version': a.quotation_version,
    } for a in attachments]


def copy_all_safe(tenant_id: int, old_quotation_id: int, new_quotation: Quotation) -> int:
    """copy_to_new_version that never breaks the revision flow."""
    try:
        return copy_to_new_version(tenant_id, old_quotation_id, new_quotation)
    except Exception:
        logger.exception('attachment carry-forward failed old=%s new=%s',
                         old_quotation_id, getattr(new_quotation, 'id', None))
        db.session.rollback()
        return 0
