
import numpy as np

from ...core.facade import CoreFacade
from .stroke_skin import _dual_quats, primary_armature

_STILL = 1e-6
CONTACT_STIFFNESS = 1.0
_CONTACT_EDGES = 4.0
_CONTACT_PIECE_SHARE = 0.1
_COVERED = 0.5
_COVER_RATIO = 2.0
_COVER_SAMPLE = 2000
_PLANE_KEEP = 0.5
_FAR_SIDE_EDGES = 8.0
_FAR_SIDE_MIN_EDGES = 0.1
_FAR_SIDE_KEEP = 0.25
_FAR_RAY_STEP = 1e-3
_FAR_RAY_SHIFT = 1e-2

_contacts_cache = None
_far_cache = None
_joined_cache = None


def skinning_matrices(obj, bone_ids, id_to_bone):
    md = primary_armature(obj)
    if md is None:
        return None
    arm = md.object
    pre = arm.matrix_world.inverted() @ obj.matrix_world
    post = pre.inverted()
    ids, mats = [], []
    posed = False
    for b in sorted(bone_ids):
        pb = arm.pose.bones.get(id_to_bone.get(b, ""))
        if pb is None or not pb.bone.use_deform:
            continue
        m = np.array(post @ pb.matrix @ pb.bone.matrix_local.inverted() @ pre, dtype=np.float64)
        posed = posed or np.abs(m - np.eye(4)).max() > _STILL
        ids.append(b)
        mats.append(m[:3].ravel())
    if not posed:
        return None
    return np.asarray(ids, dtype=np.int32), np.ascontiguousarray(np.concatenate(mats))


def skinning_dual(obj, bone_ids, id_to_bone):
    md = primary_armature(obj)
    if md is None or not md.use_deform_preserve_volume:
        return None
    arm = md.object
    pre = arm.matrix_world.inverted() @ obj.matrix_world
    ids, mats, bases = [], [], []
    for b in sorted(bone_ids):
        pb = arm.pose.bones.get(id_to_bone.get(b, ""))
        if pb is None or not pb.bone.use_deform:
            continue
        ids.append(b)
        mats.append(np.array(pb.matrix @ pb.bone.matrix_local.inverted(), dtype=np.float64))
        bases.append(np.array(pb.bone.matrix_local, dtype=np.float64))
    if not ids:
        return None
    q, t, scale, scaled = _dual_quats(np.stack(mats), np.stack(bases))
    pre = np.array(pre, dtype=np.float64)
    return (np.asarray(ids, dtype=np.int32), q, t, scale[:, :3, :], scaled, pre, np.linalg.inv(pre))


def shape_inputs(core_facade, ctx, coords, flat, welds, bind, dab=False):
    from .logic import posed_geometry_flat
    posed = ctx.get("_posed_cache")
    if posed is None:
        posed = ctx["_posed_cache"] = posed_geometry_flat(core_facade, len(coords))
    if not len(posed[0]):
        return None
    origin = ctx.get("_shape_origin")
    if origin is None or origin[0] is not posed:
        obj = core_facade.get_obj()
        origin = ctx["_shape_origin"] = (
            posed, ctx["layer_int"].copy(), skinning_matrices(obj, ctx["id_to_bone"].keys(), ctx["id_to_bone"]),
            core_facade.get_flattened_mask_dict(core_facade.get_active_layer_index()) or {},
            None,
            skinning_dual(obj, ctx["id_to_bone"].keys(), ctx["id_to_bone"]),
        )
    if origin[2] is None:
        return None
    extra = ctx.get("_shape_extra")
    if extra is None or extra[0] is not coords:
        extra = ctx["_shape_extra"] = (coords, _extra_pairs(core_facade, coords))
    extra = extra[1]
    flat = weld_joined_flat(flat, welds)
    obj = core_facade.get_obj()
    to_world = np.array(obj.matrix_world.to_3x3(), dtype=np.float64)
    memory = _brush_memory(ctx, origin[2], to_world) if dab else None
    return {"coords": coords, "flat": flat, "posed": posed[0], "origin": origin[1],
            "matrices": origin[2], "coverage": origin[3], "extra": extra, "dual": origin[5],
            "memory": memory,
            "shown": _shown_selection(ctx, obj.data) if memory is not None else None,
            "bind": bind, "welds": welds, "dab": dab, "layer": ctx["layer_int"],
            "contacts": _layer_contacts(core_facade, coords, welds, bind, to_world),
            "far_sides": _far_sides(core_facade, coords, welds, to_world),
            "to_world": None if np.allclose(to_world, np.eye(3)) else to_world,
            "sheets": _mesh_triangles(obj.data),
            "gateway": core_facade.get_rust_gateway("keep_shape")}


