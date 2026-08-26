"""
metrology/cad_step.py — Lightweight STEP (AP214) outline extractor.

Demo-scope tool (Aug 2026): reads a STEP file describing a constant
cross-section (prismatic) extrusion — e.g. an aluminium profile — and
extracts the 2D cross-section outline as an ordered list of (x_mm, z_mm)
points, so it can be overlaid against sensor-scanned profiles.

This is NOT a general CAD kernel. It does not use OpenCascade or any other
B-rep engine — it directly parses the STEP AP214 text entities relevant to
a simple sketch/extrusion (CARTESIAN_POINT, DIRECTION, LINE, CIRCLE,
VERTEX_POINT, EDGE_CURVE, ORIENTED_EDGE, EDGE_LOOP, PLANE, ADVANCED_FACE /
FACE_SURFACE). It will not handle splines/NURBS surfaces, multi-body
assemblies, or non-prismatic (tapered/lofted) shapes. For this demo's
purpose — comparing a scanned flat/near-flat profile against a known
constant cross-section — that's sufficient.

Two input shapes are supported, matching what a CAD tool typically exports:
  1. A pure 2D sketch STEP (a single planar face — e.g. "Extrude" input
     sketch exported standalone). Its one face IS the cross-section.
  2. A full 3D solid STEP (the extruded body). We scan its faces for the
     two planar end-caps (their surface normal is parallel to the
     extrusion axis, which we detect as whichever global axis has the
     largest position spread across the solid's vertices) and use one of
     them as the cross-section. We also report the extrusion length
     (span along that axis) so the caller can lay out repeated rings for
     a 3D reference wireframe.

Units: STEP files commonly declare metres (SI) as express units, but the
declared LENGTH_UNIT is honoured explicitly (falls back to millimetres if
not declared, which is the common CAD-export default) — coordinates are
always returned in millimetres.
"""

import re
from dataclasses import dataclass, field


# ─────────────────────────────────────────────────────────────────────────
# Low-level STEP entity parsing
# ─────────────────────────────────────────────────────────────────────────

_ENTITY_RE = re.compile(r"^#(\d+)\s*=\s*([A-Z_0-9]+)\s*\((.*)\)\s*;?\s*$")


def _split_top_level(s: str) -> list[str]:
    """Split a STEP argument string on top-level commas (respecting
    nested parens and quoted strings)."""
    parts = []
    depth = 0
    in_str = False
    buf = []
    for ch in s:
        if ch == "'" and not in_str:
            in_str = True
            buf.append(ch)
        elif ch == "'" and in_str:
            in_str = False
            buf.append(ch)
        elif in_str:
            buf.append(ch)
        elif ch == "(":
            depth += 1
            buf.append(ch)
        elif ch == ")":
            depth -= 1
            buf.append(ch)
        elif ch == "," and depth == 0:
            parts.append("".join(buf).strip())
            buf = []
        else:
            buf.append(ch)
    if buf:
        parts.append("".join(buf).strip())
    return parts


def _ref(token: str):
    """'#123' -> 123, else None."""
    token = token.strip()
    if token.startswith("#"):
        try:
            return int(token[1:])
        except ValueError:
            return None
    return None


def _floats(token: str) -> list[float]:
    """'(1.0,2.0,3.0)' -> [1.0, 2.0, 3.0]"""
    token = token.strip().strip("()")
    return [float(x) for x in _split_top_level(token) if x.strip()]


