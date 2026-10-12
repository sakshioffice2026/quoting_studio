"""
Bridge between the Flask app and the standalone `step_generator` package.

The generator needs cadquery (OpenCASCADE) and is heavy, so it is run in a
child process with a timeout. A crash or hang there can never take the web
server down, and cadquery is never imported into the app process.

    data, filename = generate_step(window)

Layout-driven build (rectangular windows and doors, N panes):
    The pane layout (design_json.panes[] and door.dtype) is turned into
    openings and dividing members here (grid dividers and T-splits). The result
    is written to a temp JSON file and built by an embedded runner script that
    imports the existing, unchanged `step_generator` modules.

    Window without panes -> original fixed window module (width/height only).
    Door without panes   -> one full pane (single door, or double door split
                            at the hinge).
"""
from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from flask import current_app

logger = logging.getLogger(__name__)

STEP_TIMEOUT_SECONDS = 240
LAYOUT_VERSION = 1

TOL_MM = 0.5              # coordinates closer than this are the same line
AREA_TOLERANCE = 0.005    # allowed relative error between pane area and frame area
HINGE_X_FRACTION = 0.5    # centre line of a double door


class StepGeneratorError(Exception):
    """Generation failed (build, validation, timeout or missing package)."""


class StepUnsupportedError(StepGeneratorError):
    """This unit type is not covered by the step generator yet."""


def _project_root() -> Path:
    # current_app.root_path is <project>/app
    return Path(current_app.root_path).parent


def _design(window) -> dict:
    raw = getattr(window, "design_json", None)
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        value = json.loads(raw)
        return value if isinstance(value, dict) else {}
    except (TypeError, ValueError):
        return {}


def _positive(value, fallback: float) -> float:
    try:
        number = float(value)
        if number > 0:
            return number
    except (TypeError, ValueError):
        pass
    return float(fallback)


def _safe(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value or "").strip("_")[:30] or "unit"


DOOR_TYPES = ("single", "double", "sl", "sr", "full", "fan")


def _door_dict(design: dict) -> dict:
    door = design.get("door") or {}
    return door if isinstance(door, dict) else {}


def _door_type(design: dict) -> str:
    return str(_door_dict(design).get("dtype") or "single").lower()


def _door_mm(design: dict, key: str) -> float:
    number = _number(_door_dict(design).get(key))
    return number if number and number > 0 else 0.0


def _is_double(design: dict) -> bool:
    """Two leaves with a hinge member between them."""
    door = _door_dict(design)
    leaves = _number(door.get("leafCount"))
    leaves = int(leaves) if leaves else 0
    if leaves == 2:
        return True
    return _door_type(design) == "double" and leaves <= 2


def resolve_kind(window) -> tuple[str, float, float]:
    """Returns (kind, width_mm, height_mm) where kind is 'window' or 'door'."""
    design = _design(window)
    width = _positive(design.get("width"), window.width_mm or 1200)
    height = _positive(design.get("height"), window.height_mm or 1400)

    unit_type = str(design.get("unitType") or "window").lower()
    if unit_type == "door":
        if _door_type(design) not in DOOR_TYPES:
            raise StepUnsupportedError(
                f"Door type '{_door_type(design)}' is not supported by the STEP generator."
            )
        return "door", width, height

    return "window", width, height