_NO_TRIANGLES = np.empty(0, dtype=np.int64)


def _mesh_triangles(mesh):
    from .brush_tool.brush_logic import mesh_topology
    return np.ascontiguousarray(mesh_topology(mesh).triangles(mesh)[0], dtype=np.int64).ravel()


class _BrushMemory:
    """What a brush's Keep Volume dabs share: each vertex's fitted target, and the spread the dab's
    neighbour pull is measured in. Each dab then lowers one measure of how far the weights are from
    those targets and from smooth, so back-and-forth strokes settle instead of swinging."""

    def __init__(self, matrices, frame):
        ids, flat = matrices
        self.ids, self.flat = np.array(ids, copy=True), np.array(flat, copy=True)
        self.frame = np.array(frame, copy=True)
        self.targets = {}
        self.tie = 0.0
        self.stroke = None
        self.pressed = {}

    def fits(self, matrices, frame):
        ids, flat = matrices
        return (np.array_equal(self.ids, ids) and np.array_equal(self.flat, flat)
                and np.array_equal(self.frame, frame))


def _brush_memory(ctx, matrices, frame):
    memory = ctx.get("_brush_memory")
    if memory is None or not memory.fits(matrices, frame):
        memory = ctx["_brush_memory"] = _BrushMemory(matrices, frame)
    return memory


_SHOWN_LIMIT = 5000


def _shown_selection(ctx, mesh):
    cached = ctx.get("_shown_selection")
    if cached is None or cached[0] is not ctx["layer_int"]:
        from . import mesh_flags
        hidden = mesh_flags.vertex_hide(mesh)
        shown = np.flatnonzero(~hidden).astype(np.int64)
        cached = ctx["_shown_selection"] = (
            ctx["layer_int"], shown if hidden.any() and 0 < len(shown) <= _SHOWN_LIMIT else None)
    return cached[1]


def _blend_to_press(shape, diff, write, locks_id, share, affected):
    dv, db, dw = _columns(diff)
    written = np.fromiter(write, dtype=np.int64, count=len(write))
    free = np.intersect1d(dv, written)
    amounts = _amounts(share, free)
    free, amounts = free[amounts > 0.0], amounts[amounts > 0.0]
    if not len(free):
        return diff
    memory = shape["memory"]
    if memory.stroke is not shape["layer"]:
        shown = shape["shown"].tolist()
        start = CoreFacade.layer_slice(shape["layer"], shown, ascending=True)
        pressed = shape["press"](shown)
        memory.stroke, memory.pressed = shape["layer"], {
            v: pressed[v] if v in pressed else start.get(v, {}) for v in shown}
    pressed = memory.pressed
    free = np.fromiter((v for v in free.tolist() if pressed.get(v)), dtype=np.int64)
    if not len(free):
        return diff
    amounts = _amounts(share, free)
    before = _columns(CoreFacade.layer_slice(shape["layer"], free.tolist(), ascending=True))
    tv, tb, tw = _columns({v: pressed[v] for v in free.tolist()})
    out_v, out_b, out_w = _blend(tv, tb, tw, before, amounts[np.searchsorted(free, np.unique(tv))])
    if affected:
        out_v, out_b, out_w = _held_bones_only(out_v, out_b, out_w, (dv, db, dw), locks_id)
    kept = ~np.isin(dv, free)
    v, b, w = (np.concatenate([dv[kept], out_v]), np.concatenate([db[kept], out_b]),
               np.concatenate([dw[kept], out_w]))
    return CoreFacade.coo_to_layer(*_join_seams(shape, write, locks_id, v, b, w))


def forget_brush_memory(ctx):
    ctx.pop("_brush_memory", None)


def _frames(corners):
    t = corners[:, 1] - corners[:, 0]
    n = np.cross(t, corners[:, 2] - corners[:, 0])
    t /= np.maximum(np.linalg.norm(t, axis=1, keepdims=True), 1e-300)
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-300)
    return np.stack([t, np.cross(n, t), n], axis=1)


def pieces_beneath(near, sizes, depths):
    out = {}
    for (p, q), count in near.items():
        cover = count / sizes[p]
        back = near.get((q, p), 0) / sizes[q]
        if cover >= _COVERED and cover >= _COVER_RATIO * back:
            lies_on = True
        elif back >= _COVERED and back >= _COVER_RATIO * cover:
            lies_on = False
        else:
            lies_on = p in depths and q in depths and depths[q] < depths[p]
        if lies_on:
            out.setdefault(p, set()).add(q)
    return out


