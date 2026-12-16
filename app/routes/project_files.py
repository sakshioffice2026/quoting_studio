"""
app/routes/project_files.py

Project Gallery / Files Manager endpoints.

    GET  /projects/<id>/files                    list (JSON; ?category=&q=)
    POST /projects/<id>/files/upload             upload (Admin / Engineer)
    GET  /projects/<id>/files/<fid>/download     original file, as attachment
    GET  /projects/<id>/files/<fid>/raw          inline (images / PDF)
    GET  /projects/<id>/files/<fid>/model.glb    web-3D mesh for the 3D page
    POST /projects/<id>/files/<fid>/delete       soft delete (Admin / Engineer)

3D files linked to a unit open in the existing 3D page
(model3d.view: /projects/<id>/windows/<wid>/3d).

Admin and Engineer: full access. Sales: read; upload images, visuals and PDFs;
delete their own uploads. Installer: read only, projects with an installation.
"""
import base64
import mimetypes

from flask import (Blueprint, abort, current_app, jsonify, render_template,
                   request, send_file, url_for)
from flask_login import current_user, login_required

from ..models import FileCategory, Project, UserRole, Window
from ..models.installation import Installation
from ..models.order import Order
from ..services import project_file_service as pfs

project_files_bp = Blueprint('project_files', __name__)


# ------------------------------------------------------------------ #
#  Helpers
# ------------------------------------------------------------------ #
_SALES_ROLES = (UserRole.SALES, UserRole.MEMBER)
_SALES_CATEGORIES = (FileCategory.IMAGE, FileCategory.VISUAL, FileCategory.DOCUMENT)
_INSTALLER_CATEGORIES = (FileCategory.IMAGE, FileCategory.VISUAL,
                         FileCategory.DOCUMENT, FileCategory.DRAWING)


def _is_full_access() -> bool:
    return current_user.is_admin or current_user.role == UserRole.ENGINEER


def _is_sales() -> bool:
    return current_user.role in _SALES_ROLES


def _has_installation(project_id: int) -> bool:
    return (Installation.query
            .join(Order, Installation.order_id == Order.id)
            .filter(Installation.tenant_id == current_user.tenant_id,
                    Order.project_id == project_id)
            .first()) is not None


def _own_project(project_id: int) -> Project:
    project = Project.query.filter_by(
        id=project_id, tenant_id=current_user.tenant_id).first()
    if project is None:
        abort(404)
    if _is_full_access() or _is_sales():
        return project
    if current_user.role == UserRole.INSTALLER and _has_installation(project_id):
        return project
    abort(403)


def _can_read(pf) -> bool:
    if current_user.role == UserRole.INSTALLER:
        return pf.category in _INSTALLER_CATEGORIES
    return True


def _own_file(project_id: int, file_id: int):
    _own_project(project_id)
    pf = pfs.get_file(current_user.tenant_id, project_id, file_id)
    if pf is None or not _can_read(pf):
        abort(404)
    return pf


def _can_write() -> bool:
    return _is_full_access() or _is_sales()


def _can_upload(filename: str) -> bool:
    if _is_full_access():
        return True
    _, ext = pfs.split_name(filename)
    return pfs.category_for(ext) in _SALES_CATEGORIES


def _can_delete(pf) -> bool:
    if _is_full_access():
        return True
    return (_is_sales() and pf.created_by == current_user.id
            and pf.category in _SALES_CATEGORIES)


def _deny_write():
    return jsonify({'error': 'You do not have permission to change project files.'}), 403