class StepFile:
    """Parses a STEP file into {id: (TYPE, [args])}. Skips composite/
    complex entity lines (rare, form '#6= (KEYWORD1(...)KEYWORD2(...))') —
    not needed for outline extraction."""

    def __init__(self, path: str):
        self.entities: dict[int, tuple[str, list[str]]] = {}
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            in_data = False
            for line in fh:
                line = line.strip()
                if line == "DATA;":
                    in_data = True
                    continue
                if line == "ENDSEC;":
                    in_data = False
                    continue
                if not in_data or not line.startswith("#"):
                    continue
                m = _ENTITY_RE.match(line)
                if not m:
                    continue  # complex/composite entity line — skip
                eid, etype, args = m.group(1), m.group(2), m.group(3)
                self.entities[int(eid)] = (etype, _split_top_level(args))

    def get(self, eid: int):
        return self.entities.get(eid)

    def point(self, eid: int) -> tuple[float, float, float]:
        etype, args = self.entities[eid]
        assert etype == "CARTESIAN_POINT", f"#{eid} is {etype}, not CARTESIAN_POINT"
        x, y, z = _floats(args[1])
        return (x, y, z)

    def direction(self, eid: int) -> tuple[float, float, float]:
        etype, args = self.entities[eid]
        assert etype == "DIRECTION", f"#{eid} is {etype}, not DIRECTION"
        x, y, z = _floats(args[1])
        return (x, y, z)

    def vertex_point(self, eid: int) -> tuple[float, float, float]:
        etype, args = self.entities[eid]
        assert etype == "VERTEX_POINT", f"#{eid} is {etype}, not VERTEX_POINT"
        return self.point(_ref(args[1]))

    def axis2_placement_3d(self, eid: int):
        """Returns (location_xyz, axis_dir_xyz)."""
        etype, args = self.entities[eid]
        assert etype == "AXIS2_PLACEMENT_3D"
        location = self.point(_ref(args[1]))
        axis = self.direction(_ref(args[2])) if _ref(args[2]) is not None else (0.0, 0.0, 1.0)
        return location, axis


# ─────────────────────────────────────────────────────────────────────────
# Outline extraction
# ─────────────────────────────────────────────────────────────────────────

@dataclass
class CadProfile:
    """Extracted cross-section outline + metadata, in millimetres."""
    outline_xz: list[tuple[float, float]]      # ordered, closed (first==last)
    extrusion_axis: str                        # 'x' | 'y' | 'z'
    extrusion_length_mm: float | None          # None for a pure 2D sketch
    width_mm: float = field(init=False)
    height_mm: float = field(init=False)

    def __post_init__(self):
        xs = [p[0] for p in self.outline_xz]
        zs = [p[1] for p in self.outline_xz]
        self.width_mm = max(xs) - min(xs)
        self.height_mm = max(zs) - min(zs)

    def centered(
        self,
        rotation_deg: float = 0.0,
        flip_x: bool = False,
        flip_z: bool = False,
    ) -> list[tuple[float, float]]:
        """Outline re-centred so its bounding-box centre sits at x=0, z=0 —
        matches the sensor system's ROI convention (centred on the belt
        centreline). This is a simple bounding-box alignment, NOT a proper
        registration/ICP fit — good enough to eyeball-overlay in a demo,
        not a substitute for a real alignment step.

        rotation_deg / flip_x / flip_z are manual demo-only orientation
        controls: some STEP exports place the sketch at an arbitrary angle
        or mirrored relative to how the physical part sits on the belt, and
        there's no reliable way to auto-detect the "right" orientation from
        the file alone — so the user dials it in visually. Flips are
        applied about the centred origin first, then rotation."""
        xs = [p[0] for p in self.outline_xz]
        zs = [p[1] for p in self.outline_xz]
        cx = (max(xs) + min(xs)) / 2.0
        cz = (max(zs) + min(zs)) / 2.0
        pts = [(x - cx, z - cz) for x, z in self.outline_xz]

        if flip_x:
            pts = [(-x, z) for x, z in pts]
        if flip_z:
            pts = [(x, -z) for x, z in pts]

        if rotation_deg:
            import math
            th = math.radians(rotation_deg)
            c, s = math.cos(th), math.sin(th)
            pts = [(x * c - z * s, x * s + z * c) for x, z in pts]

        return pts


def _unit_scale(step: StepFile) -> float:
    """Best-effort unit detection -> scale factor to millimetres.
    Looks for a LENGTH_MEASURE_WITH_UNIT feeding a NAMED_UNIT(...SI_UNIT
    with .METRE.) — the standard AP214 pattern. Defaults to metres (STEP's
    own SI default) if not found, since that's what CAD tools normally
    export."""
    for eid, (etype, args) in step.entities.items():
        if etype == "LENGTH_MEASURE_WITH_UNIT":
            try:
                factor = float(re.search(r"[\d.eE+-]+", args[0]).group())
                return factor * 1000.0   # LENGTH_MEASURE(1.0) means 1 unit = 1 metre
            except Exception:
                pass
    return 1000.0  # assume metres -> mm