class LayerContacts:
    """Each vertex of a piece bound at rest to the nearest point on the surface of a piece it lies on,
    on either side of it (a piece may sit partly sunk into the one beneath), with its offset in that
    triangle's frame. Found in world space, since a non-uniform object scale changes which surface
    is nearest, and per vertex when first asked."""

    def __init__(self, rest_local, tris, pieces, depths, to_world, beneath=None):
        self.rest = rest_local @ to_world.T
        self.tris = tris
        self.pieces = pieces
        lengths = np.linalg.norm(self.rest[tris] - self.rest[np.roll(tris, 1, axis=1)], axis=2)
        edges = float(np.median(lengths)) if lengths.size else 0.0
        ids, inverse = np.unique(pieces, return_inverse=True)
        lo = np.full((len(ids), 3), np.inf)
        hi = np.full((len(ids), 3), -np.inf)
        np.minimum.at(lo, inverse, self.rest)
        np.maximum.at(hi, inverse, self.rest)
        reach = np.maximum(_CONTACT_EDGES * edges, _CONTACT_PIECE_SHARE * np.linalg.norm(hi - lo, axis=1))
        self.reach = reach[inverse]
        if beneath is None:
            beneath = pieces_beneath(self._near(ids, inverse, lo, hi, reach), dict(zip(ids.tolist(), np.bincount(inverse).tolist())), depths)
        self.beneath = beneath
        self._tri_piece = pieces[tris[:, 0]]
        self._trees = {}
        self._found = {}

    def _near(self, ids, inverse, lo, hi, reach):
        from mathutils import Vector
        from mathutils.kdtree import KDTree
        members = [np.flatnonzero(inverse == i) for i in range(len(ids))]
        trees = []
        for verts in members:
            tree = KDTree(len(verts))
            for v in verts.tolist():
                tree.insert(Vector(self.rest[v]), v)
            tree.balance()
            trees.append(tree)
        pick = np.random.default_rng(0)
        near = {}
        for i, verts in enumerate(members):
            sample = verts if len(verts) <= _COVER_SAMPLE else np.sort(pick.choice(verts, _COVER_SAMPLE, replace=False))
            points = [Vector(c) for c in self.rest[sample]]
            for j in range(len(ids)):
                within = min(reach[i], reach[j])
                if j == i or (lo[j] > hi[i] + within).any() or (hi[j] < lo[i] - within).any():
                    continue
                count = sum(1 for c in points if trees[j].find(c)[2] <= within)
                if count:
                    near[int(ids[i]), int(ids[j])] = count * len(verts) / len(sample)
        return near

    def _tree(self, piece):
        tree = self._trees.get(piece)
        if tree is None:
            from mathutils import Vector
            from mathutils.bvhtree import BVHTree
            ids = np.flatnonzero(np.isin(self._tri_piece, list(self.beneath.get(piece, ()))))
            bvh = BVHTree.FromPolygons([Vector(c) for c in self.rest], self.tris[ids].tolist()) if len(ids) else None
            tree = self._trees[piece] = (bvh, ids)
        return tree

    def _find(self, v):
        bvh, ids = self._tree(int(self.pieces[v]))
        if bvh is None:
            return None
        from mathutils import Vector
        loc, _n, at, dist = bvh.find_nearest(Vector(self.rest[v]), float(self.reach[v]))
        if loc is None:
            return None
        tri = self.tris[ids[at]]
        corners = self.rest[tri]
        bary = self._bary(tri, loc)
        offset = _frames(corners[None])[0] @ (self.rest[v] - bary @ corners)
        stiffness = CONTACT_STIFFNESS * (1.0 - dist / self.reach[v]) ** 2
        side = 1.0 if offset[2] >= 0.0 else -1.0
        planes = [(tri, bary, side, _PLANE_KEEP * abs(offset[2]))]
        away = self.rest[v] - np.asarray(loc)
        length = float(np.linalg.norm(away))
        if length > 1e-12:
            direction = Vector(away / length)
            hit = bvh.ray_cast(Vector(self.rest[v]), direction, float(self.reach[v]))
            if hit[0] is not None:
                far = self.tris[ids[hit[2]]]
                normal = _frames(self.rest[far][None])[0][2]
                gap = float((self.rest[v] - np.asarray(hit[0])) @ normal)
                planes.append((far, self._bary(far, hit[0]), 1.0 if gap >= 0.0 else -1.0, _PLANE_KEEP * abs(gap)))
        return tri, bary, offset, stiffness, planes

    def _bary(self, tri, point):
        corners = self.rest[tri]
        edge = np.stack([corners[1] - corners[0], corners[2] - corners[0]], axis=1)
        uv = np.linalg.lstsq(edge, np.asarray(point) - corners[0], rcond=None)[0]
        return np.array([1.0 - uv.sum(), uv[0], uv[1]])

    def of(self, verts):
        found = self._found
        rows = []
        for v in verts.tolist():
            if v not in found:
                found[v] = self._find(v)
            if found[v] is not None:
                rows.append((v, *found[v]))
        if not rows:
            return None
        v, tri, bary, off, stiff, planes = zip(*rows)
        flat = [(u, *plane) for u, own in zip(v, planes) for plane in own]
        pv, ptri, pbary, pside, pkeep = zip(*flat)
        return (np.asarray(v, dtype=np.int64), np.asarray(tri, dtype=np.int64), np.asarray(bary),
                np.asarray(off), np.asarray(stiff, dtype=np.float64),
                (np.asarray(pv, dtype=np.int64), np.asarray(ptri, dtype=np.int64), np.asarray(pbary),
                 np.asarray(pside), np.asarray(pkeep)))


