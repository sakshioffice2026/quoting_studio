"""
app/services/project_file_service.py

Storage + lookup for project files (images, STEP, FCStd, DXF, PDF ...).

Files live under  <UPLOAD_FOLDER>/projects/<tenant_id>/<project_id>/<uuid>.<ext>
and are tracked in the project_files table. storage_path / preview_path are
stored RELATIVE to UPLOAD_FOLDER, so the upload folder can be moved freely.

A cached .glb preview for 3D/CAD files sits next to the original.
"""
from __future__ import annotations

import logging
import os
import uuid
from datetime import datetime

from flask import current_app
from werkzeug.utils import secure_filename

from ..extensions import db
from ..models import ProjectFile, FileCategory, FileSource, PreviewStatus

logger = logging.getLogger(__name__)

UPLOAD_EXTENSIONS = {
    'png', 'jpg', 'jpeg', 'webp',
    'step', 'stp', 'fcstd', 'glb', 'stl',
    'dxf', 'dwg', 'pdf',
}
MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB per file

PREVIEW_EXTS = ('step', 'stp', 'fcstd', 'glb', 'stl')



class ProjectFileError(Exception):
    """Invalid file, extension or request."""


# ══════════════════════════════════════════════════════════════════════
# PATHS
# ══════════════════════════════════════════════════════════════════════

def _root() -> str:
    return current_app.config['UPLOAD_FOLDER']


def _rel_dir(tenant_id: int, project_id: int) -> str:
    return os.path.join('projects', str(tenant_id), str(project_id))


def abs_path(rel_path: str | None) -> str | None:
    """Resolve a stored relative path to an absolute one, refusing anything
    that escapes the upload folder."""
    if not rel_path:
        return None
    root = os.path.abspath(_root())
    full = os.path.abspath(os.path.join(root, rel_path))
    if os.path.commonpath([root, full]) != root:
        return None
    return full


def file_abs_path(pf: ProjectFile) -> str | None:
    return abs_path(pf.storage_path)


def preview_abs_path(pf: ProjectFile) -> str | None:
    return abs_path(pf.preview_path)


def split_name(filename: str) -> tuple[str, str]:
    """('door-1.STEP') -> ('door-1', 'step')"""
    safe = secure_filename(filename or '')
    if '.' not in safe:
        raise ProjectFileError('File has no extension')
    base, ext = safe.rsplit('.', 1)
    return (base or 'file'), ext.lower()


def category_for(ext: str) -> str:
    cat = FileCategory.BY_EXT.get(ext.lower())
    if not cat:
        raise ProjectFileError(f'.{ext} files are not supported')
    return cat


# ══════════════════════════════════════════════════════════════════════
# SAVE
# ══════════════════════════════════════════════════════════════════════

def save_bytes(*, tenant_id: int, project_id: int, data: bytes, name: str, ext: str,
               window_id: int | None = None, source: str = FileSource.GENERATED,
               user_id: int | None = None, replace_generated: bool = True,
               category: str | None = None,
               source_file_id: int | None = None) -> ProjectFile:
    """Write data to the project file store and record it.

    For generated files, an existing generated file of the same project /
    unit / name / extension is overwritten in place (preview reset), so
    re-exporting never piles up duplicates."""
    ext = ext.lower().lstrip('.')
    if ext not in UPLOAD_EXTENSIONS:
        raise ProjectFileError(f'.{ext} files are not supported')
    if not data:
        raise ProjectFileError('File is empty')
    if len(data) > MAX_UPLOAD_BYTES:
        raise ProjectFileError('File is larger than 50 MB')

    category = category if category in FileCategory.ALL else category_for(ext)
    name = (name or 'file')[:200]

    pf = None
    if replace_generated and source == FileSource.GENERATED:
        pf = (ProjectFile.query
              .filter_by(tenant_id=tenant_id, project_id=project_id,
                         window_id=window_id, name=name, ext=ext,
                         source=FileSource.GENERATED)
              .filter(ProjectFile.deleted_at.is_(None))
              .first())

    if pf is not None:
        full = file_abs_path(pf)
        _remove(preview_abs_path(pf))
        if not full:
            raise ProjectFileError('Stored path is invalid')
    else:
        rel = os.path.join(_rel_dir(tenant_id, project_id), f'{uuid.uuid4().hex}.{ext}')
        full = abs_path(rel)
        pf = ProjectFile(
            tenant_id=tenant_id, project_id=project_id, window_id=window_id,
            category=category, ext=ext, name=name, storage_path=rel,
            source=source, created_by=user_id, source_file_id=source_file_id,
        )
        db.session.add(pf)

    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, 'wb') as fh:
        fh.write(data)

    pf.size_bytes = len(data)
    pf.created_at = datetime.utcnow()
    pf.preview_path = None
    pf.preview_status = PreviewStatus.NONE
    pf.deleted_at = None
    db.session.commit()
    return pf


def save_upload(*, tenant_id: int, project_id: int, file_storage,
                window_id: int | None = None, user_id: int | None = None) -> ProjectFile:
    """Save a werkzeug FileStorage uploaded by a user."""
    if file_storage is None or not file_storage.filename:
        raise ProjectFileError('No file selected')
    name, ext = split_name(file_storage.filename)
    data = file_storage.read(MAX_UPLOAD_BYTES + 1)
    return save_bytes(
        tenant_id=tenant_id, project_id=project_id, data=data, name=name, ext=ext,
        window_id=window_id, source=FileSource.UPLOADED, user_id=user_id,
        replace_generated=False,
    )


