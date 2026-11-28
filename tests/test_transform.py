"""Move / rotate / mirror (anneal.transform), model placement (modelTransform) and design symmetry."""
import numpy as np
import pytest

from anneal import transform as T
from anneal.kernel import make_region


def _pts(n=200, seed=1):
    return np.random.default_rng(seed).uniform(-30, 30, (n, 3))


OPS = [
    [{"move": [3, -2, 5]}],
    [{"rotate": {"axis": "z", "deg": 90, "about": [1, 2, 3]}}],
    [{"rotate": {"axis": [1, 1, 0], "deg": 37}}],
    [{"mirror": {"axis": "x", "at": [4, 0, 0]}}],
    [{"mirror": "y"}, {"rotate": {"axis": "x", "deg": -90}}, {"move": [1, 1, 1]}],
]
REGIONS = [
    {"type": "box", "min": [-5, -4, -3], "max": [6, 2, 9]},
    {"type": "sphere", "center": [1, 2, 3], "r": 7},
    {"type": "cylinder", "from": [0, 0, -5], "to": [3, 4, 10], "r": 4},
    {"type": "pipe", "from": [2, 0, -5], "to": [2, 0, 10], "r": 6, "rIn": 3},
    {"type": "obox", "center": [1, 1, 1], "normal": [0, 0.6, 0.8], "xdir": [1, 0, 0], "size": [8, 5, 3]},
    {"type": "prism", "origin": [2, 1, 0], "normal": [0, 0, 1], "xdir": [1, 0, 0],
     "tris": [[0, 0, 10, 0, 0, 6], [10, 0, 10, 6, 3, 9]], "z0": -2, "z1": 1},
]


@pytest.mark.parametrize("ops", OPS)
@pytest.mark.parametrize("reg", REGIONS)
def test_region_moves_with_the_points(ops, reg):
    """inside(T p) for the moved region == inside(p) for the old one (exact for every region type)."""
    M = T.matrix(ops)
    a, b = make_region(reg), make_region(T.region(reg, M))
    p = _pts()
    q = (M[:3, :3] @ p.T).T + M[:3, 3]
    assert np.allclose(a.sdf(p), b.sdf(q), atol=1e-4)


def test_mirror_and_rotation_matrices():
    M = T.matrix([{"mirror": {"axis": "x", "at": [5, 0, 0]}}])
    assert T.point(M, [7, 1, 2]) == [3, 1, 2]
    assert np.linalg.det(M[:3, :3]) == pytest.approx(-1)
    R = T.matrix([{"rotate": {"axis": "z", "deg": 90}}])
    assert T.point(R, [1, 0, 0]) == [0, 1, 0]
    with pytest.raises(T.TransformError):
        T.matrix([[2, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]])    # scale is refused
    with pytest.raises(T.TransformError):
        T.matrix([{"spin": 3}])


def test_anchor_loads_and_torques_follow_a_mirror():
    M = T.matrix([{"mirror": "x"}])
    a = {"name": "l", "role": "load", "region": {"type": "sphere", "center": [5, 0, 0], "r": 1},
         "loads": {"c": [10, 2, -3]}, "torques": {"c": [1, 2, 3]}}
    b = T.anchor(a, M)
    assert b["region"]["center"] == [-5, 0, 0]
    assert b["loads"]["c"] == [-10, 2, -3]
    assert b["torques"]["c"] == [1, -2, -3]      # pseudovector: -R m
    f = T.anchor({"role": "fixed", "dofs": "x", "region": a["region"]}, T.matrix([{"rotate": {"axis": "z", "deg": 90}}]))
    assert f["dofs"] == "y"


def test_gui_mirror_copy_keeps_the_original():
    sp = {"anchors": [{"name": "bolt-1", "role": "fixed", "region": {"type": "pipe", "from": [10, 0, 0], "to": [10, 0, 5], "r": 3, "rIn": 2}}],
          "keepOut": [{"type": "sphere", "center": [3, 3, 3], "r": 1}], "keep": []}
    g = {"anchors": [{"label": "Hole", "faces": [1, 2], "centre": [10, 0, 2.5], "normal": [0, 0, 1],
                      "forces": {}, "base": {"region": sp["anchors"][0]["region"]}}],
         "keepOut": [{"custom": True, "region": sp["keepOut"][0]}], "keep": []}
    M = T.matrix([{"mirror": {"axis": "x", "at": [0, 0, 0]}}])
    sp2, g2 = T.items(sp, g, [{"kind": "anchors", "index": 0}, {"kind": "keepOut", "index": 0}], M, copy_items=True)
    assert len(sp2["anchors"]) == 2 and sp2["anchors"][0] == sp["anchors"][0]
    assert sp2["anchors"][1]["name"] == "bolt-1-mirror"
    assert sp2["anchors"][1]["region"]["from"] == [-10, 0, 0]
    assert "faces" not in g2["anchors"][1] and g2["anchors"][0]["faces"] == [1, 2]
    assert g2["anchors"][1]["centre"] == [-10, 0, 2.5]
    assert sp2["keepOut"][1]["center"] == [-3, 3, 3]
    sp3, _ = T.items(sp, g, [{"kind": "anchors", "index": 0}], T.matrix([{"move": [0, 0, 1]}]))
    assert len(sp3["anchors"]) == 1 and sp3["anchors"][0]["region"]["to"] == [10, 0, 6]