def _layer_contacts(core_facade, coords, welds, bind, to_world):
    global _contacts_cache
    from .brush_tool.brush_logic import (build_reach_graph, layer_depths, mesh_topology, rest_array,
                                         rest_key, weld_joined_pieces)
    if not bind:
        return None
    key = (rest_key(coords), to_world.tobytes())
    cached = _contacts_cache
    if cached is not None and cached[0] is bind and cached[1] == key:
        return cached[2]
    mesh = core_facade.get_obj().data
    count = len(coords)
    piece_of = weld_joined_pieces(build_reach_graph(core_facade, coords).piece_of, welds, count)[0]
    pieces = np.fromiter(map(piece_of, range(count)), dtype=np.int64, count=count)
    contacts = None
    if len(np.unique(pieces)) > 1:
        tris = np.asarray(mesh_topology(mesh).triangles(mesh)[0], dtype=np.int64).reshape(-1, 3)
        contacts = LayerContacts(rest_array(coords).reshape(-1, 3), tris, pieces,
                                 layer_depths(bind, piece_of, coords, mesh), to_world)
        if not contacts.beneath:
            contacts = None
    _contacts_cache = (bind, key, contacts)
    return contacts


def _contact_goals(shape, free):
    contacts = shape.get("contacts")
    found = contacts.of(free) if contacts is not None else None
    if found is None:
        return None
    verts, tri, bary, offset, stiffness, walls = found
    return (verts, tri, bary, offset, stiffness), walls