def _file_dict(pf) -> dict:
    pid, fid = pf.project_id, pf.id
    view_url = None
    if pf.is_viewable_3d:
        if pf.window_id:
            view_url = url_for('model3d.view', project_id=pid, window_id=pf.window_id, file=fid)
        else:
            view_url = url_for('project_files.viewer', project_id=pid, file_id=fid)
    return {
        'id': fid,
        'name': pf.name,
        'ext': pf.ext,
        'filename': f'{pf.name}.{pf.ext}',
        'category': pf.category,
        'size_bytes': pf.size_bytes,
        'source': pf.source,
        'source_file_id': pf.source_file_id,
        'attachable': pfs.is_attachable(pf),
        'category_label': FileCategory.LABELS.get(pf.category, pf.category),
        'unit': (pf.window.label if pf.window is not None else None),
        'window_id': pf.window_id,
        'created_at': pf.created_at.strftime('%d %b %Y, %H:%M') if pf.created_at else '',
        'download_url': url_for('project_files.download', project_id=pid, file_id=fid),
        'raw_url': (url_for('project_files.raw', project_id=pid, file_id=fid)
                    if pf.is_image or pf.ext == 'pdf' else None),
        'view_url': view_url,
        'delete_url': url_for('project_files.delete', project_id=pid, file_id=fid),
    }


# ------------------------------------------------------------------ #
#  List
# ------------------------------------------------------------------ #
@project_files_bp.route('/projects/<int:project_id>/files')
@login_required
def list_files(project_id):
    _own_project(project_id)
    category = request.args.get('category') or None
    q = (request.args.get('q') or '').strip() or None
    items = pfs.list_files(current_user.tenant_id, project_id, category=category, q=q)
    items = [pf for pf in items if _can_read(pf)]
    return jsonify({
        'can_write': _can_write(),
        'categories': FileCategory.LABELS,
        'files': [_file_dict(pf) for pf in items],
    })


# ------------------------------------------------------------------ #
#  Upload
# ------------------------------------------------------------------ #
@project_files_bp.route('/projects/<int:project_id>/files/upload', methods=['POST'])
@login_required
def upload(project_id):
    if not _can_write():
        return _deny_write()
    _own_project(project_id)

    window_id = request.form.get('window_id', type=int)
    if window_id:
        owns = Window.query.filter_by(
            id=window_id, project_id=project_id,
            tenant_id=current_user.tenant_id).first()
        if owns is None:
            return jsonify({'error': 'Unit not found in this project.'}), 404

    saved, errors = [], []
    for f in request.files.getlist('files'):
        try:
            if not _can_upload(f.filename):
                raise pfs.ProjectFileError('Your role can upload only images and PDFs.')
            pf = pfs.save_upload(
                tenant_id=current_user.tenant_id, project_id=project_id,
                file_storage=f, window_id=window_id or None,
                user_id=current_user.id)
            saved.append(_file_dict(pf))
        except pfs.ProjectFileError as exc:
            errors.append(f'{f.filename}: {exc}')
        except Exception:
            current_app.logger.exception('upload failed: %s', f.filename)
            errors.append(f'{f.filename}: upload failed')

    status = 200 if saved else 400
    return jsonify({'saved': saved, 'errors': errors}), status

# ------------------------------------------------------------------ #
#  3D snapshot  (PNG captured from the 3D viewer canvas)
# ------------------------------------------------------------------ #
MAX_SNAPSHOT_BYTES = 8 * 1024 * 1024
PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'


