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

Read access follows the 'projects' section (app/access.py). Writing is limited
to Admin and Engineer / Designer.
"""
import mimetypes

from flask import (Blueprint, abort, current_app, jsonify, render_template,
                   request, send_file, url_for)
from flask_login import current_user, login_required

from ..models import FileCategory, Project, UserRole, Window
from ..services import project_file_service as pfs

project_files_bp = Blueprint('project_files', __name__)


# ------------------------------------------------------------------ #
#  Helpers
# ------------------------------------------------------------------ #
def _own_project(project_id: int) -> Project:
    project = Project.query.filter_by(
        id=project_id, tenant_id=current_user.tenant_id).first()
    if project is None:
        abort(404)
    return project


def _own_file(project_id: int, file_id: int):
    _own_project(project_id)
    pf = pfs.get_file(current_user.tenant_id, project_id, file_id)
    if pf is None:
        abort(404)
    return pf


def _can_write() -> bool:
    return current_user.is_admin or current_user.role == UserRole.ENGINEER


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
    if not _can_write():
        return _deny_write()
    pf = _own_file(project_id, file_id)
    pfs.soft_delete(pf)
    return jsonify({'ok': True})
