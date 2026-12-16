"""
app/services/cad/web_preview_service.py

Converts stored CAD files into a web-viewable .glb mesh for the existing
3D page (model3d.html). Every solid keeps its name, so the page can list
each one as a layer (FCStd: the FreeCAD object label, e.g. F_head, M_mull1).

    STEP   -> cadquery (OpenCASCADE) child process -> tessellate -> trimesh -> .glb
    FCStd  -> freecadcmd child process             -> tessellate -> trimesh -> .glb
    STL    -> trimesh -> .glb
    GLB    -> copied as-is

Both CAD paths run in a child process with a timeout, so a crash or hang
there can never take the web worker down.

    build_glb(src_path, ext, out_path)
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile

logger = logging.getLogger(__name__)

PREVIEW_TIMEOUT_SECONDS = 180
LINEAR_TOLERANCE_MM = 0.2
ANGULAR_TOLERANCE_RAD = 0.3


class PreviewError(Exception):
    """Preview conversion failed (missing tool, timeout, bad file, empty mesh)."""


# ══════════════════════════════════════════════════════════════════════
# CHILD-PROCESS SCRIPTS
# ══════════════════════════════════════════════════════════════════════

_STEP_RUNNER = r'''
import json, sys
import cadquery as cq

src, out, lin, ang = sys.argv[1], sys.argv[2], float(sys.argv[3]), float(sys.argv[4])

wp = cq.importers.importStep(src)
parts = []
idx = 0
for shape in wp.vals():
    solids = list(shape.Solids()) or [shape]
    for solid in solids:
        verts, tris = solid.tessellate(lin, ang)
        if not verts or not tris:
            continue
        idx += 1
        parts.append({
            "name": "part_%d" % idx,
            "v": [[v.x, v.y, v.z] for v in verts],
            "f": [list(t) for t in tris],
        })

with open(out, "w") as fh:
    json.dump({"parts": parts}, fh)
print("PREVIEW_DONE")
'''

_FCSTD_RUNNER = r'''
import json, os
import FreeCAD

src = os.environ["QS_IN"]
out = os.environ["QS_OUT"]
lin = float(os.environ.get("QS_LIN", "0.2"))

doc = FreeCAD.openDocument(src)
parts = []
hidden = []
for obj in doc.Objects:
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull():
        continue
    if not shape.Solids:
        continue
    try:
        verts, tris = shape.tessellate(lin)
    except Exception:
        continue
    if not verts or not tris:
        continue
    item = {
        "name": obj.Label or obj.Name,
        "v": [[v.x, v.y, v.z] for v in verts],
        "f": [list(t) for t in tris],
    }
    if getattr(obj, "Visibility", True) is False:
        hidden.append(item)
    else:
        parts.append(item)
if not parts:
    parts = hidden

with open(out, "w") as fh:
    json.dump({"parts": parts}, fh)
print("PREVIEW_DONE")
'''


# ══════════════════════════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════════════════════════

def _run(cmd: list[str], timeout: int, env: dict | None = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True,
                              timeout=timeout, env=env)
    except subprocess.TimeoutExpired as exc:
        raise PreviewError(f"Preview conversion timed out after {timeout}s") from exc


def _clean_name(raw: str, fallback: str) -> str:
    name = re.sub(r"[^A-Za-z0-9_.\-]+", "_", raw or "").strip("_")
    return name or fallback


def _parts_to_glb(parts_json_path: str, out_path: str, z_up: bool = True) -> None:
    import numpy as np
    import trimesh

    with open(parts_json_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)

    scene = trimesh.Scene()
    used: dict[str, int] = {}
    count = 0
    for i, part in enumerate(data.get("parts", [])):
        v = np.asarray(part["v"], dtype=float)
        f = np.asarray(part["f"], dtype=int)
        if len(v) == 0 or len(f) == 0:
            continue

        base = _clean_name(part.get("name", ""), f"part_{i + 1}")
        n = used.get(base, 0)
        used[base] = n + 1
        name = base if n == 0 else f"{base}_{n + 1}"

        mesh = trimesh.Trimesh(vertices=v, faces=f, process=False)
        mesh.visual.face_colors = [150, 150, 156, 255]
        scene.add_geometry(mesh, node_name=name, geom_name=name)
        count += 1

    if count == 0:
        raise PreviewError("No solid geometry found in file")

    if z_up:
        # CAD files are Z-up; glTF / Three.js are Y-up.
        rot = trimesh.transformations.rotation_matrix(-np.pi / 2, [1, 0, 0])
        scene.apply_transform(rot)

    glb = scene.export(file_type="glb")
    with open(out_path, "wb") as fh:
        fh.write(glb)


# ══════════════════════════════════════════════════════════════════════
# CONVERTERS
# ══════════════════════════════════════════════════════════════════════

def _step_to_glb(src_path: str, out_path: str, timeout: int) -> None:
    tmp = tempfile.mkdtemp(prefix="qs_prev_")
    try:
        runner = os.path.join(tmp, "runner.py")
        parts = os.path.join(tmp, "parts.json")
        with open(runner, "w", encoding="utf-8") as fh:
            fh.write(_STEP_RUNNER)

        proc = _run([sys.executable, runner, src_path, parts,
                     str(LINEAR_TOLERANCE_MM), str(ANGULAR_TOLERANCE_RAD)], timeout)
        if "PREVIEW_DONE" not in (proc.stdout or "") or not os.path.exists(parts):
            tail = (proc.stderr or proc.stdout or "")[-1500:]
            raise PreviewError(f"STEP conversion failed: {tail}")

        _parts_to_glb(parts, out_path, z_up=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _fcstd_to_glb(src_path: str, out_path: str, timeout: int) -> None:
    from .model3d_freecad import _find_freecad

    freecad = _find_freecad()
    if not freecad:
        raise PreviewError(
            "FreeCAD not found — install FreeCAD or set the FREECAD_CMD environment variable.")

    tmp = tempfile.mkdtemp(prefix="qs_prev_")
    try:
        script = os.path.join(tmp, "fc_preview.py")
        parts = os.path.join(tmp, "parts.json")
        with open(script, "w", encoding="utf-8") as fh:
            fh.write("# -*- coding: utf-8 -*-\n")
            fh.write(_FCSTD_RUNNER)

        env = os.environ.copy()
        env["LIBGL_ALWAYS_SOFTWARE"] = "1"
        env["QS_IN"] = src_path
        env["QS_OUT"] = parts
        env["QS_LIN"] = str(LINEAR_TOLERANCE_MM)

        proc = _run([freecad, script], timeout, env=env)
        if "PREVIEW_DONE" not in (proc.stdout or "") or not os.path.exists(parts):
            tail = ((proc.stdout or "") + (proc.stderr or ""))[-1500:]
            raise PreviewError(f"FCStd conversion failed: {tail}")

        _parts_to_glb(parts, out_path, z_up=True)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _stl_to_glb(src_path: str, out_path: str) -> None:
    import trimesh

    mesh = trimesh.load(src_path, file_type="stl", force="mesh")
    if mesh is None or len(mesh.faces) == 0:
        raise PreviewError("STL file contains no geometry")
    glb = mesh.export(file_type="glb")
    with open(out_path, "wb") as fh:
        fh.write(glb)


# ══════════════════════════════════════════════════════════════════════
# PUBLIC ENTRY
# ══════════════════════════════════════════════════════════════════════

def build_glb(src_path: str, ext: str, out_path: str,
              timeout: int = PREVIEW_TIMEOUT_SECONDS) -> None:
    """Write a web-viewable .glb for src_path to out_path.
    Raises PreviewError on any failure. The original file is never modified."""
    ext = (ext or "").lower().lstrip(".")
    if not os.path.exists(src_path):
        raise PreviewError("Source file not found")

    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    if ext in ("step", "stp"):
        _step_to_glb(src_path, out_path, timeout)
    elif ext == "fcstd":
        _fcstd_to_glb(src_path, out_path, timeout)
    elif ext == "stl":
        _stl_to_glb(src_path, out_path)
    elif ext == "glb":
        if os.path.abspath(src_path) != os.path.abspath(out_path):
            shutil.copyfile(src_path, out_path)
    else:
        raise PreviewError(f"No 3D preview for .{ext} files")

    if not os.path.exists(out_path) or os.path.getsize(out_path) < 100:
        raise PreviewError("Preview file was not produced")

    logger.info("web preview built: %s -> %s (%d bytes)",
                src_path, out_path, os.path.getsize(out_path))