def _resolve_edge_curve(step: StepFile, eid: int):
    """EDGE_CURVE -> (start_xyz, end_xyz, curve_type, curve_id)."""
    etype, args = step.entities[eid]
    assert etype == "EDGE_CURVE"
    v_start = step.vertex_point(_ref(args[1]))
    v_end = step.vertex_point(_ref(args[2]))
    curve_id = _ref(args[3])
    curve_type = step.entities[curve_id][0]
    return v_start, v_end, curve_type, curve_id


def _arc_points(step: StepFile, curve_id: int,
                 p_start_xyz, p_end_xyz, axes: tuple[int, int],
                 n_segments: int = 8) -> list[tuple[float, float]]:
    """Interpolate points along the minor arc of a CIRCLE between two known
    endpoints, projected onto the (axes) pair of global coordinates (e.g.
    (0, 2) for X-Z). Assumes the circle's plane is aligned with that
    projection plane (true for a prismatic extrusion's end-cap fillets)."""
    import math

    etype, args = step.entities[curve_id]
    assert etype == "CIRCLE"
    placement_id = _ref(args[1])
    (cx3, cy3, cz3), _axis = step.axis2_placement_3d(placement_id)
    center = (cx3, cy3, cz3)

    a0, a1 = axes
    cu, cv = center[a0], center[a1]
    su, sv = p_start_xyz[a0] - cu, p_start_xyz[a1] - cv
    eu, ev = p_end_xyz[a0] - cu, p_end_xyz[a1] - cv

    start_angle = math.atan2(sv, su)
    end_angle = math.atan2(ev, eu)
    radius = math.hypot(su, sv)

    delta = end_angle - start_angle
    # normalise to shortest path (fillet arcs are always minor arcs)
    while delta > math.pi:
        delta -= 2 * math.pi
    while delta < -math.pi:
        delta += 2 * math.pi

    pts = []
    for i in range(1, n_segments):  # exclude i=0 (=start, already emitted by caller)
        t = i / n_segments
        ang = start_angle + delta * t
        u = cu + radius * math.cos(ang)
        v = cv + radius * math.sin(ang)
        pts.append((u, v))
    return pts


def _trace_edge_loop(step: StepFile, edge_loop_id: int,
                      axes: tuple[int, int]) -> list[tuple[float, float]]:
    """Walk an EDGE_LOOP's ORIENTED_EDGEs in order, emitting an ordered,
    closed polyline projected onto the given pair of global axes."""
    etype, args = step.entities[edge_loop_id]
    assert etype == "EDGE_LOOP"
    edge_refs = [_ref(t) for t in _split_top_level(args[1].strip("()"))]

    outline: list[tuple[float, float]] = []
    for oe_id in edge_refs:
        oe_type, oe_args = step.entities[oe_id]
        assert oe_type == "ORIENTED_EDGE"
        edge_curve_id = _ref(oe_args[3])
        orientation = oe_args[4].strip() == ".T."

        v_start, v_end, curve_type, curve_id = _resolve_edge_curve(step, edge_curve_id)
        if not orientation:
            v_start, v_end = v_end, v_start

        a0, a1 = axes
        outline.append((v_start[a0], v_start[a1]))

        if curve_type == "CIRCLE":
            outline.extend(_arc_points(step, curve_id, v_start, v_end, axes))

    return outline


def _detect_extrusion_axis(step: StepFile) -> tuple[int, float, float]:
    """Looks at every CARTESIAN_POINT in the file and returns
    (axis_index, min, max) for whichever of X/Y/Z has the largest spread —
    that's almost certainly the extrusion direction for a prismatic solid."""
    xs, ys, zs = [], [], []
    for eid, (etype, args) in step.entities.items():
        if etype == "CARTESIAN_POINT":
            try:
                x, y, z = _floats(args[1])
            except Exception:
                continue
            xs.append(x); ys.append(y); zs.append(z)
    spreads = [
        (max(xs) - min(xs) if xs else 0.0, 0, min(xs) if xs else 0.0, max(xs) if xs else 0.0),
        (max(ys) - min(ys) if ys else 0.0, 1, min(ys) if ys else 0.0, max(ys) if ys else 0.0),
        (max(zs) - min(zs) if zs else 0.0, 2, min(zs) if zs else 0.0, max(zs) if zs else 0.0),
    ]
    spread, axis_idx, lo, hi = max(spreads, key=lambda t: t[0])
    return axis_idx, lo, hi


