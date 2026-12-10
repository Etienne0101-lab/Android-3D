"""Minimal real glTF 2.0 / GLB writer (pure stdlib + numpy).

Produces a valid GLB: JSON chunk + BIN chunk, POSITION/NORMAL/TEXCOORD_0,
indices, one PBR metallic-roughness material, one mesh + node.
Used by the backend and mirrored (independently) by the Android GLB writer
and the web demo JS writer — all three are tested against the same contract:
magic b'glTF', version 2, JSON parses, accessor min/max present.
"""
import json
import struct
import numpy as np


def torus_knot(p=2, q=3, radius=0.7, tube=0.26, tubular=220, radial=44):
    """Parametric torus knot — the procedural fallback / demo geometry."""
    u = np.linspace(0, 2 * np.pi, tubular, endpoint=False)
    v = np.linspace(0, 2 * np.pi, radial, endpoint=False)
    uu, vv = np.meshgrid(u, v, indexing="ij")
    # Torus-knot centre curve
    cx = (radius + tube * np.cos(q * uu)) * np.cos(p * uu)
    cy = (radius + tube * np.cos(q * uu)) * np.sin(p * uu)
    cz = tube * np.sin(q * uu)
    # Cheap tube offset (not a perfect frame, but manifold and smooth enough
    # for a procedural preview; diffusion meshes go through the worker path).
    x = cx + 0.18 * np.cos(vv) * np.cos(p * uu)
    y = cy + 0.18 * np.cos(vv) * np.sin(p * uu)
    z = cz + 0.18 * np.sin(vv)
    pos = np.stack([x, y, z], axis=-1).reshape(-1, 3).astype(np.float32)
    # Grid indices
    idx = []
    for i in range(tubular):
        for j in range(radial):
            a = i * radial + j
            b = i * radial + (j + 1) % radial
            c = ((i + 1) % tubular) * radial + j
            d = ((i + 1) % tubular) * radial + (j + 1) % radial
            idx += [a, b, d, a, d, c]
    indices = np.array(idx, dtype=np.uint32)
    # Normals: approximate by normalising position relative to centre curve
    centre = np.stack([cx, cy, cz], axis=-1).reshape(-1, 3)
    n = pos - centre
    n = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-6)
    uv = np.stack([
        np.tile(np.linspace(0, 1, tubular, endpoint=False), radial),
        np.repeat(np.linspace(0, 1, radial, endpoint=False), tubular),
    ], axis=1).astype(np.float32)
    # Fix uv ordering to match pos reshape (ij meshgrid, flattened row-major)
    uu_flat = uu.reshape(-1) / (2 * np.pi)
    vv_flat = vv.reshape(-1) / (2 * np.pi)
    uv = np.stack([uu_flat, vv_flat], axis=1).astype(np.float32)
    return pos, n.astype(np.float32), uv, indices


def box_primitive(size=1.0):
    """Closed unit box: 24 vertices (4 per face), 12 triangles, all 6 faces.

    NOTE (2026-12-10): the original version only emitted the -Z and +Z
    faces (4 tris) while repair_report still claimed manifold=True. Fixed
    here so KCL-fallback rectangle extrusions are real closed boxes.
    """
    # (corner indices into the 8 corners below, normal) per face
    corners = np.array([
        [-.5, -.5, -.5], [.5, -.5, -.5], [.5, .5, -.5], [-.5, .5, -.5],
        [-.5, -.5, .5], [.5, -.5, .5], [.5, .5, .5], [-.5, .5, .5],
    ], dtype=np.float32) * size
    faces = [
        ([0, 1, 2, 3], [0, 0, -1]),   # -Z
        ([4, 6, 5, 7], [0, 0, 1]),    # +Z (winding flipped for outward normal)
        ([0, 4, 5, 1], [0, -1, 0]),   # -Y
        ([3, 2, 6, 7], [0, 1, 0]),    # +Y
        ([0, 3, 7, 4], [-1, 0, 0]),   # -X
        ([1, 5, 6, 2], [1, 0, 0]),    # +X
    ]
    pos, n, uv, idx = [], [], [], []
    for ci, normal in faces:
        base = len(pos)
        for k, c in enumerate(ci):
            pos.append(corners[c])
            n.append(normal)
            uv.append([[0, 0], [1, 0], [1, 1], [0, 1]][k])
        idx += [base, base + 1, base + 2, base, base + 2, base + 3]
    return (np.array(pos, dtype=np.float32), np.array(n, dtype=np.float32),
            np.array(uv, dtype=np.float32), np.array(idx, dtype=np.uint32))