@project_files_bp.route('/projects/<int:project_id>/files/snapshot', methods=['POST'])
@login_required
def snapshot(project_id):
    if not (current_user.is_admin
            or current_user.role in (UserRole.ENGINEER, UserRole.SALES, UserRole.MEMBER)):
        return _deny_write()
    _own_project(project_id)

    payload = request.get_json(silent=True) or {}
    view = (str(payload.get('view') or 'view')).strip()[:30] or 'view'

    window = None
    window_id = payload.get('window_id')
    if window_id:
        window = Window.query.filter_by(
            id=window_id, project_id=project_id,
            tenant_id=current_user.tenant_id).first()
        if window is None:
            return jsonify({'error': 'Unit not found in this project.'}), 404

    source_file_id = None
    if payload.get('source_file_id'):
        src = pfs.get_file(current_user.tenant_id, project_id, payload['source_file_id'])
        if src is None:
            return jsonify({'error': 'Source model file not found.'}), 404
        source_file_id = src.id

    b64 = payload.get('image') or ''
    if ',' in b64:
        b64 = b64.split(',', 1)[1]
    try:
        raw = base64.b64decode(b64)
    except Exception:
        return jsonify({'error': 'Invalid image data.'}), 400
    if not raw.startswith(PNG_SIGNATURE):
        return jsonify({'error': 'Snapshot must be a PNG image.'}), 400
    if len(raw) > MAX_SNAPSHOT_BYTES:
        return jsonify({'error': 'Snapshot is too large.'}), 413

    label = (window.label if window is not None and window.label else
             (f'Unit {window.id}' if window is not None else 'Project'))
    pf = pfs.save_generated(
        tenant_id=current_user.tenant_id, project_id=project_id,
        window_id=window.id if window is not None else None,
        data=raw, filename='snapshot.png', user_id=current_user.id,
        category=FileCategory.VISUAL, source='snapshot',
        source_file_id=source_file_id, name=f'3D snapshot {label} - {view}',
    )
    if pf is None:
        return jsonify({'error': 'Could not save the snapshot.'}), 500
    return jsonify({'saved': _file_dict(pf)})
# ------------------------------------------------------------------ #
#  Web-3D mesh (.glb) of a stored STEP / FCStd — used by the 3D page
# ------------------------------------------------------------------ #
@project_files_bp.route('/projects/<int:project_id>/files/<int:file_id>/model.glb')
@login_required
def model_glb(project_id, file_id):
    pf = _own_file(project_id, file_id)
    if not pf.is_viewable_3d:
        abort(404)
    try:
        path = pfs.ensure_preview(pf)
    except pfs.ProjectFileError as exc:
        return jsonify({'error': str(exc)}), 422
    return send_file(path, mimetype='model/gltf-binary', max_age=0)


@project_files_bp.route('/projects/<int:project_id>/files/<int:file_id>/viewer')
@login_required
def viewer(project_id, file_id):
    project = _own_project(project_id)
    pf = _own_file(project_id, file_id)
    if not pf.is_viewable_3d:
        abort(404)
    return render_template(
        'projects/file_viewer.html',
        project=project,
        f=_file_dict(pf),
        preview_url=url_for('project_files.model_glb',
                            project_id=project_id, file_id=file_id))

# ------------------------------------------------------------------ #
#  Download / inline
# ------------------------------------------------------------------ #
def _send(pf, *, attachment: bool):
    full = pfs.file_abs_path(pf)
    if not full:
        abort(404)
    mime = mimetypes.guess_type(f'x.{pf.ext}')[0] or 'application/octet-stream'
    try:
        return send_file(full, mimetype=mime, as_attachment=attachment,
                         download_name=f'{pf.name}.{pf.ext}')
    except FileNotFoundError:
        abort(404)


@project_files_bp.route('/projects/<int:project_id>/files/<int:file_id>/download')
@login_required
def download(project_id, file_id):
    return _send(_own_file(project_id, file_id), attachment=True)


@project_files_bp.route('/projects/<int:project_id>/files/<int:file_id>/raw')
@login_required
def raw(project_id, file_id):
    pf = _own_file(project_id, file_id)
    if not (pf.is_image or pf.ext == 'pdf'):
        abort(404)
    return _send(pf, attachment=False)


# ------------------------------------------------------------------ #
#  Delete
# ------------------------------------------------------------------ #
@project_files_bp.route('/projects/<int:project_id>/files/<int:file_id>/delete', methods=['POST'])
@login_required
def delete(project_id, file_id):
    pf = _own_file(project_id, file_id)
    if not _can_delete(pf):
        return _deny_write()
    pfs.soft_delete(pf)
    return jsonify({'ok': True})