def save_generated(*, tenant_id: int, project_id: int, window_id: int | None,
                   data: bytes, filename: str, user_id: int | None = None,
                   category: str | None = None, source: str = FileSource.GENERATED,
                   source_file_id: int | None = None,
                   name: str | None = None) -> ProjectFile | None:
    """Best-effort save of a generated file (STEP/FCStd/GLB/STL/DXF, renders,
    snapshots ...). Never raises: a storage problem must not break the
    user's download."""
    try:
        base, ext = split_name(filename)
        return save_bytes(
            tenant_id=tenant_id, project_id=project_id, data=data,
            name=name or base, ext=ext, window_id=window_id,
            source=source, user_id=user_id,
            category=category, source_file_id=source_file_id,
        )
    except Exception:
        logger.exception('save_generated failed: %s', filename)
        db.session.rollback()
        return None

def register_render(*, tenant_id: int, project_id: int, window_id: int,
                    window_label: str | None, vis_id: int, rel_path: str,
                    user_id: int | None = None) -> ProjectFile | None:
    """Copy a visualiser / Bring-to-Life render into the project hub as a
    Visual. The copy is independent of the render cache. Never raises."""
    try:
        src = abs_path(rel_path)
        if not src or not os.path.isfile(src):
            return None
        ext = rel_path.rsplit('.', 1)[-1].lower()
        if ext not in ('png', 'jpg', 'jpeg', 'webp'):
            return None
        with open(src, 'rb') as fh:
            data = fh.read()
        label = window_label or f'Unit {window_id}'
        return save_bytes(
            tenant_id=tenant_id, project_id=project_id, data=data,
            name=f'Render {label} #{vis_id}', ext=ext, window_id=window_id,
            source=FileSource.GENERATED, user_id=user_id,
            category=FileCategory.VISUAL, replace_generated=False,
        )
    except Exception:
        logger.exception('register_render failed: window=%s vis=%s', window_id, vis_id)
        db.session.rollback()
        return None
# ══════════════════════════════════════════════════════════════════════
# QUERY
# ══════════════════════════════════════════════════════════════════════

def list_files(tenant_id: int, project_id: int, category: str | None = None,
               q: str | None = None) -> list[ProjectFile]:
    query = (ProjectFile.query
             .filter_by(tenant_id=tenant_id, project_id=project_id)
             .filter(ProjectFile.deleted_at.is_(None)))
    if category in FileCategory.ALL:
        query = query.filter(ProjectFile.category == category)
    if q:
        like = f'%{q.strip()}%'
        query = query.filter(ProjectFile.name.like(like))
    return query.order_by(ProjectFile.created_at.desc()).all()


def get_file(tenant_id: int, project_id: int, file_id: int) -> ProjectFile | None:
    return (ProjectFile.query
            .filter_by(id=file_id, tenant_id=tenant_id, project_id=project_id)
            .filter(ProjectFile.deleted_at.is_(None))
            .first())



def is_attachable(pf: ProjectFile) -> bool:
    """Customer-safe files only: images, renders, snapshots and PDFs.
    CAD exports and DXF/DWG are never attachable to a quotation."""
    return (pf.category in FileCategory.ATTACHABLE
            and pf.ext in ('png', 'jpg', 'jpeg', 'webp', 'pdf'))
# ══════════════════════════════════════════════════════════════════════
# PREVIEW
# ══════════════════════════════════════════════════════════════════════

def ensure_preview(pf: ProjectFile) -> str:
    """Return the absolute path of the cached .glb preview, building it first
    if needed. Raises ProjectFileError when no preview can be produced."""
    from .cad.web_preview_service import build_glb, PreviewError

    if pf.ext not in PREVIEW_EXTS:
        raise ProjectFileError(f'No 3D preview for .{pf.ext} files')

    src = file_abs_path(pf)
    if not src or not os.path.exists(src):
        raise ProjectFileError('Stored file is missing')

    # Original already is a GLB: serve it directly.
    if pf.ext == 'glb':
        if pf.preview_status != PreviewStatus.READY:
            pf.preview_path = pf.storage_path
            pf.preview_status = PreviewStatus.READY
            db.session.commit()
        return src

    cached = preview_abs_path(pf)
    if pf.preview_status == PreviewStatus.READY and cached and os.path.exists(cached):
        return cached

    rel_out = os.path.splitext(pf.storage_path)[0] + '.preview.glb'
    out = abs_path(rel_out)

    pf.preview_status = PreviewStatus.PENDING
    db.session.commit()
    try:
        build_glb(src, pf.ext, out)
    except PreviewError as exc:
        pf.preview_status = PreviewStatus.FAILED
        db.session.commit()
        raise ProjectFileError(str(exc)) from exc
    except Exception as exc:
        logger.exception('preview build failed for file %s', pf.id)
        pf.preview_status = PreviewStatus.FAILED
        db.session.commit()
        raise ProjectFileError('Preview conversion failed') from exc

    pf.preview_path = rel_out
    pf.preview_status = PreviewStatus.READY
    db.session.commit()
    return out


# ══════════════════════════════════════════════════════════════════════
# DELETE
# ══════════════════════════════════════════════════════════════════════

def _remove(path: str | None) -> None:
    if path and os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            logger.warning('could not remove %s', path)


def soft_delete(pf: ProjectFile) -> None:
    """Hide the file from the project. Bytes stay on disk (recoverable)."""
    pf.deleted_at = datetime.utcnow()
    db.session.commit()