# --------------------------------------------------------------------------- #
# Layout: panes -> openings + dividing members (mm, origin bottom-left)
# --------------------------------------------------------------------------- #
def _number(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN
        return None
    return number


def _design_panes(design: dict) -> list:
    raw = design.get("panes") or design.get("cells") or []
    return [p for p in raw if isinstance(p, dict)]


def _legacy_panes(window) -> list:
    """Fallback: Pane rows (only used when design_json holds no panes)."""
    try:
        rows = window.panes.all()
    except Exception:
        return []
    return [
        {
            "id": getattr(row, "cell_key", None),
            "x": getattr(row, "x_norm", None),
            "y": getattr(row, "y_norm", None),
            "w": getattr(row, "w_norm", None),
            "h": getattr(row, "h_norm", None),
            "opener": getattr(row, "opener_type", "Fixed"),
            "infill": getattr(row, "infill", "glass"),
        }
        for row in rows
    ]


def _read_rects(raw_panes: list, width: float, height: float) -> list:
    """Pane dicts (normalised, y from top) -> rectangles in mm (y from bottom)."""
    rects = []
    for index, item in enumerate(raw_panes):
        pid = str(item.get("id", item.get("cellKey", f"p{index + 1}")) or f"p{index + 1}")
        x = _number(item.get("x"))
        y = _number(item.get("y"))
        w = _number(item.get("w"))
        h = _number(item.get("h"))
        if x is None or y is None or w is None or h is None:
            raise ValueError(f"pane '{pid}' has missing or non-numeric x/y/w/h")
        if w <= 0 or h <= 0:
            raise ValueError(f"pane '{pid}' has zero or negative size")
        if x < -1e-6 or y < -1e-6 or x + w > 1.0001 or y + h > 1.0001:
            raise ValueError(f"pane '{pid}' is outside the frame")

        rects.append({
            "id": pid,
            "x0": x * width,
            "x1": (x + w) * width,
            "y0": height - (y + h) * height,
            "y1": height - y * height,
            "opener": str(item.get("opening", item.get("opener", "Fixed")) or "Fixed"),
            "infill": str(item.get("infill", "glass") or "glass"),
        })
    return rects


def _snap_map(values, lo, hi):
    """Map every value to a cluster representative; ends snap to lo / hi."""
    clusters = []
    for v in sorted(set(values)):
        if clusters and v - clusters[-1][-1] <= TOL_MM:
            clusters[-1].append(v)
        else:
            clusters.append([v])
    mapping = {}
    for cluster in clusters:
        mean = sum(cluster) / len(cluster)
        if abs(mean - lo) <= TOL_MM:
            mean = lo
        elif abs(mean - hi) <= TOL_MM:
            mean = hi
        for v in cluster:
            mapping[v] = mean
    return mapping


def _snap_rects(rects: list, width: float, height: float) -> None:
    xmap = _snap_map([r[k] for r in rects for k in ("x0", "x1")], 0.0, width)
    ymap = _snap_map([r[k] for r in rects for k in ("y0", "y1")], 0.0, height)
    for r in rects:
        r["x0"], r["x1"] = xmap[r["x0"]], xmap[r["x1"]]
        r["y0"], r["y1"] = ymap[r["y0"]], ymap[r["y1"]]
        if r["x1"] - r["x0"] <= TOL_MM or r["y1"] - r["y0"] <= TOL_MM:
            raise ValueError(f"pane '{r['id']}' collapses after snapping")


def _hinge_line(rects: list, hinge_x: float) -> float:
    """Reuse an existing vertical pane edge when one lies next to the hinge line."""
    best = hinge_x
    gap = 3.0
    for r in rects:
        for x in (r["x0"], r["x1"]):
            if abs(x - hinge_x) < gap:
                best, gap = x, abs(x - hinge_x)
    return best


def _split_at_centre(rects: list, centre: float, fan_y=None) -> list:
    """Double door: panes crossing the hinge line are split into two panes.

    Panes of the fanlight band (fan_y = height of the fanlight divider, mm from
    the bottom) are left whole: the hinge stops at the fanlight divider.
    """
    result = []
    for r in rects:
        in_fanlight = fan_y is not None and r["y0"] >= fan_y - TOL_MM
        if (not in_fanlight and r["x0"] < centre - TOL_MM and r["x1"] > centre + TOL_MM):
            left, right = dict(r), dict(r)
            left["id"], left["x1"] = f"{r['id']}_L", centre
            right["id"], right["x0"] = f"{r['id']}_R", centre
            result += [left, right]
        else:
            result.append(r)
    return result


def _check_tiling(rects: list, width: float, height: float) -> None:
    total = sum((r["x1"] - r["x0"]) * (r["y1"] - r["y0"]) for r in rects)
    frame = width * height
    if abs(total - frame) > AREA_TOLERANCE * frame:
        raise ValueError(
            f"panes cover {total / frame:.3f} of the frame; they must tile it exactly")
    for i, a in enumerate(rects):
        for b in rects[i + 1:]:
            ox = min(a["x1"], b["x1"]) - max(a["x0"], b["x0"])
            oy = min(a["y1"], b["y1"]) - max(a["y0"], b["y0"])
            if ox > TOL_MM and oy > TOL_MM:
                raise ValueError(f"panes '{a['id']}' and '{b['id']}' overlap")


def _merge(intervals) -> list:
    result = []
    for a0, a1 in sorted(intervals):
        if result and a0 <= result[-1][1] + TOL_MM:
            result[-1][1] = max(result[-1][1], a1)
        else:
            result.append([a0, a1])
    return [(a0, a1) for a0, a1 in result]


def _group(edges) -> dict:
    groups = {}
    for pos, a0, a1 in sorted(edges):
        key = None
        for existing in groups:
            if abs(existing - pos) <= TOL_MM:
                key = existing
                break
        if key is None:
            key = pos
            groups[key] = []
        groups[key].append((a0, a1))
    return {pos: _merge(items) for pos, items in groups.items()}


def _end_kind(value, lo, hi) -> str:
    return "frame" if value <= lo + TOL_MM or value >= hi - TOL_MM else "member"


def _build_members(rects: list, width: float, height: float):
    v_edges, h_edges = [], []
    for r in rects:
        for x in (r["x0"], r["x1"]):
            if TOL_MM < x < width - TOL_MM:
                v_edges.append((x, r["y0"], r["y1"]))
        for y in (r["y0"], r["y1"]):
            if TOL_MM < y < height - TOL_MM:
                h_edges.append((y, r["x0"], r["x1"]))

    mullions = []
    for x, spans in sorted(_group(v_edges).items()):
        for y0, y1 in spans:
            mullions.append({
                "pos": x, "a0": y0, "a1": y1,
                "lo_end": _end_kind(y0, 0.0, height),
                "hi_end": _end_kind(y1, 0.0, height),
            })

    transoms = []
    for y, spans in sorted(_group(h_edges).items()):
        for x0, x1 in spans:
            cuts = sorted(
                m["pos"] for m in mullions
                if x0 + TOL_MM < m["pos"] < x1 - TOL_MM
                and m["a0"] + TOL_MM < y < m["a1"] - TOL_MM)
            points = [x0] + cuts + [x1]
            for i in range(len(points) - 1):
                a0, a1 = points[i], points[i + 1]
                lo = _end_kind(a0, 0.0, width) if i == 0 else "member"
                hi = _end_kind(a1, 0.0, width) if i == len(points) - 2 else "member"
                transoms.append({"pos": y, "a0": a0, "a1": a1, "lo_end": lo, "hi_end": hi})
    return mullions, transoms


def build_layout(window, kind: str, width: float, height: float) -> dict | None:
    """Layout for the runner, or None for a window without panes.

    Raises ValueError when the panes do not tile the frame.
    """
    design = _design(window)
    raw = _design_panes(design) or _legacy_panes(window)

    door_type = ""
    hinge_x = width * HINGE_X_FRACTION
    fan_y = None
    if kind == "door":
        door_type = "double" if _is_double(design) else "single"
        sl, sr = _door_mm(design, "slL"), _door_mm(design, "slR")
        if door_type == "double":
            hinge_x = (sl + (width - sr)) / 2.0
        fan = _door_mm(design, "flH")
        if fan > 0:
            fan_y = height - fan

    if not raw:
        if kind != "door":
            return None
        raw = [{"id": "p1", "x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}]

    rects = _read_rects(raw, width, height)
    _snap_rects(rects, width, height)
    if door_type == "double":
        hinge_x = _hinge_line(rects, hinge_x)
        rects = _split_at_centre(rects, hinge_x, fan_y)
    _check_tiling(rects, width, height)
    mullions, transoms = _build_members(rects, width, height)

    openings = [
        {k: r[k] for k in ("id", "x0", "y0", "x1", "y1", "opener", "infill")}
        for r in sorted(rects, key=lambda r: (-r["y1"], r["x0"]))
    ]
    return {
        "version": LAYOUT_VERSION,
        "kind": kind,
        "door_type": door_type,
        "width": width,
        "height": height,
        "tol": TOL_MM,
        "hinge_x": hinge_x,
        "openings": openings,
        "mullions": mullions,
        "transoms": transoms,
    }


# --------------------------------------------------------------------------- #
# Runner (executed in the child process; imports the unchanged step_generator)
# --------------------------------------------------------------------------- #
_RUNNER_SOURCE = r'''
import json
import os
import sys
import traceback
from pathlib import Path

ROOT, LAYOUT_PATH, OUT_PATH = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import cadquery as cq  # noqa: F401

from step_generator import config, door_config, frame_builder
from step_generator import window_builder as wb
from step_generator import door_builder as db
from step_generator import generate_window as gw
from step_generator import generate_door as gd
from step_generator.assembly_validator import validate_before_export, validate_step_file
from step_generator.frame_builder import FrameBuildError, build_frame

TOL = 0.5


class RunnerError(Exception):
    def __init__(self, message, report=None):
        super().__init__(message)
        self.report = report or {}


def find_mullion(infos, x, y):
    for info in infos:
        m = info["m"]
        if abs(m["pos"] - x) <= TOL and m["a0"] - TOL <= y <= m["a1"] + TOL:
            return info
    return None


# ------------------------------------------------------------------ window

def build_window_from(ld, width, height):
    sections_dir = config.SECTIONS_DIR

    frame_parts, report = build_frame(width, height, sections_dir=sections_dir)
    parts = {}
    for name, solid in frame_parts.items():
        parts[name] = solid
        report["parts"][name]["group"] = "Frame"
    report["stage"] = 3

    a = report["across"]
    aj_l, aj_r = a["Jamb_Left"], a["Jamb_Right"]
    a_h, a_s = a["Head"], a["Sill"]

    mullion = wb._load("Mullion", sections_dir, report)
    transom = wb._load("Transom", sections_dir, report)
    bead = wb._load("Bead", sections_dir, report)
    for group, prof in (("Mullion", mullion), ("Transom", transom), ("Bead", bead)):
        for warning in prof.warnings:
            report["warnings"].append(f"{config.STAGE3_SECTION_FILES[group]}: {warning}")

    sw, g, b = mullion.width, transom.width, bead.width
    y_in_lo, y_in_hi = a_s, height - a_h
    x_in_lo, x_in_hi = aj_l, width - aj_r

    mullion_infos = []
    for index, m in enumerate(ld["mullions"], 1):
        name = f"Mullion_{index}"
        x_left, x_right = m["pos"] - sw / 2.0, m["pos"] + sw / 2.0
        y_lo = y_in_lo if m["lo_end"] == "frame" else m["a0"] + g / 2.0
        y_hi = y_in_hi if m["hi_end"] == "frame" else m["a1"] - g / 2.0
        if y_hi - y_lo <= 0.0:
            raise wb.WindowBuildError(f"{name}: no length between its end members", report)
        if x_left < x_in_lo or x_right > x_in_hi:
            raise wb.WindowBuildError(f"{name}: lies inside the frame jamb", report)
        mullion_infos.append({"name": name, "m": m, "x_left": x_left, "x_right": x_right,
                              "y_lo": y_lo, "y_hi": y_hi, "outline": None})

    transom_infos = []
    for index, t in enumerate(ld["transoms"], 1):
        name = f"Transom_{index}"
        lo_info = hi_info = None
        if t["lo_end"] == "frame":
            xa = x_in_lo
        else:
            lo_info = find_mullion(mullion_infos, t["a0"], t["pos"])
            if lo_info is None:
                raise wb.WindowBuildError(f"{name}: no vertical divider at its left end", report)
            xa = lo_info["x_right"]
        if t["hi_end"] == "frame":
            xb = x_in_hi
        else:
            hi_info = find_mullion(mullion_infos, t["a1"], t["pos"])
            if hi_info is None:
                raise wb.WindowBuildError(f"{name}: no vertical divider at its right end", report)
            xb = hi_info["x_left"]
        if xb - xa <= 0.0:
            raise wb.WindowBuildError(f"{name}: no length between its end members", report)
        if t["pos"] - g / 2.0 < y_in_lo or t["pos"] + g / 2.0 > y_in_hi:
            raise wb.WindowBuildError(f"{name}: lies inside the frame head or sill", report)
        transom_infos.append({"name": name, "t": t, "xa": xa, "xb": xb,
                              "t_lo": t["pos"] - g / 2.0, "lo_info": lo_info, "hi_info": hi_info})

    rects = []
    for number, op in enumerate(ld["openings"], 1):
        x0 = x_in_lo if op["x0"] <= TOL else op["x0"] + sw / 2.0
        x1 = x_in_hi if op["x1"] >= width - TOL else op["x1"] - sw / 2.0
        y0 = y_in_lo if op["y0"] <= TOL else op["y0"] + g / 2.0
        y1 = y_in_hi if op["y1"] >= height - TOL else op["y1"] - g / 2.0
        if x1 - x0 <= 2.0 * b or y1 - y0 <= 2.0 * b:
            raise wb.WindowBuildError(
                f"Opening {op['id']} is {x1 - x0:.1f} x {y1 - y0:.1f} mm; "
                f"it must exceed twice the bead width ({2.0 * b:.1f} mm) in both directions",
                report)
        rects.append((number, op, (x0, y0, x1, y1)))

    report["layout"] = {
        "mullion_x": [[i["x_left"], i["x_right"]] for i in mullion_infos],
        "transom_y": [[i["t_lo"], i["t_lo"] + g] for i in transom_infos],
        "bead_across": b,
        "openings": [{"part": f"Bead_P{n}", "id": op["id"], "rect": list(rc)} for n, op, rc in rects],
    }

    depths = list(report["depth"].values())
    depths += [
        mullion.height + config.GROUP_Z_OFFSET.get("Mullion", 0.0),
        transom.height + config.GROUP_Z_OFFSET.get("Transom", 0.0),
        bead.height + config.GROUP_Z_OFFSET.get("Bead", 0.0),
    ]
    z_top = max(depths) + 2.0

    try:
        fprofiles = wb._frame_profiles(sections_dir)
    except Exception as exc:
        fprofiles = None
        report["warnings"].append(f"Gap fill skipped: {exc}")

    outline_cache = {}

    def frame_outline(name):
        def getter():
            if name not in outline_cache:
                outline_cache[name] = wb._frame_outline_solid(name, fprofiles[name], width, height)
            return outline_cache[name]
        return getter

    def no_end():
        return (0.0, 0.0, None)

    def frame_end(name, limit, side="far"):
        if fprofiles is None:
            return no_end()
        prof = fprofiles[name]
        return (wb._end_ext(prof, limit, side), prof.height, frame_outline(name))

    def mullion_end(info, side):
        if info is None or info["outline"] is None:
            return no_end()
        outline = info["outline"]
        return (wb._end_ext(mullion, transom.height, side), mullion.height, lambda: outline)

    for info in mullion_infos:
        origin = (info["x_left"], info["y_hi"], 0.0)
        length = info["y_hi"] - info["y_lo"]
        if fprofiles is not None:
            try:
                info["outline"] = wb._member(
                    frame_builder._outline_only(mullion), "Mullion", info["name"] + "_outline",
                    origin, (1.0, 0.0, 0.0), (0.0, -1.0, 0.0), length, report)
            except Exception as exc:
                report["warnings"].append(f"{info['name']}: outline for gap fill failed: {exc}")
        m = info["m"]
        low = frame_end("Sill", mullion.height) if m["lo_end"] == "frame" else no_end()
        high = frame_end("Head", mullion.height) if m["hi_end"] == "frame" else no_end()
        solid = wb._make_member(
            mullion, "Mullion", info["name"], origin, (1.0, 0.0, 0.0), (0.0, -1.0, 0.0),
            length, report, "y", (info["y_lo"], info["y_hi"]), (low, high), width, height, z_top)
        wb._register(parts, report, info["name"], "Mullion",
                     config.STAGE3_SECTION_FILES["Mullion"], solid, mullion)

    for info in transom_infos:
        t = info["t"]
        low = (frame_end("Jamb_Left", transom.height) if t["lo_end"] == "frame"
               else mullion_end(info["lo_info"], "near"))
        high = (frame_end("Jamb_Right", transom.height) if t["hi_end"] == "frame"
                else mullion_end(info["hi_info"], "far"))
        solid = wb._make_member(
            transom, "Transom", info["name"], (info["xa"], info["t_lo"], 0.0),
            (0.0, 1.0, 0.0), (1.0, 0.0, 0.0), info["xb"] - info["xa"], report,
            "x", (info["xa"], info["xb"]), (low, high), width, height, z_top)
        wb._register(parts, report, info["name"], "Transom",
                     config.STAGE3_SECTION_FILES["Transom"], solid, transom)

    for number, op, rect in rects:
        wb._add_bead_ring(parts, report, bead, f"Bead_P{number}", rect, z_top, width, height)

    return parts, report


# -------------------------------------------------------------------- door

def build_door_from(ld, width, height):
    sections_dir = config.SECTIONS_DIR
    double = ld["door_type"] == "double"
    files = dict(door_config.L16_DOUBLE_SECTIONS)

    frame_parts, report = db._build_frame_from(files, width, height)
    parts = {}
    for name, solid in frame_parts.items():
        parts[name] = solid
        report["parts"][name]["group"] = "Frame"
    report["stage"] = "door_L16_double" if double else "door_L16_single"

    a = report["across"]
    aj_l, aj_r = a["Jamb_Left"], a["Jamb_Right"]
    a_h, a_s = a["Head"], a["Sill"]

    hinge = db._load(files["Hinge"], report, "Hinge")
    rail = db._load(files["Base_Rail"], report, "Base_Rail")
    support = db._load(files["Base_Support"], report, "Base_Support")
    bead = db._load(files["Bead"], report, "Bead")

    hinge_m = None
    other_mullions = []
    for m in ld["mullions"]:
        if (double and hinge_m is None and abs(m["pos"] - ld["hinge_x"]) <= TOL
                and m["lo_end"] == "frame"):
            hinge_m = m
        else:
            other_mullions.append(m)
    if double and hinge_m is None:
        raise db.DoorBuildError("double door: no divider rising from the sill at the hinge line", report)

    mullion = transom = None
    if other_mullions:
        mullion = wb._load("Mullion", sections_dir, report)
    if ld["transoms"]:
        transom = wb._load("Transom", sections_dir, report)

    hw, b = hinge.width, bead.width
    sw = mullion.width if mullion else 0.0
    g = transom.width if transom else 0.0

    y_lo, y_hi = a_s, height - a_h
    x_in_lo, x_in_hi = aj_l, width - aj_r
    rail_y0 = y_lo
    rail_y1 = rail_y0 + rail.width
    sup_y0 = rail_y1
    sup_y1 = sup_y0 + support.width

    depths = list(report["depth"].values())
    depths += [hinge.height, rail.height, support.height, bead.height]
    if mullion:
        depths.append(mullion.height)
    if transom:
        depths.append(transom.height)
    z_top = max(depths) + 2.0

    # Jamb inner face is stepped: close the gap between jamb and base members.
    jamb_profile = db._load(files["Jamb"], report, "Jamb")
    depth_limit = min(report["depth"]["Jamb_Left"], report["depth"]["Jamb_Right"])
    reach = frame_builder._min_reach(jamb_profile, depth_limit)
    reach_gap = 0.0 if reach is None else max(0.0, jamb_profile.width - reach)
    jamb_ext = 0.0
    if reach_gap > 0.01:
        jamb_ext = min(jamb_profile.width, reach_gap + frame_builder.FILL_MARGIN)

    def cut_jamb(shape, name, jamb_name):
        if jamb_ext <= 0.0:
            return shape
        try:
            return shape.cut(parts[jamb_name])
        except Exception as exc:
            raise db.DoorBuildError(f"{name}: jamb trim failed: {exc}", report)

    infos = []   # every vertical divider that was built (hinge included)

    # ---- hinge ------------------------------------------------------------
    if double:
        x_left, x_right = hinge_m["pos"] - hw / 2.0, hinge_m["pos"] + hw / 2.0
        hinge_top = y_hi if hinge_m["hi_end"] == "frame" else hinge_m["a1"] - g / 2.0
        if hinge_top - y_lo <= 1.0:
            raise db.DoorBuildError("hinge has no length between sill and fanlight divider", report)
        shape = wb._member(
            hinge, "Hinge", "Hinge_Center", (x_left, hinge_top, 0.0),
            (1.0, 0.0, 0.0), (0.0, -1.0, 0.0), hinge_top - y_lo, report)
        solid = wb._finish(shape, "Hinge_Center", width, height, report)
        wb._register(parts, report, "Hinge_Center", "Hinge", Path(files["Hinge"]).name, solid, hinge)
        infos.append({"m": hinge_m, "x_left": x_left, "x_right": x_right})

    # ---- other vertical dividers (above the base zone) ---------------------
    count = 0
    for m in other_mullions:
        y_start = sup_y1 if m["lo_end"] == "frame" else max(sup_y1, m["a0"] + g / 2.0)
        y_end = y_hi if m["hi_end"] == "frame" else m["a1"] - g / 2.0
        if y_end - y_start <= 1.0:
            report["warnings"].append(
                f"vertical divider at x={m['pos']:.1f} lies inside the base zone and is skipped")
            continue
        count += 1
        name = f"Mullion_{count}"
        x_left, x_right = m["pos"] - sw / 2.0, m["pos"] + sw / 2.0
        shape = wb._member(
            mullion, "Mullion", name, (x_left, y_end, 0.0),
            (1.0, 0.0, 0.0), (0.0, -1.0, 0.0), y_end - y_start, report)
        solid = wb._finish(shape, name, width, height, report)
        wb._register(parts, report, name, "Mullion",
                     config.STAGE3_SECTION_FILES["Mullion"], solid, mullion)
        infos.append({"m": m, "x_left": x_left, "x_right": x_right})

    def half_v(x):
        if double and abs(x - hinge_m["pos"]) <= TOL:
            return hw / 2.0
        return sw / 2.0

    # ---- base rail and base support ----------------------------------------
    if double:
        hinge_info = infos[0]
        segments = [
            ("_Left", x_in_lo - jamb_ext, hinge_info["x_left"], ("Jamb_Left",)),
            ("_Right", hinge_info["x_right"], x_in_hi + jamb_ext, ("Jamb_Right",)),
        ]
    else:
        segments = [("", x_in_lo - jamb_ext, x_in_hi + jamb_ext, ("Jamb_Left", "Jamb_Right"))]

    for suffix, xa, xb, jambs in segments:
        for prefix, prof, group, y0 in (("Base_Rail", rail, "Base_Rail", rail_y0),
                                        ("Base_Support", support, "Base_Support", sup_y0)):
            name = prefix + suffix
            shape = wb._member(
                prof, group, name, (xa, y0, 0.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0),
                xb - xa, report)
            for jamb_name in jambs:
                shape = cut_jamb(shape, name, jamb_name)
            solid = wb._finish(shape, name, width, height, report)
            wb._register(parts, report, name, group, Path(files[group]).name, solid, prof)

    # ---- horizontal dividers (above the base zone) --------------------------
    count = 0
    for t in ld["transoms"]:
        if t["pos"] - g / 2.0 < sup_y1 + TOL:
            report["warnings"].append(
                f"horizontal divider at y={t['pos']:.1f} lies inside the base zone and is skipped")
            continue
        lo_info = hi_info = None
        if t["lo_end"] == "frame":
            xa = x_in_lo - jamb_ext
        else:
            lo_info = find_mullion(infos, t["a0"], t["pos"])
            if lo_info is None:
                raise db.DoorBuildError("horizontal divider: no vertical divider at its left end", report)
            xa = lo_info["x_right"]
        if t["hi_end"] == "frame":
            xb = x_in_hi + jamb_ext
        else:
            hi_info = find_mullion(infos, t["a1"], t["pos"])
            if hi_info is None:
                raise db.DoorBuildError("horizontal divider: no vertical divider at its right end", report)
            xb = hi_info["x_left"]
        if xb - xa <= 0.0:
            raise db.DoorBuildError("horizontal divider: no length between its end members", report)
        count += 1
        name = f"Transom_{count}"
        shape = wb._member(
            transom, "Transom", name, (xa, t["pos"] - g / 2.0, 0.0),
            (0.0, 1.0, 0.0), (1.0, 0.0, 0.0), xb - xa, report)
        if t["lo_end"] == "frame":
            shape = cut_jamb(shape, name, "Jamb_Left")
        if t["hi_end"] == "frame":
            shape = cut_jamb(shape, name, "Jamb_Right")
        solid = wb._finish(shape, name, width, height, report)
        wb._register(parts, report, name, "Transom",
                     config.STAGE3_SECTION_FILES["Transom"], solid, transom)

    # ---- bead rings: one per glazed opening above the base zone -------------
    glazing = []
    number = 0
    for op in ld["openings"]:
        number += 1
        x0 = x_in_lo - jamb_ext if op["x0"] <= TOL else op["x0"] + half_v(op["x0"])
        x1 = x_in_hi + jamb_ext if op["x1"] >= width - TOL else op["x1"] - half_v(op["x1"])
        y0 = sup_y1 if op["y0"] <= TOL else max(sup_y1, op["y0"] + g / 2.0)
        y1 = y_hi if op["y1"] >= height - TOL else op["y1"] - g / 2.0
        if y1 <= sup_y1 + TOL:
            report["warnings"].append(f"pane {op['id']} lies in the base zone: no bead ring")
            continue
        if x1 - x0 <= 2.0 * b or y1 - y0 <= 2.0 * b:
            raise db.DoorBuildError(
                f"Glazed opening {op['id']} is {x1 - x0:.1f} x {y1 - y0:.1f} mm; "
                f"it must exceed twice the bead width ({2.0 * b:.1f} mm) in both directions",
                report)
        prefix = f"Bead_P{number}"
        wb._add_bead_ring(parts, report, bead, prefix, (x0, y0, x1, y1), z_top, width, height)
        glazing.append({"part": prefix, "id": op["id"], "rect": [x0, y0, x1, y1]})

        for side in wb.SIDES:
            bead_name = f"{prefix}_{side}"
            trimmed = parts[bead_name]
            if op["x0"] <= TOL:
                trimmed = cut_jamb(trimmed, bead_name, "Jamb_Left")
            if op["x1"] >= width - TOL:
                trimmed = cut_jamb(trimmed, bead_name, "Jamb_Right")
            if trimmed is not parts[bead_name]:
                parts[bead_name] = wb._finish(trimmed, bead_name, width, height, report)

    if not glazing:
        raise db.DoorBuildError("door has no glazed opening above the base zone", report)

    report["layout"] = {
        "hinge_x": [infos[0]["x_left"], infos[0]["x_right"]] if double else None,
        "base_rail_y": [rail_y0, rail_y1],
        "base_support_y": [sup_y0, sup_y1],
        "glazing_y": [sup_y1, y_hi],
        "bead_across": b,
        "openings": glazing,
    }
    return parts, report


# -------------------------------------------------------------------- main

def run():
    with open(LAYOUT_PATH, "r", encoding="utf-8") as fh:
        ld = json.load(fh)

    kind = ld["kind"]
    width, height = float(ld["width"]), float(ld["height"])

    if kind == "door":
        parts, report = build_door_from(ld, width, height)
    else:
        parts, report = build_window_from(ld, width, height)

    report["step"] = OUT_PATH
    report["part_count"] = len(parts)
    report["layout_summary"] = {
        "openings": len(ld["openings"]),
        "mullions": len(ld["mullions"]),
        "transoms": len(ld["transoms"]),
    }

    pre = validate_before_export(parts, width, height)
    report["pre_export_validation"] = pre
    report["overlaps"] = pre["overlaps"]
    report["interference_pairs_checked"] = pre["pairs_checked"]
    report.setdefault("warnings", []).extend(pre["warnings"])
    if not pre["ok"]:
        raise RunnerError("Pre-export validation failed: " + "; ".join(pre["errors"]), report)

    out = Path(OUT_PATH)
    if kind == "door":
        export_parts = gd._orient(parts)
        gd._export(export_parts, out)
        file_report = gd._validate_oriented_step(out, export_parts, width, height)
    else:
        gw._export(parts, out)
        file_report = validate_step_file(out, parts, width, height)

    report["step_validation"] = file_report
    if not file_report["ok"]:
        out.unlink(missing_ok=True)
        raise RunnerError("STEP re-import check failed: " + "; ".join(file_report["errors"]), report)

    report["ok"] = True
    return report


def main():
    try:
        report = run()
    except FrameBuildError as exc:
        print(json.dumps(exc.report, indent=2, default=str))
        print(f"FAILED: Build error: {exc}", file=sys.stderr)
        return 1
    except RunnerError as exc:
        print(json.dumps(exc.report, indent=2, default=str))
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        traceback.print_exc()
        print(f"FAILED: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1

    print(json.dumps(report, indent=2, default=str))
    print(f"OK: {report['step']}")
    return 0


sys.exit(main())
'''


# --------------------------------------------------------------------------- #
# Generator calls
# --------------------------------------------------------------------------- #
def _last_error(proc: subprocess.CompletedProcess) -> str:
    lines = [ln.strip() for ln in (proc.stderr or "").splitlines() if ln.strip()]
    for line in reversed(lines):
        if line.startswith("FAILED:"):
            return line[len("FAILED:"):].strip() or "STEP generation failed"
    if lines:
        return lines[-1]
    return "STEP generation failed"


def _run(cmd: list[str], root: Path, timeout: int) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            cmd,
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        raise StepGeneratorError(f"STEP generation timed out after {timeout}s") from exc


def generate_step(window, timeout: int = STEP_TIMEOUT_SECONDS) -> tuple[bytes, str]:
    """Runs the generator for one window/door. Returns (step_bytes, filename)."""
    kind, width, height = resolve_kind(window)

    root = _project_root()
    if not (root / "step_generator").is_dir():
        raise StepGeneratorError("step_generator folder not found next to the app.")

    try:
        layout = build_layout(window, kind, width, height)
    except ValueError as exc:
        raise StepGeneratorError(f"Pane layout cannot be built: {exc}") from exc

    with tempfile.TemporaryDirectory() as tmp:
        out_path = os.path.join(tmp, f"{kind}.step")

        if layout is None:
            # Window without panes: original fixed window module.
            cmd = [
                sys.executable, "-m", "step_generator.generate_window",
                "--width", f"{width:g}",
                "--height", f"{height:g}",
                "--out", out_path,
            ]
        else:
            layout_path = os.path.join(tmp, "layout.json")
            with open(layout_path, "w", encoding="utf-8") as fh:
                json.dump(layout, fh)
            runner_path = os.path.join(tmp, "run_layout_build.py")
            with open(runner_path, "w", encoding="utf-8") as fh:
                fh.write(_RUNNER_SOURCE)
            cmd = [sys.executable, runner_path, str(root), layout_path, out_path]

        proc = _run(cmd, root, timeout)

        if proc.returncode != 0 or not os.path.isfile(out_path):
            message = _last_error(proc)
            logger.error(
                "step_generator failed window=%s kind=%s rc=%s: %s",
                getattr(window, "id", None), kind, proc.returncode, message,
            )
            raise StepGeneratorError(message)

        with open(out_path, "rb") as fh:
            data = fh.read()

    if not data:
        raise StepGeneratorError("STEP generation produced an empty file.")

    filename = f"QS-{window.id}-{_safe(window.label)}-{kind}.step"
    return data, filename