def test_gui_force_direction_follows_rotation():
    m = {"forces": {"c": {"mag": 50, "dir": "+x"}, "d": {"mag": 5, "dir": "into"}}, "normal": [1, 0, 0]}
    out = T.gui_item(m, T.matrix([{"rotate": {"axis": "z", "deg": 90}}]))
    assert out["forces"]["c"]["dir"] == "+y" and out["forces"]["d"]["dir"] == "into"
    assert out["normal"] == [0, 1, 0]
    out = T.gui_item(m, T.matrix([{"rotate": {"axis": "z", "deg": 45}}]))
    assert out["forces"]["c"]["dir"] == "custom"
    assert np.allclose(out["forces"]["c"]["custom"], [50 / 2 ** 0.5] * 2 + [0], atol=1e-5)


def test_model_transform_moves_the_mesh_and_spec_together():
    """A spec moved with transform.spec() gives the same voxel problem, mirrored."""
    import trimesh
    from anneal.problem import Problem
    import os
    import tempfile
    d = tempfile.mkdtemp()
    m = trimesh.creation.box(extents=[30, 8, 6])
    m.apply_translation([15, 4, 3])
    m.export(os.path.join(d, "bar.stl"))
    spec = {"name": "bar", "model": "bar.stl", "material": {"E": 1000.0, "nu": 0.3, "density": 1.0, "yield": 50.0},
            "resolution": {"voxelMM": 1.0},
            "anchors": [{"name": "wall", "role": "fixed", "region": {"type": "box", "min": [-1, -1, -1], "max": [1, 9, 7]}},
                        {"name": "tip", "role": "load", "region": {"type": "box", "min": [29, -1, -1], "max": [31, 9, 7]},
                         "loads": {"c": [0, 0, -10]}}]}
    M = T.matrix([{"mirror": {"axis": "x", "at": [0, 0, 0]}}])
    sp2 = T.spec(spec, M)
    assert sp2["modelTransform"][0][0] == -1
    p1 = Problem(os.path.join(d, "a.json"), spec=spec, log=lambda *a: None)
    p2 = Problem(os.path.join(d, "b.json"), spec=sp2, log=lambda *a: None)
    assert p2.mesh.is_watertight and p2.mesh.volume > 0
    assert np.allclose(p2.mesh.bounds, [[-30, 0, 0], [0, 8, 6]])
    p1.build(), p2.build()
    assert p1.active.sum() == p2.active.sum()
    assert p1.frozen.sum() == p2.frozen.sum()
    # applying the inverse brings the spec back
    sp3 = T.spec(sp2, np.linalg.inv(M))
    assert "modelTransform" not in sp3
    assert sp3["anchors"] == spec["anchors"]


def _sym_problem(sym):
    from anneal.problem import Problem
    spec = {"name": "s", "designSpace": {"type": "box", "min": [0, 0, 0], "max": [24, 6, 10]},
            "material": {"E": 1000.0, "nu": 0.3, "density": 1.0, "yield": 100.0}, "resolution": {"voxelMM": 1.0},
            "objective": {"minimise": "compliance", "volumeFraction": 0.4},
            "anchors": [{"name": "left", "role": "fixed", "region": {"type": "box", "min": [-1, -1, -1], "max": [1.5, 7, 1.5]}},
                        {"name": "right", "role": "fixed", "dofs": "z", "region": {"type": "box", "min": [22.5, -1, -1], "max": [25, 7, 1.5]}},
                        # off-centre load: without symmetry the design leans to one side
                        {"name": "load", "role": "load", "freezeMM": 1, "region": {"type": "box", "min": [7, -1, 8.5], "max": [10, 7, 11]},
                         "loads": {"c": [0, 0, -10]}}]}
    if sym is not None:
        spec["symmetry"] = sym
    return Problem(spec=spec, log=lambda *a: None).build()


def test_symmetry_grid_is_mirror_symmetric_and_design_follows():
    from anneal.optimize import simp
    p = _sym_problem({"planes": ["x"]})
    assert p.symmetry[0]["at"] == pytest.approx(12.0)
    g = p.grid
    assert g.origin[0] + g.shape[0] * g.h / 2 == pytest.approx(12.0)
    (mx,) = p.symmetry_maps()
    assert np.array_equal(mx[mx], np.arange(g.nelem))
    fixed, F, _ = p.boundary(p.active)
    r = simp(g, p.fill, p.active, p.frozen, fixed, F, p.weights, 1000.0, 0.3, 0.4, iters=12,
             log=lambda *a: None, symmetry=p.symmetry_maps())
    x = r["x"]
    des = p.active & ~p.frozen & p.active[mx] & ~p.frozen[mx]
    assert np.abs(x[des] - x[mx][des]).max() < 1e-9
    assert r["history"][-1]["volumeFraction"] == pytest.approx(0.4, abs=0.02)


def test_symmetry_spec_errors():
    from anneal.problem import SpecError
    with pytest.raises(SpecError):
        _sym_problem({"planes": ["w"]})
    with pytest.raises(SpecError):
        _sym_problem({"planes": ["x", "x"]})
    assert _sym_problem("xy").symmetry[1]["axis"] == 1
