
import numpy as np

MAX_RINGS = 8


def vertex_rings(n, edges, anchored):
    edges = np.asarray(edges, dtype=np.int64).reshape(-1, 2)
    src = np.concatenate((edges[:, 0], edges[:, 1]))
    dst = np.concatenate((edges[:, 1], edges[:, 0]))
    ring = np.full(n, -1, dtype=np.int64)
    ring[np.asarray(anchored, dtype=bool)] = 0
    for r in range(1, MAX_RINGS + 1):
        hit = (ring[src] == r - 1) & (ring[dst] == -1)
        if not hit.any():
            break
        ring[dst[hit]] = r
    return ring, src, dst


def _earlier_pairs(ring, src, dst, r):
    keep = (ring[dst] == r) & (ring[src] >= 0) & (ring[src] < r)
    return dst[keep], src[keep]


def spread_values(ring, src, dst, values):
    out = np.asarray(values, dtype=np.float64).copy()
    for r in range(1, int(ring.max(initial=0)) + 1):
        v, u = _earlier_pairs(ring, src, dst, r)
        if not len(v):
            continue
        count = np.bincount(v, minlength=len(out))
        total = np.bincount(v, weights=out[u], minlength=len(out))
        at = np.flatnonzero(ring == r)
        out[at] = total[at] / np.maximum(count[at], 1)
    return out


def _csr(n, verts):
    order = np.argsort(verts, kind="stable")
    indptr = np.zeros(n + 1, dtype=np.int64)
    np.add.at(indptr, verts + 1, 1)
    return order, np.cumsum(indptr)


def _gather(indptr, sources):
    starts = indptr[sources]
    counts = indptr[sources + 1] - starts
    pair = np.repeat(np.arange(len(sources)), counts)
    offset = np.arange(counts.sum()) - np.repeat(np.cumsum(counts) - counts, counts)
    return pair, starts[pair] + offset


def gather_rows(targets, source_of, n_sources, verts, keys, weights):
    verts = np.asarray(verts, dtype=np.int64)
    keys = np.asarray(keys, dtype=np.int64)
    weights = np.asarray(weights, dtype=np.float64)
    targets = np.asarray(targets, dtype=np.int64)
    order, indptr = _csr(n_sources, verts)
    pair, position = _gather(indptr, np.asarray(source_of, dtype=np.int64)[targets])
    entry = order[position]
    return targets[pair], keys[entry], weights[entry]


def spread_rows(ring, src, dst, verts, keys, weights):
    n = len(ring)
    verts = np.asarray(verts, dtype=np.int64)
    keys = np.asarray(keys, dtype=np.int64)
    weights = np.asarray(weights, dtype=np.float64)
    for r in range(1, int(ring.max(initial=0)) + 1):
        v, u = _earlier_pairs(ring, src, dst, r)
        if not len(v):
            continue
        order, indptr = _csr(n, verts)
        has = (indptr[u + 1] - indptr[u]) > 0
        v, u = v[has], u[has]
        if not len(v):
            continue
        holders = np.bincount(v, minlength=n)
        pair, position = _gather(indptr, u)
        entry = order[position]
        span = int(keys.max()) + 1
        cell, inverse = np.unique(v[pair] * span + keys[entry], return_inverse=True)
        summed = np.bincount(inverse, weights=weights[entry], minlength=len(cell))
        cell_v, cell_k = np.divmod(cell, span)
        verts = np.concatenate((verts, cell_v))
        keys = np.concatenate((keys, cell_k))
        weights = np.concatenate((weights, summed / holders[cell_v]))
    return verts, keys, weights


_V, _E, _F = 0, 1, 2
_PATTERN = np.array([_V, _E, _F, _E], dtype=np.int8)


def _label_quads(n, quads, seeds):
    label = np.full(n, -1, dtype=np.int8)
    label[seeds] = _V
    offsets = np.arange(4)
    while True:
        known = label[quads]
        has_v = known == _V
        has_f = known == _F
        start = np.where(has_v.any(axis=1), has_v.argmax(axis=1), (has_f.argmax(axis=1) + 2) % 4)
        found = has_v.any(axis=1) | has_f.any(axis=1)
        expected = _PATTERN[(offsets[None, :] - start[:, None]) % 4]
        if np.any(found[:, None] & (known >= 0) & (known != expected)):
            return None
        todo = found[:, None] & (known < 0)
        if not todo.any():
            break
        label[quads[todo]] = expected[todo]
    if not found.all():
        return None
    if np.any(label[quads] != expected):
        return None
    return label, start


def _coarser_quads(quads, label, start):
    rows = np.arange(len(quads))
    f_of = quads[rows, (start + 2) % 4]
    ea = quads[rows, (start + 3) % 4]
    v = quads[rows, start]
    eb = quads[rows, (start + 1) % 4]
    order = np.argsort(f_of, kind="stable")
    counts = np.bincount(f_of, minlength=len(label))[np.flatnonzero(label == _F)]
    if len(counts) * 4 != len(quads) or np.any(counts != 4):
        return None
    out = np.empty((len(counts), 4), dtype=np.int64)
    for i, group in enumerate(order.reshape(-1, 4)):
        after = {int(ea[q]): q for q in group}
        q = group[0]
        for k in range(4):
            out[i, k] = v[q]
            q = after.get(int(eb[q]))
            if q is None:
                return None
    return out


def subdivision_rings(n, quads, anchored):
    quads = np.asarray(quads, dtype=np.int64).reshape(-1, 4)
    anchored = np.asarray(anchored, dtype=bool)
    if not len(quads):
        return None
    levels = []
    while True:
        seeds = np.intersect1d(np.flatnonzero(anchored), quads)
        labelled = _label_quads(n, quads, seeds)
        if labelled is None:
            return None
        label, start = labelled
        rows = np.arange(len(quads))
        corner = quads[rows, start]
        child = np.concatenate([quads[rows, (start + k) % 4] for k in (1, 2, 3)])
        parent = np.concatenate([corner] * 3)
        pairs = np.unique(np.stack((child, parent), axis=1), axis=0)
        parents = np.bincount(pairs[:, 0], minlength=n)
        if np.any(parents[label == _E] != 2) or np.any(parents[label == _F] < 3):
            return None
        levels.append(pairs)
        coarse = np.flatnonzero(label == _V)
        if np.array_equal(coarse, seeds):
            break
        quads = _coarser_quads(quads, label, start)
        if quads is None:
            return None
    ring = np.full(n, -1, dtype=np.int64)
    ring[anchored] = 0
    for r, pairs in enumerate(reversed(levels), start=1):
        ring[pairs[:, 0]] = r
    if np.any(ring < 0):
        return None
    pairs = np.concatenate(levels)
    return ring, pairs[:, 1], pairs[:, 0]