def extract_profile(path: str) -> CadProfile:
    """Main entry point. Reads a STEP file and returns its cross-section
    outline (mm) plus extrusion metadata. Works for both a standalone 2D
    sketch STEP and a full 3D extruded solid STEP."""
    step = StepFile(path)
    scale = _unit_scale(step)

    # Does the file contain more than one PLANE-backed face? A pure 2D
    # sketch has exactly one (a FACE_SURFACE/ADVANCED_FACE wrapping one
    # EDGE_LOOP). A 3D solid has many (walls, fillets, two end-caps).
    face_types = ("ADVANCED_FACE", "FACE_SURFACE")
    faces = [(eid, args) for eid, (etype, args) in step.entities.items() if etype in face_types]

    plane_faces = []  # (face_id, edge_loop_id, plane_normal_xyz, plane_location_xyz)
    for face_id, args in faces:
        bound_refs = [_ref(t) for t in _split_top_level(args[1].strip("()"))]
        surface_id = _ref(args[2])
        surf_type = step.entities[surface_id][0]
        if surf_type != "PLANE":
            continue
        placement_id = _ref(step.entities[surface_id][1][1])
        location, normal = step.axis2_placement_3d(placement_id)

        bound_id = bound_refs[0]
        bound_type, bound_args = step.entities[bound_id]
        assert bound_type in ("FACE_OUTER_BOUND", "FACE_BOUND")
        edge_loop_id = _ref(bound_args[1])
        plane_faces.append((face_id, edge_loop_id, normal, location))

    if not plane_faces:
        raise ValueError("No planar face found in STEP file — cannot extract a 2D outline.")

    if len(plane_faces) == 1:
        # Pure 2D sketch: its one face IS the cross-section.
        _face_id, edge_loop_id, normal, _location = plane_faces[0]
        # In-plane axes = whichever two global axes are NOT the plane normal.
        abs_n = [abs(n) for n in normal]
        normal_axis = abs_n.index(max(abs_n))
        axes = tuple(i for i in range(3) if i != normal_axis)
        outline = _trace_edge_loop(step, edge_loop_id, axes)
        outline_mm = [(u * scale, v * scale) for u, v in outline]
        if outline_mm[0] != outline_mm[-1]:
            outline_mm.append(outline_mm[0])
        return CadProfile(outline_xz=outline_mm, extrusion_axis="?", extrusion_length_mm=None)

    # 3D solid: find the extrusion axis, then pick a plane face whose
    # normal is parallel to it (an end-cap), and use ITS edge loop.
    extrusion_axis_idx, lo, hi = _detect_extrusion_axis(step)
    axis_names = ("x", "y", "z")

    end_cap = None
    for face_id, edge_loop_id, normal, location in plane_faces:
        abs_n = [abs(n) for n in normal]
        if abs_n[extrusion_axis_idx] > 0.99:  # normal parallel to extrusion axis
            end_cap = (face_id, edge_loop_id, normal, location)
            break

    if end_cap is None:
        raise ValueError(
            "Could not find an end-cap face parallel to the detected extrusion axis "
            f"({axis_names[extrusion_axis_idx]}). This STEP file may not be a simple "
            "prismatic extrusion."
        )

    _face_id, edge_loop_id, normal, _location = end_cap
    axes = tuple(i for i in range(3) if i != extrusion_axis_idx)
    outline = _trace_edge_loop(step, edge_loop_id, axes)
    outline_mm = [(u * scale, v * scale) for u, v in outline]
    if outline_mm[0] != outline_mm[-1]:
        outline_mm.append(outline_mm[0])

    return CadProfile(
        outline_xz=outline_mm,
        extrusion_axis=axis_names[extrusion_axis_idx],
        extrusion_length_mm=(hi - lo) * scale,
    )
