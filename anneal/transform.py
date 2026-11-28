"""Move, rotate and mirror: the imported model, regions, loads and whole specs.

One rigid transform (rotation, mirror, translation; no scale) is a 4 x 4 matrix M. A spec or GUI item
is changed by mapping its points with M, its directions with the 3 x 3 part R, and its moments
(torques, pseudovectors) with det(R) R. A mirror has det(R) = -1.

Operations (a list, applied in order):
    {"move": [dx, dy, dz]}
    {"rotate": {"axis": "x"|"y"|"z"|[ax, ay, az], "deg": 90, "about": [x, y, z]}}
    {"mirror": {"axis": "x"|"y"|"z"|[nx, ny, nz], "at": [x, y, z]}}    (plane through 'at', normal 'axis')
    {"matrix": [[...4 x 4...]]}

The spec key "modelTransform" holds such a list (or a 4 x 4 matrix). Problem applies it to the model
mesh after it loads, so the CLI and the GUI give the same part.
"""
import copy

import numpy as np

AXES = {"x": 0, "y": 1, "z": 2}
DIRS = {"+x": (1, 0, 0), "-x": (-1, 0, 0), "+y": (0, 1, 0), "-y": (0, -1, 0), "+z": (0, 0, 1), "-z": (0, 0, -1)}


class TransformError(ValueError):
    pass


def _axis(a):
    if isinstance(a, str):
        a = a.lower().lstrip("+")
        if a not in AXES:
            raise TransformError(f"axis must be x, y, z or three numbers, not {a!r}.")
        v = np.zeros(3)
        v[AXES[a]] = 1.0
        return v
    v = np.asarray(a, float)
    if v.shape != (3,) or np.linalg.norm(v) < 1e-12:
        raise TransformError("axis must be x, y, z or three numbers that are not all zero.")
    return v / np.linalg.norm(v)


def _about(T, p):
    p = np.asarray(p if p is not None else (0, 0, 0), float)
    A, B = np.eye(4), np.eye(4)
    A[:3, 3], B[:3, 3] = p, -p
    return A @ T @ B


def op_matrix(op):
    """4 x 4 matrix of one operation."""
    if not isinstance(op, dict) or len(op) != 1:
        raise TransformError("Each transform step must be one of move, rotate, mirror or matrix.")
    kind, v = next(iter(op.items()))
    T = np.eye(4)
    if kind == "move":
        d = np.asarray(v, float)
        if d.shape != (3,):
            raise TransformError("move needs three numbers [dx, dy, dz] in mm.")
        T[:3, 3] = d
        return T
    if kind == "rotate":
        k = _axis(v.get("axis", "z"))
        th = np.radians(float(v.get("deg", 90)))
        K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
        R = np.eye(3) + np.sin(th) * K + (1 - np.cos(th)) * K @ K
        R[np.abs(R) < 1e-15] = 0.0      # exact 0 and +-1 for quarter turns
        R = np.where(np.abs(np.abs(R) - 1) < 1e-15, np.round(R), R)
        T[:3, :3] = R
        return _about(T, v.get("about"))
    if kind == "mirror":
        if isinstance(v, (str, list, tuple)):
            v = {"axis": v}
        n = _axis(v.get("axis", "x"))
        T[:3, :3] = np.eye(3) - 2 * np.outer(n, n)
        return _about(T, v.get("at"))
    if kind == "matrix":
        T = np.asarray(v, float)
        if T.shape != (4, 4):
            raise TransformError("matrix must be 4 x 4.")
        return check_rigid(T)
    raise TransformError(f"Unknown transform step '{kind}'. Use move, rotate, mirror or matrix.")


def check_rigid(T):
    R = T[:3, :3]
    if not np.allclose(R.T @ R, np.eye(3), atol=1e-6) or not np.allclose(T[3], [0, 0, 0, 1]):
        raise TransformError("A transform may only move, rotate or mirror (no scale or shear).")
    return T


def matrix(ops):
    """4 x 4 matrix of a list of operations (applied first to last), or of a 4 x 4 matrix."""
    if ops is None:
        return np.eye(4)
    if isinstance(ops, (list, tuple)) and ops and isinstance(ops[0], (list, tuple)):
        return op_matrix({"matrix": ops})
    if isinstance(ops, dict):
        ops = [ops]
    T = np.eye(4)
    for op in ops:
        T = op_matrix(op) @ T
    return T


def is_identity(T):
    return np.allclose(T, np.eye(4), atol=1e-12)


def _r(x, nd=6):
    """Round for the spec file (keeps files readable; 1e-6 mm is far below any voxel)."""
    return [float(round(float(v), nd)) + 0.0 for v in np.ravel(x)]


def point(T, p):
    return _r(T[:3, :3] @ np.asarray(p, float) + T[:3, 3])


def vector(T, v):
    return _r(T[:3, :3] @ np.asarray(v, float))


def moment(T, v):
    """Torques are pseudovectors: a mirror also reverses their sense."""
    R = T[:3, :3]
    return _r(np.linalg.det(R) * (R @ np.asarray(v, float)))