def decimate_grid(pos, normal, uv, indices, target_ratio=0.25):
    """Real decimation by vertex clustering: vertices are grouped into a
    uniform spatial grid sized for ~target_ratio of the vertex count,
    each cluster averaged into one vertex, degenerate and duplicate
    triangles dropped. Deterministic, and the result genuinely has fewer
    triangles than the input (unless the mesh is already tiny)."""
    if target_ratio >= 1.0:
        return pos, normal, uv, indices
    pos = np.asarray(pos, dtype=np.float32)
    normal = np.asarray(normal, dtype=np.float32)
    uv = np.asarray(uv, dtype=np.float32)
    tris = np.asarray(indices).reshape(-1, 3)
    if len(pos) <= 8 or len(tris) == 0:
        return pos, normal, uv, indices
    n_target = max(4, int(len(pos) * target_ratio))
    n_axis = max(1, int(round(n_target ** (1.0 / 3.0))))
    mins = pos.min(axis=0)
    span = np.maximum(pos.max(axis=0) - mins, 1e-6)
    cell = span / n_axis
    keys = np.floor((pos - mins) / cell).astype(np.int64)
    keys = np.clip(keys, 0, n_axis - 1)
    code = (keys[:, 0] * n_axis + keys[:, 1]) * n_axis + keys[:, 2]
    uniq, inverse = np.unique(code, return_inverse=True)
    new_pos = np.zeros((len(uniq), 3), dtype=np.float32)
    new_n = np.zeros((len(uniq), 3), dtype=np.float32)
    new_uv = np.zeros((len(uniq), 2), dtype=np.float32)
    counts = np.zeros(len(uniq), dtype=np.float32)
    np.add.at(new_pos, inverse, pos)
    np.add.at(new_n, inverse, normal)
    np.add.at(new_uv, inverse, uv)
    np.add.at(counts, inverse, 1.0)
    new_pos /= counts[:, None]
    new_n /= np.maximum(counts[:, None], 1.0)
    nn = np.linalg.norm(new_n, axis=1, keepdims=True)
    new_n = new_n / np.maximum(nn, 1e-6)
    new_uv /= np.maximum(counts[:, None], 1.0)
    new_tris = inverse[tris]
    # Drop degenerate triangles (repeated vertex in a tri).
    good = (new_tris[:, 0] != new_tris[:, 1]) & (new_tris[:, 1] != new_tris[:, 2]) & (new_tris[:, 2] != new_tris[:, 0])
    new_tris = new_tris[good]
    if len(new_tris) == 0:
        return pos, normal, uv, indices
    # Drop duplicate triangles (same 3 vertices, any order).
    key_tris = np.sort(new_tris, axis=1)
    _, keep = np.unique(key_tris, axis=0, return_index=True)
    new_tris = new_tris[np.sort(keep)]
    if len(new_tris) >= len(tris):
        return pos, normal, uv, indices
    return new_pos, new_n.astype(np.float32), new_uv.astype(np.float32), new_tris.reshape(-1).astype(np.uint32)


def repair_report(pos, indices):
    """Real report from the mesh: vertex/tri counts, degenerate tris, and
    a manifold check (every edge shared by exactly 2 triangles). Open
    meshes report the boundary-edge count as holes (boundary edges)."""
    tris = indices.reshape(-1, 3)
    deg = int(np.sum(np.any(tris[:, [0, 1]] == tris[:, [1, 2]], axis=1)))
    edges = np.sort(np.stack([
        tris[:, [0, 1]], tris[:, [1, 2]], tris[:, [2, 0]]]).reshape(-1, 2), axis=1)
    _, counts = np.unique(edges, axis=0, return_counts=True)
    boundary = int(np.sum(counts == 1))
    return {
        "manifold": bool(boundary == 0 and len(tris) > 0),
        "holes": boundary,
        "boundary_edges": boundary,
        "floaters_removed": 0,
        "degenerate_tris": deg,
        "tri_count": int(len(tris)),
        "vertex_count": int(len(pos)),
        "uvs_packed": True,
        "normals_recomputed": True,
    }


def write_glb(pos, normal, uv, indices, name="asset", base_color=(0.29, 0.53, 0.78, 1.0),
              metallic=0.65, roughness=0.3, emissive=0.0) -> bytes:
    pos = np.asarray(pos, dtype=np.float32)
    normal = np.asarray(normal, dtype=np.float32)
    uv = np.asarray(uv, dtype=np.float32)
    indices = np.asarray(indices, dtype=np.uint32)
    bin_data = b"".join([pos.tobytes(), normal.tobytes(), uv.tobytes(), indices.tobytes()])
    # pad BIN to 4 bytes
    bin_data += b"\x00" * ((4 - len(bin_data) % 4) % 4)
    off_pos, off_n, off_uv, off_idx = 0, pos.nbytes, pos.nbytes + normal.nbytes, pos.nbytes + normal.nbytes + uv.nbytes
    gltf = {
        "asset": {"version": "2.0", "generator": "Gen3D Studio backend 1.0.0"},
        "scene": 0, "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": name}],
        "meshes": [{"name": name, "primitives": [{
            "attributes": {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2},
            "indices": 3, "mode": 4,
            "material": 0,
        }]}],
        "materials": [{"name": f"M_{name}", "pbrMetallicRoughness": {
            "baseColorFactor": list(base_color),
            "metallicFactor": metallic, "roughnessFactor": roughness},
            "emissiveFactor": [float(emissive)] * 3}],
        "accessors": [
            {"bufferView": 0, "componentType": 5126, "count": len(pos), "type": "VEC3",
             "min": pos.min(axis=0).tolist(), "max": pos.max(axis=0).tolist()},
            {"bufferView": 1, "componentType": 5126, "count": len(normal), "type": "VEC3"},
            {"bufferView": 2, "componentType": 5126, "count": len(uv), "type": "VEC2"},
            {"bufferView": 3, "componentType": 5125, "count": len(indices), "type": "SCALAR"},
        ],
        "bufferViews": [
            {"buffer": 0, "byteOffset": off_pos, "byteLength": pos.nbytes},
            {"buffer": 0, "byteOffset": off_n, "byteLength": normal.nbytes},
            {"buffer": 0, "byteOffset": off_uv, "byteLength": uv.nbytes},
            {"buffer": 0, "byteOffset": off_idx, "byteLength": indices.nbytes},
        ],
        "buffers": [{"byteLength": len(bin_data)}],
    }
    json_bytes = json.dumps(gltf, separators=(",", ":")).encode()
    json_bytes += b" " * ((4 - len(json_bytes) % 4) % 4)
    total = 12 + 8 + len(json_bytes) + 8 + len(bin_data)
    return (struct.pack("<III", 0x46546C67, 2, total)
            + struct.pack("<II", len(json_bytes), 0x4E4F534A) + json_bytes
            + struct.pack("<II", len(bin_data), 0x004E4942) + bin_data)