class FarSides:
    """Each vertex of a closed piece bound to its piece's surface straight behind it at rest, which
    the fit keeps it in front of so a tight bend cannot crush the piece through itself."""

    def __init__(self, rest_world, tris, pieces, welds):
        self.rest = rest_world
        self.tris = tris
        self.pieces = pieces
        n = len(rest_world)
        rep = np.arange(n)
        for v, r in (welds or {}).items():
            rep[v] = r
        tri_piece = pieces[tris[:, 0]]
        edges = np.sort(rep[np.concatenate([tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]])], axis=1)
        keys, counts = np.unique(edges[:, 0] * n + edges[:, 1], return_counts=True)
        open_pieces = set(np.unique(pieces[keys[counts == 1] // n]).tolist())
        corners = rest_world[tris]
        volume = np.einsum("ij,ij->i", corners[:, 0], np.cross(corners[:, 1], corners[:, 2]))
        ids, inverse = np.unique(tri_piece, return_inverse=True)
        per_piece = np.bincount(inverse, weights=volume, minlength=len(ids))
        self.side = {int(p): (1.0 if vol > 0.0 else -1.0) for p, vol in zip(ids, per_piece)
                     if int(p) not in open_pieces and vol != 0.0}
        self.tri_side = np.array([self.side.get(int(p), 0.0) for p in tri_piece])
        self.vert_side = np.array([self.side.get(int(p), 0.0) for p in pieces])
        lengths = np.linalg.norm(corners - np.roll(corners, 1, axis=1), axis=2)
        self.edge = float(np.median(lengths)) if lengths.size else 0.0
        self.normal = _frames(corners)[:, 2] * self.tri_side[:, None]
        self.vertex_normal = np.zeros_like(rest_world)
        for k in range(3):
            np.add.at(self.vertex_normal, tris[:, k], self.normal)
        self.found = np.where(self.vert_side != 0.0, -2, -1)
        self.at = np.zeros((n, 3))
        self.gap = np.zeros(n)
        self._tree = None

    def _look(self, verts, neighbours):
        from mathutils import Vector
        from mathutils.bvhtree import BVHTree
        if self._tree is None:
            live = np.flatnonzero(self.tri_side != 0.0)
            self._tree = (BVHTree.FromPolygons([Vector(c) for c in self.rest], self.tris[live].tolist()), live,
                          [tuple(t) for t in self.tris[live].tolist()])
        tree, live, corners = self._tree
        normal = self.vertex_normal[verts]
        length = np.linalg.norm(normal, axis=1)
        normal = normal / np.maximum(length, 1e-300)[:, None]
        across = np.cross(normal, np.where(np.abs(normal[:, :1]) < 0.9, [[1.0, 0.0, 0.0]], [[0.0, 1.0, 0.0]]))
        across /= np.maximum(np.linalg.norm(across, axis=1), 1e-300)[:, None]
        step = _FAR_RAY_STEP * self.edge
        shift = _FAR_RAY_SHIFT * self.edge
        reach = _FAR_SIDE_EDGES * self.edge
        pieces = self.pieces.tolist()
        hit_tri = np.full(len(verts), -1)
        hit_at = np.zeros((len(verts), 3))
        for i, v in enumerate(verts.tolist()):
            if length[i] <= 0.0:
                continue
            skip = set(neighbours(v))
            skip.add(v)
            piece = pieces[v]
            back = Vector(-normal[i])
            for start in (self.rest[v], self.rest[v] + across[i] * shift,
                          self.rest[v] + np.cross(normal[i], across[i]) * shift):
                origin = Vector(start) + back * step
                left = reach
                while left > 0.0:
                    loc, _n, t, dist = tree.ray_cast(origin, back, left)
                    if loc is None:
                        break
                    tri = corners[t]
                    if pieces[tri[0]] == piece and v not in tri and skip.isdisjoint(tri):
                        hit_tri[i], hit_at[i] = live[t], loc
                        break
                    origin = loc + back * step
                    left -= dist + step
                if hit_tri[i] >= 0:
                    break
        hit = hit_tri >= 0
        self.found[verts] = np.where(hit, hit_tri, -1)
        if not hit.any():
            return
        verts, tri, at = verts[hit], self.tris[hit_tri[hit]], hit_at[hit]
        c = self.rest[tri]
        e1, e2, d = c[:, 1] - c[:, 0], c[:, 2] - c[:, 0], at - c[:, 0]
        d11, d12, d22 = (np.einsum("ij,ij->i", x, y) for x, y in ((e1, e1), (e1, e2), (e2, e2)))
        d31, d32 = np.einsum("ij,ij->i", d, e1), np.einsum("ij,ij->i", d, e2)
        den = np.maximum(d11 * d22 - d12 * d12, 1e-300)
        u, w = (d22 * d31 - d12 * d32) / den, (d11 * d32 - d12 * d31) / den
        self.at[verts] = np.stack([1.0 - u - w, u, w], axis=1)
        self.gap[verts] = np.einsum("ij,ij->i", self.rest[verts] - at, -self.normal[hit_tri[hit]])

    def walls(self, free, neighbours):
        unknown = free[self.found[free] == -2]
        if len(unknown):
            self._look(unknown, neighbours)
        verts = free[self.found[free] >= 0]
        verts = verts[self.gap[verts] > _FAR_SIDE_MIN_EDGES * self.edge]
        if not len(verts):
            return None
        return (verts, self.tris[self.found[verts]], self.at[verts], -self.vert_side[verts],
                _FAR_SIDE_KEEP * self.gap[verts])


def _far_sides(core_facade, coords, welds, to_world):
    global _far_cache
    from .brush_tool.brush_logic import build_reach_graph, mesh_topology, rest_array, rest_key, weld_joined_pieces
    key = (rest_key(coords), to_world.tobytes())
    cached = _far_cache
    if cached is not None and cached[0] == key and cached[1] is welds:
        return cached[2]
    mesh = core_facade.get_obj().data
    count = len(coords)
    piece_of = weld_joined_pieces(build_reach_graph(core_facade, coords).piece_of, welds, count)[0]
    pieces = np.fromiter(map(piece_of, range(count)), dtype=np.int64, count=count)
    tris = np.asarray(mesh_topology(mesh).triangles(mesh)[0], dtype=np.int64).reshape(-1, 3)
    found = FarSides(rest_array(coords).reshape(-1, 3) @ to_world.T, tris, pieces, welds) if len(tris) else None
    if found is not None and not found.side:
        found = None
    _far_cache = (key, welds, found)
    return found


def _far_walls(shape, free):
    found = shape.get("far_sides")
    if found is None:
        return None
    _rest, offsets, targets = shape["flat"]
    return found.walls(free, lambda v: targets[offsets[v]:offsets[v + 1]].tolist())


def _world_inputs(shape, rest_flat):
    to_world = shape["to_world"]
    ids, flat = shape["matrices"]
    if to_world is None:
        return rest_flat, shape["posed"], ids, flat
    cached = shape.get("_world")
    if cached is None:
        back = np.linalg.inv(to_world)
        m = np.asarray(flat, dtype=np.float64).reshape(-1, 3, 4)
        world = np.concatenate([to_world @ m[:, :, :3] @ back, (to_world @ m[:, :, 3:])], axis=2)
        cached = shape["_world"] = (
            (np.asarray(rest_flat, dtype=np.float64).reshape(-1, 3) @ to_world.T).ravel(),
            (np.asarray(shape["posed"], dtype=np.float64).reshape(-1, 3) @ to_world.T).ravel(),
            np.ascontiguousarray(world.reshape(-1)),
        )
    return cached[0], cached[1], ids, cached[2]


def _dual_inputs(shape):
    dual = shape.get("dual")
    if dual is None:
        return (np.empty(0, dtype=np.int32), np.empty(0), np.empty(0), np.empty(0), np.empty(0),
                np.empty(0), np.empty(0))
    ids, q, t, scale, scaled, pre, post = dual
    world = np.eye(4)
    if shape["to_world"] is not None:
        world[:3, :3] = shape["to_world"]
    to_arm = pre @ np.linalg.inv(world)
    from_arm = world @ post
    flat = lambda a: np.ascontiguousarray(np.asarray(a, dtype=np.float64).ravel())
    return (ids, flat(q), flat(t), flat(scale), flat(np.asarray(scaled, dtype=np.float64)),
            flat(to_arm[:3]), flat(from_arm[:3]))


def _extra_pairs(core_facade, coords):
    from .brush_tool.brush_logic import shell_pairs
    a, b = shell_pairs(core_facade, coords, core_facade.get_obj().data)
    return np.ascontiguousarray(a, dtype=np.int64), np.ascontiguousarray(b, dtype=np.int64)


def weld_joined_flat(flat, welds):
    global _joined_cache
    if not welds:
        return flat
    rest, offsets, targets = flat
    cached = _joined_cache
    if cached is not None and cached[0] is offsets and cached[1] is welds:
        return rest, cached[2], cached[3]
    n = len(offsets) - 1
    rep = np.arange(n, dtype=np.int64)
    copies = np.fromiter((v for v in welds if v < n), dtype=np.int64)
    rep[copies] = np.fromiter((welds[v] for v in copies.tolist()), dtype=np.int64, count=len(copies))
    heads = np.repeat(np.arange(n, dtype=np.int64), np.diff(offsets))
    a, b = rep[heads], rep[targets]
    keep = a != b
    key = np.unique(a[keep] * n + b[keep])
    a, b = key // n, key % n
    joined_offsets = np.zeros(n + 1, dtype=np.int64)
    np.cumsum(np.bincount(a, minlength=n), out=joined_offsets[1:])
    joined_targets = np.ascontiguousarray(b, dtype=np.int64)
    _joined_cache = (offsets, welds, joined_offsets, joined_targets)
    return rest, joined_offsets, joined_targets


def _bound_pairs(shape, free):
    from .brush_tool.brush_logic import _bind_pairs
    if not shape["bind"]:
        return None
    a, b = _bind_pairs(shape["bind"], shape["coords"])
    keep = np.isin(a, free) & np.isin(b, free)
    return (a[keep], b[keep]) if keep.any() else None


def _coverage(shape, verts):
    flattened = shape["coverage"]
    if not flattened:
        return np.ones(len(verts))
    get = flattened.get
    return np.fromiter((float(get(v, 0.0)) for v in verts.tolist()), dtype=np.float64, count=len(verts))


def _grow(verts, offsets, targets):
    starts = offsets[verts]
    lengths = offsets[verts + 1] - starts
    skip = np.concatenate(([0], np.cumsum(lengths)[:-1]))
    return np.union1d(verts, targets[np.repeat(starts - skip, lengths) + np.arange(int(lengths.sum()))])


def _columns(rows):
    coo = getattr(rows, "coo", None)
    if coo is None:
        coo = CoreFacade.layer_to_coo(rows)
    v, b, w = (np.asarray(x) for x in coo)
    keep = v >= 0
    return v[keep].astype(np.int64), b[keep].astype(np.int32), w[keep].astype(np.float64)


def pull_to_shape(shape, diff, write, locks_id, share, affected=False):
    memory = shape.get("memory")
    if memory is not None and shape.get("shown") is not None and shape.get("press") is not None:
        return _blend_to_press(shape, diff, write, locks_id, share, affected)
    dv, db, dw = _columns(diff)
    written = np.fromiter(write, dtype=np.int64, count=len(write))
    free = np.intersect1d(dv, written)
    riders = _riders(shape["welds"], free)
    with_riders = free
    onto = None
    if riders:
        free = free[~np.isin(free, np.fromiter(riders, dtype=np.int64, count=len(riders)))]
        onto = np.arange(len(shape["flat"][1]) - 1, dtype=np.int64)
        onto[np.fromiter(riders, dtype=np.int64)] = np.fromiter(riders.values(), dtype=np.int64)
    amounts = _amounts(share, free)
    free = free[amounts > 0.0]
    amounts = amounts[amounts > 0.0]
    if not len(free):
        return diff
    top = float(amounts.max())
    rest_flat, offsets, targets = shape["flat"]
    around = _grow(_grow(free, offsets, targets), offsets, targets)
    contact = _contact_goals(shape, free)
    far = _far_walls(shape, free)
    none = np.empty(0, dtype=np.int64)
    if contact is None:
        contact = ((none, none, none, none, none), (none, none, none, none, none))
    if far is not None:
        contact = (contact[0], tuple(np.concatenate([a, b]) if len(a) else b for a, b in zip(contact[1], far)))
    if len(contact[0][0]) or len(contact[1][0]):
        around = np.union1d(around, np.union1d(contact[0][1].ravel(), contact[1][1].ravel()))
    before = _columns(CoreFacade.layer_slice(shape["layer"], around.tolist(), ascending=True))
    origin = _columns(CoreFacade.layer_slice(shape["origin"], around.tolist(), ascending=True))
    if memory is not None:
        mine = np.isin(before[0], free)
        after = before[0][mine], before[1][mine], before[2][mine]
    else:
        mine = np.isin(dv, free)
        after = dv[mine], db[mine], dw[mine]
    heads, tails = shape["extra"]
    bound = _bound_pairs(shape, with_riders)
    if bound is not None:
        heads, tails = np.concatenate([heads, bound[0]]), np.concatenate([tails, bound[1]])
    if onto is not None:
        heads, tails = onto[heads], onto[tails]
        apart = heads != tails
        heads, tails = heads[apart], tails[apart]
    locked = [b for b, is_locked in locks_id.items() if is_locked]
    as_i64 = lambda x: np.ascontiguousarray(x, dtype=np.int64)
    as_f64 = lambda x: np.ascontiguousarray(x, dtype=np.float64)
    rest_w, posed_w, bone_ids, matrices = _world_inputs(shape, rest_flat)
    (cv, ctri, cbary, coffset, cw), (wv, wtri, wbary, wside, wkeep) = contact
    sheets = shape.get("sheets", _NO_TRIANGLES)
    if onto is not None:
        ctri, wtri, sheets = onto[np.asarray(ctri, dtype=np.int64)], onto[np.asarray(wtri, dtype=np.int64)], onto[sheets]
    kept = memory.targets if memory is not None else {}
    fixed = [v for v in around.tolist() if v in kept]
    fixed_at = np.array([kept[v] for v in fixed], dtype=np.float64).reshape(-1, 3)
    out_v, out_b, out_w, fitted_v, fitted_at, tie = shape["gateway"].call(
        "rust_keep_shape", as_f64(rest_w), as_f64(posed_w), as_i64(offsets), as_i64(targets),
        as_i64(heads), as_i64(tails), as_i64(free), *before, *after, *origin,
        around, _coverage(shape, around), bone_ids, matrices, locked, top, bool(shape.get("dab")),
        as_i64(cv), as_i64(ctri).ravel(), as_f64(cbary).ravel(), as_f64(coffset).ravel(), as_f64(cw),
        as_i64(wv), as_i64(wtri).ravel(), as_f64(wbary).ravel(), as_f64(wside), as_f64(wkeep),
        as_i64(fixed), as_f64(fixed_at).ravel(), *_dual_inputs(shape), memory.tie if memory is not None else 0.0,
        sheets,
    )
    if memory is not None:
        kept.update(zip(fitted_v, np.asarray(fitted_at, dtype=np.float64).reshape(-1, 3)))
        if memory.tie <= 0.0:
            memory.tie = float(tie)
    out_v = np.asarray(out_v, dtype=np.int64)
    out_b, out_w = np.asarray(out_b, dtype=np.int32), np.asarray(out_w, dtype=np.float64)
    if not len(out_v):
        return diff
    if affected:
        out_v, out_b, out_w = _held_bones_only(out_v, out_b, out_w, (dv, db, dw), locks_id)
    if amounts.min() < top:
        out_v, out_b, out_w = _blend(out_v, out_b, out_w, before,
                                     amounts[np.searchsorted(free, np.unique(out_v))] / top)
    if riders:
        out_v, out_b, out_w = _ride(riders, out_v, out_b, out_w)
    kept = ~np.isin(dv, out_v)
    v, b, w = (np.concatenate([dv[kept], out_v]), np.concatenate([db[kept], out_b]),
               np.concatenate([dw[kept], out_w]))
    return CoreFacade.coo_to_layer(*_join_seams(shape, write, locks_id, v, b, w))


def _riders(welds, free):
    if not welds:
        return {}
    in_free = set(free.tolist())
    return {v: r for v, r in welds.items() if v != r and v in in_free and r in in_free}


def _ride(riders, v, b, w):
    keep = ~np.isin(v, np.fromiter(riders, dtype=np.int64, count=len(riders)))
    v, b, w = v[keep], b[keep], w[keep]
    order = np.argsort(v, kind="stable")
    v, b, w = v[order], b[order], w[order]
    copy_v, copy_b, copy_w = [v], [b], [w]
    for u, r in riders.items():
        lo, hi = np.searchsorted(v, r), np.searchsorted(v, r, side="right")
        copy_v.append(np.full(hi - lo, u, dtype=np.int64))
        copy_b.append(b[lo:hi])
        copy_w.append(w[lo:hi])
    return np.concatenate(copy_v), np.concatenate(copy_b), np.concatenate(copy_w)


def _amounts(share, verts):
    if isinstance(share, dict):
        get = share.get
        out = np.fromiter((float(get(v, 0.0)) for v in verts.tolist()), dtype=np.float64, count=len(verts))
    else:
        out = np.full(len(verts), float(share))
    return np.clip(out, 0.0, 1.0)


def _held_bones_only(v, b, w, before, locks_id):
    bv, bb, _bw = before
    key = v * (1 << 32) + b.astype(np.int64)
    held = np.isin(key, bv * (1 << 32) + bb.astype(np.int64))
    locked = np.isin(b, [k for k, is_locked in locks_id.items() if is_locked])
    keep = held | locked
    rows, at = np.unique(v, return_inverse=True)
    free_total = np.bincount(at, weights=np.where(locked, 0.0, w), minlength=len(rows))
    kept_total = np.bincount(at, weights=np.where(keep & ~locked, w, 0.0), minlength=len(rows))
    scale = np.divide(free_total, kept_total, out=np.zeros_like(free_total), where=kept_total > 1e-12)
    w = np.where(locked, w, w * scale[at])
    return v[keep], b[keep], w[keep]


def _blend(v, b, w, before, factors):
    bv, bb, bw = before
    rows = np.unique(v)
    mine = np.isin(bv, rows)
    allv = np.concatenate([v, bv[mine]])
    allb = np.concatenate([b, bb[mine]])
    at = np.searchsorted(rows, allv)
    f = factors[at]
    allw = np.concatenate([w, bw[mine]]) * np.concatenate([f[:len(v)], 1.0 - f[len(v):]])
    key = allv * (1 << 32) + allb.astype(np.int64)
    keys, inverse = np.unique(key, return_inverse=True)
    summed = np.bincount(inverse, weights=allw, minlength=len(keys))
    live = summed > 1e-12
    return (keys[live] >> 32).astype(np.int64), (keys[live] & 0xFFFFFFFF).astype(np.int32), summed[live]


def _join_seams(shape, write, locks_id, v, b, w):
    from .logic import weld_mean_diff, weld_members
    welds = shape["welds"]
    if not welds:
        return v, b, w
    seam = [u for group in weld_members(welds).values() if len(group) > 1
            and all(u in write for u in group) for u in group]
    seam = np.asarray(seam, dtype=np.int64)
    on_seam = np.isin(v, seam)
    if not on_seam.any():
        return v, b, w
    rows = {}
    for u, bone, x in zip(v[on_seam].tolist(), b[on_seam].tolist(), w[on_seam].tolist()):
        rows.setdefault(u, {})[bone] = x
    layer = shape["layer"]
    weld_mean_diff(rows, welds, write, lambda u: layer.get(u, {}), locks_id)
    keep = ~np.isin(v, np.fromiter(rows, dtype=np.int64, count=len(rows)))
    pairs = [(u, bone, x) for u, row in rows.items() for bone, x in row.items()]
    return (np.concatenate([v[keep], np.fromiter((p[0] for p in pairs), dtype=np.int64, count=len(pairs))]),
            np.concatenate([b[keep], np.fromiter((p[1] for p in pairs), dtype=np.int32, count=len(pairs))]),
            np.concatenate([w[keep], np.fromiter((p[2] for p in pairs), dtype=np.float64, count=len(pairs))]))