def _axis_aligned(R):
    """True when R maps each axis onto an axis (a box stays a box)."""
    A = np.abs(R)
    return np.allclose(A[A > 1e-9], 1.0) and np.all((A > 1e-9).sum(0) == 1)


def region(r, T):
    """Map one spec region (box, obox, sphere, cylinder, pipe, prism). Returns a new dict."""
    if not isinstance(r, dict):
        return r
    r = copy.deepcopy(r)
    t = r.get("type")
    R = T[:3, :3]
    if t == "box":
        lo, hi = np.asarray(r["min"], float), np.asarray(r["max"], float)
        if _axis_aligned(R):
            a, b = np.asarray(point(T, lo)), np.asarray(point(T, hi))
            r["min"], r["max"] = _r(np.minimum(a, b)), _r(np.maximum(a, b))
        else:            # turned off the axes: the same box as an oriented box
            c, s = (lo + hi) / 2, hi - lo
            r = {"type": "obox", "center": point(T, c), "normal": vector(T, [0, 0, 1]),
                 "xdir": vector(T, [1, 0, 0]), "size": _r(s)}
        return r
    if t == "sphere":
        r["center"] = point(T, r["center"])
    elif t in ("cylinder", "pipe"):
        r["from"], r["to"] = point(T, r["from"]), point(T, r["to"])
    elif t == "obox":
        r["center"] = point(T, r["center"])
        r["normal"] = vector(T, r["normal"])
        if r.get("xdir") is not None:
            r["xdir"] = vector(T, r["xdir"])
    elif t == "prism":
        r["origin"] = point(T, r["origin"])
        r["normal"] = vector(T, r["normal"])
        r["xdir"] = vector(T, r["xdir"])
        if np.linalg.det(R) < 0:   # mirrored frame: y = n x xdir turns over, so flip local y
            r["tris"] = [[(-c if k % 2 else c) for k, c in enumerate(tri)] for tri in r["tris"]]
    return r


def outline(o, T):
    """A picked face outline {origin, normal, xdir, tris} (2-D triangles in the face frame)."""
    if not o:
        return o
    p = region(dict(o, type="prism"), T)
    p.pop("type")
    return p


def feature(f, T):
    if not isinstance(f, dict) or len(f) != 1:
        return f
    f = copy.deepcopy(f)
    kind, p = next(iter(f.items()))
    p["at"] = point(T, p["at"])
    for k in ("axis", "normal", "xdir"):
        if p.get(k) is not None:
            p[k] = vector(T, p[k])
    if kind in ("bore", "boltCircle") and p.get("axis") is None:
        p["axis"] = vector(T, [0, 0, 1])
    if kind == "pad" and p.get("normal") is None:
        p["normal"] = vector(T, [0, 0, 1])
    return f


def anchor(a, T):
    """A spec anchor: region or feature, loads (N), torques (N m), pressure normal."""
    a = copy.deepcopy(a)
    if "region" in a:
        a["region"] = region(a["region"], T)
    if "feature" in a:
        a["feature"] = feature(a["feature"], T)
    if a.get("loads"):
        a["loads"] = {c: vector(T, v) for c, v in a["loads"].items()}
    if a.get("torques"):
        a["torques"] = {c: moment(T, v) for c, v in a["torques"].items()}
    if a.get("normal") is not None:
        a["normal"] = vector(T, a["normal"])
    if a.get("dofs") and a["dofs"] != "xyz":
        a["dofs"] = _dofs(a["dofs"], T[:3, :3])
    return a


def _dofs(dofs, R):
    """Held directions follow the part when it turns by quarter turns (x held -> y held after 90 deg z)."""
    if not _axis_aligned(R):
        return dofs
    out = set()
    for c in dofs:
        out.add("xyz"[int(np.argmax(np.abs(R[:, "xyz".index(c)])))])
    return "".join(c for c in "xyz" if c in out)


def spec(sp, T, model_too=True):
    """A whole spec: anchors, keep-outs, keeps, box design space, gravity, impact direction. With model_too,
    the model transform is composed in front (the model moves with the regions)."""
    sp = copy.deepcopy(sp)
    sp["anchors"] = [anchor(a, T) for a in sp.get("anchors", [])]
    for k in ("keepOut", "keep"):
        if sp.get(k):
            sp[k] = [region(r, T) for r in sp[k]]
    ds = sp.get("designSpace")
    if isinstance(ds, dict) and ds.get("type") == "box":
        b = region({"type": "box", "min": ds["min"], "max": ds["max"]}, T)
        if b["type"] == "box":
            ds["min"], ds["max"] = b["min"], b["max"]
        else:   # a turned box: keep the bounding box of its corners
            lo, hi = np.asarray(ds["min"], float), np.asarray(ds["max"], float)
            C = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
            C = (T[:3, :3] @ C.T).T + T[:3, 3]
            ds["min"], ds["max"] = _r(C.min(0)), _r(C.max(0))
    if isinstance(sp.get("gravity"), dict):
        sp["gravity"] = {c: vector(T, v) for c, v in sp["gravity"].items()}
    if isinstance(sp.get("symmetry"), dict) and sp["symmetry"].get("planes"):
        sp["symmetry"]["planes"] = [_plane(p, T) for p in sp["symmetry"]["planes"]]
    if model_too and sp.get("model"):
        T0 = matrix(sp.get("modelTransform"))
        Tn = T @ T0
        if is_identity(Tn):
            sp.pop("modelTransform", None)
        else:
            sp["modelTransform"] = [[float(round(v, 12)) + 0.0 for v in row] for row in Tn]
    return sp


def _plane(p, T):
    if isinstance(p, str) or p.get("at") is None:
        return p
    n = _axis(p.get("axis", "x"))
    m = T[:3, :3] @ n
    k = int(np.argmax(np.abs(m)))
    return {"axis": "xyz"[k], "at": float(round(point(T, p["at"])[k], 6))}


# ---------------------------------------------------------------- GUI state (gui.json)

def _dir(d, T):
    """A GUI force direction ('+x', '-z', 'into', 'out', 'custom')."""
    if d in DIRS:
        v = T[:3, :3] @ np.asarray(DIRS[d], float)
        k = int(np.argmax(np.abs(v)))
        if abs(abs(v[k]) - 1) < 1e-9:
            return ("+" if v[k] > 0 else "-") + "xyz"[k], None
        return "custom", v
    return d, None


def gui_item(m, T):
    """One GUI meta item (anchor, keepOut or keep): centre, normal, base region and outline, typed region,
    force directions and torques. Picked face indices stay valid: the mesh keeps its triangle order."""
    m = copy.deepcopy(m)
    if m.get("centre") is not None:
        m["centre"] = point(T, m["centre"])
    if m.get("normal") is not None:
        m["normal"] = vector(T, m["normal"])
    b = m.get("base")
    if b:
        if b.get("region"):
            b["region"] = region(b["region"], T)
        if b.get("outline"):
            b["outline"] = outline(b["outline"], T)
    if m.get("region"):
        m["region"] = region(m["region"], T)
    for c, f in (m.get("forces") or {}).items():
        if not isinstance(f, dict):
            continue
        if f.get("dir") == "custom" and f.get("custom") is not None:
            f["custom"] = vector(T, f["custom"])
            continue
        d, v = _dir(f.get("dir"), T)
        f["dir"] = d
        if v is not None:
            f["custom"] = _r(v * float(f.get("mag") or 0))
    if m.get("torques"):
        m["torques"] = {c: moment(T, v) for c, v in m["torques"].items()}
    return m


def gui(g, T, faces_valid=True):
    g = copy.deepcopy(g or {})
    for k in ("anchors", "keepOut", "keep"):
        if g.get(k):
            g[k] = [gui_item(m, T) for m in g[k]]
            if not faces_valid:
                for m in g[k]:
                    m.pop("faces", None)
    gr = g.get("gravity")
    if isinstance(gr, dict) and gr.get("dir") in DIRS:
        gr["dir"] = _dir(gr["dir"], T)[0]
    return g


def items(sp, g, picks, T, copy_items=False):
    """Move or mirror some items. picks: [{"kind": "anchors"|"keepOut"|"keep", "index": i}].
    copy_items: add the moved items as new items (a mirror copy) and keep the old ones.
    Picked face highlights stay only on items that did not move (a moved item is no longer on those faces)."""
    sp, g = copy.deepcopy(sp), copy.deepcopy(g or {})
    for k in ("anchors", "keepOut", "keep"):
        sp.setdefault(k, [])
        g.setdefault(k, [])
        while len(g[k]) < len(sp[k]):
            g[k].append({})
    names = {a.get("name") for a in sp["anchors"]}
    added = []
    for p in picks:
        k, i = p["kind"], int(p["index"])
        if k not in ("anchors", "keepOut", "keep") or not 0 <= i < len(sp[k]):
            raise TransformError(f"No {k} item number {i + 1}.")
        s_new = anchor(sp[k][i], T) if k == "anchors" else region(sp[k][i], T)
        g_new = gui_item(g[k][i], T)
        g_new.pop("faces", None)
        if copy_items:
            if k == "anchors":
                s_new["name"] = _unique(sp[k][i].get("name", "anchor"), names, "mirror" if np.linalg.det(T[:3, :3]) < 0 else "copy")
                names.add(s_new["name"])
            added.append((k, s_new, g_new))
        else:
            sp[k][i], g[k][i] = s_new, g_new
            if k == "anchors":
                sp[k][i]["name"] = sp[k][i].get("name") or f"anchor{i + 1}"
    for k, s_new, g_new in added:
        sp[k].append(s_new)
        g[k].append(g_new)
    return sp, g


def _unique(base, names, tag):
    n, j = f"{base}-{tag}", 2
    while n in names:
        n, j = f"{base}-{tag}-{j}", j + 1
    return n


def apply_mesh(mesh, T):
    """Move/rotate/mirror a trimesh in place. A mirror turns the triangles inside out, so the winding is
    reversed to keep the outward normals."""
    if is_identity(T):
        return mesh
    mesh.apply_transform(T)
    if mesh.is_watertight and mesh.volume < 0:
        mesh.invert()
    return mesh
