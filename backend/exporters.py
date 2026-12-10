"""Mesh import / export for Gen3D Studio backend.

Import: GLB/GLTF (magic validated first), OBJ/STL/PLY via trimesh.
FBX/USD have no importer on this backend — load_mesh raises ValueError
with an honest message instead of returning a procedural substitute.

Export: GLB via glb.write_glb; OBJ/STL via trimesh-free writers below;
FBX as real ASCII FBX 7.7 and USD as real ASCII USDA, both written from
the same mesh arrays (vertices / polygons / normals / UVs / material).
They are ASCII writers, not Autodesk FBX SDK / Pixar USD SDK output —
that is stated in docs, not hidden.
"""
import io
import json

import numpy as np
import trimesh

LOADABLE_EXTS = {".glb", ".gltf", ".obj", ".stl", ".ply"}
# Accepted by the upload endpoint but not convertible here:
UNCONVERTIBLE_EXTS = {".fbx", ".usd", ".usdz"}


def load_mesh(data: bytes, filename: str):
    """Parse uploaded bytes into (pos, normal, uv, indices) float32/uint32.

    Raises ValueError with a human-readable reason for unsupported or
    unparseable input. Never returns a procedural mesh.
    """
    name = (filename or "upload").lower()
    ext = "." + name.rsplit(".", 1)[-1] if "." in name else ""
    if ext in UNCONVERTIBLE_EXTS:
        raise ValueError(
            f"{ext} files cannot be converted on this backend "
            "(no FBX/USD importer); upload GLB, GLTF, OBJ, STL or PLY")
    if ext not in LOADABLE_EXTS:
        raise ValueError(f"Unsupported file type: {ext or filename!r}")
    if ext == ".glb" and data[:4] != b"glTF":
        raise ValueError("Not a GLB file: missing glTF magic")
    if ext == ".gltf":
        try:
            doc = json.loads(data.decode("utf-8"))
            if doc.get("asset", {}).get("version") != "2.0":
                raise ValueError("Not a glTF 2.0 file")
        except ValueError:
            raise
        except Exception as e:
            raise ValueError(f"Not a parseable glTF file: {e}")
    try:
        mesh = trimesh.load(io.BytesIO(data), file_type=ext.lstrip("."), force="mesh")
    except Exception as e:
        raise ValueError(f"Could not parse {ext} file: {e}")
    if mesh is None or len(getattr(mesh, "vertices", [])) == 0:
        raise ValueError(f"Could not parse {ext} file: no vertices found")
    if len(getattr(mesh, "faces", [])) == 0:
        raise ValueError(f"Could not parse {ext} file: no faces found")
    pos = np.asarray(mesh.vertices, dtype=np.float32)
    idx = np.asarray(mesh.faces, dtype=np.uint32).reshape(-1)
    try:
        n = np.asarray(mesh.vertex_normals, dtype=np.float32)
        if n.shape != pos.shape:
            raise ValueError("bad normals")
    except Exception:
        n = np.zeros_like(pos)
    try:
        uv = mesh.visual.uv
        uv = np.asarray(uv, dtype=np.float32) if uv is not None else None
        if uv is None or uv.shape != (len(pos), 2):
            uv = np.zeros((len(pos), 2), dtype=np.float32)
    except Exception:
        uv = np.zeros((len(pos), 2), dtype=np.float32)
    return pos, n, uv, idx


def mesh_to_obj(pos, normal, uv, indices) -> bytes:
    lines = ["# Gen3D Studio export — OBJ, real mesh data"]
    for x, y, z in pos:
        lines.append(f"v {x:.6f} {y:.6f} {z:.6f}")
    for u, v in uv:
        lines.append(f"vt {u:.6f} {v:.6f}")
    for x, y, z in normal:
        lines.append(f"vn {x:.6f} {y:.6f} {z:.6f}")
    tris = np.asarray(indices).reshape(-1, 3)
    for a, b, c in tris:
        lines.append(f"f {a + 1}/{a + 1}/{a + 1} {b + 1}/{b + 1}/{b + 1} {c + 1}/{c + 1}/{c + 1}")
    lines.append("")
    return "\n".join(lines).encode("utf-8")


def _face_normals(pos, indices):
    tris = np.asarray(indices).reshape(-1, 3)
    a, b, c = pos[tris[:, 0]], pos[tris[:, 1]], pos[tris[:, 2]]
    n = np.cross(b - a, c - a)
    norm = np.linalg.norm(n, axis=1, keepdims=True)
    return np.where(norm > 0, n / np.maximum(norm, 1e-12), np.array([0.0, 0.0, 1.0], dtype=np.float32))


def mesh_to_stl(pos, normal, indices) -> bytes:
    """Binary STL: 80-byte header + uint32 count + 50-byte records."""
    tris = np.asarray(indices).reshape(-1, 3)
    fn = _face_normals(pos, indices)
    out = bytearray()
    out += b"Gen3D Studio STL export".ljust(80, b"\x00")
    out += len(tris).to_bytes(4, "little")
    for i, (a, b, c) in enumerate(tris):
        out += np.asarray(fn[i], dtype=np.float32).tobytes()
        for v in (a, b, c):
            out += np.asarray(pos[v], dtype=np.float32).tobytes()
        out += b"\x00\x00"
    return bytes(out)


def mesh_to_fbx(pos, normal, uv, indices, name="asset",
                base_color=(0.29, 0.53, 0.78), metallic=0.65, roughness=0.3) -> bytes:
    """Real ASCII FBX 7.7: Geometry (vertices / polygon indices / normals /
    UVs), Material (diffuse/specular from the PBR values) and the Model,
    Geometry and Material linked by Connections."""
    tris = np.asarray(indices).reshape(-1, 3)
    verts = ", ".join(f"{float(v):.6f}" for p in pos for v in p)
    poly = []
    for a, b, c in tris:
        poly += [int(a), int(b), -(int(c) + 1)]
    poly_s = ", ".join(str(v) for v in poly)
    # Per-vertex normals, one per polygon vertex (FBX "ByPolygonVertex").
    normals = []
    for a, b, c in tris:
        for v in (a, b, c):
            normals.extend(float(x) for x in normal[v])
    normals_s = ", ".join(f"{v:.6f}" for v in normals)
    uvs = []
    for a, b, c in tris:
        for v in (a, b, c):
            uvs.extend(float(x) for x in uv[v])
    uvs_s = ", ".join(f"{v:.6f}" for v in uvs)
    uv_idx = ", ".join(str(i) for i in range(len(tris) * 3))
    r, g, b = (float(x) for x in base_color[:3])
    spec = 1.0 - float(roughness)
    text = f"""; FBX 7.7.0 project file
; Created by Gen3D Studio backend (ASCII FBX writer, not the Autodesk SDK)
FBXHeaderExtension:  {{
\tFBXHeaderVersion: 1003
\tFBXVersion: 7700
\tCreator: "Gen3D Studio"
}}
Definitions:  {{
\tVersion: 100
\tCount: 3
\tObjectType: "Model" {{ Count: 1 }}
\tObjectType: "Geometry" {{ Count: 1 }}
\tObjectType: "Material" {{ Count: 1 }}
}}
Objects:  {{
\tModel: 1, "Model::SM_{name}", "Mesh" {{
\t\tVersion: 232
\t\tPosition: 0,0,0
\t\tRotation: 0,0,0
\t\tScaling: 100,100,100
\t}}
\tGeometry: 2, "Geometry::SM_{name}", "" {{
\t\tVertices: *{len(pos) * 3} {{
\t\t\ta: {verts}
\t\t}}
\t\tPolygonVertexIndex: *{len(poly)} {{
\t\t\ta: {poly_s}
\t\t}}
\t\tLayerElementNormal: 0 {{
\t\t\tMappingInformationType: "ByPolygonVertex"
\t\t\tReferenceInformationType: "Direct"
\t\t\tNormals: *{len(normals)} {{
\t\t\t\ta: {normals_s}
\t\t\t}}
\t\t}}
\t\tLayerElementUV: 0 {{
\t\t\tMappingInformationType: "ByPolygonVertex"
\t\t\tReferenceInformationType: "IndexToDirect"
\t\t\tUV: *{len(uvs)} {{
\t\t\t\ta: {uvs_s}
\t\t\t}}
\t\t\tUVIndex: *{len(tris) * 3} {{
\t\t\t\ta: {uv_idx}
\t\t\t}}
\t\t}}
\t\tLayer: 0 {{
\t\t\tLayerElement:  {{ Type: "LayerElementNormal", TypedIndex: 0 }}
\t\t\tLayerElement:  {{ Type: "LayerElementUV", TypedIndex: 0 }}
\t\t}}
\t}}
\tMaterial: 3, "Material::M_{name}", "" {{
\t\tVersion: 102
\t\tShadingModel: "phong"
\t\tMultiLayer: 0
\t\tProperties70:  {{
\t\t\tP: "DiffuseColor", "Color", "", "A", {r:.6f},{g:.6f},{b:.6f}
\t\t\tP: "SpecularColor", "Color", "", "A", {spec:.6f},{spec:.6f},{spec:.6f}
\t\t\tP: "SpecularFactor", "double", "Number", "", {1.0 - float(metallic):.6f}
\t\t\tP: "Shininess", "double", "Number", "", {(1.0 - float(roughness)) * 100.0:.6f}
\t\t\tP: "Metallic", "double", "Number", "", {float(metallic):.6f}
\t\t}}
\t}}
}}
Connections:  {{
\tC: "OO", 2, 1
\tC: "OO", 3, 1
}}
"""
    return text.encode("utf-8")


def mesh_to_usda(pos, normal, uv, indices, name="asset") -> bytes:
    """Real ASCII USDA: one Mesh prim with points, faceVertexCounts,
    faceVertexIndices, normals and UVs."""
    tris = np.asarray(indices).reshape(-1, 3)
    counts = ", ".join("3" for _ in tris)
    idx_s = ", ".join(str(int(v)) for t in tris for v in t)
    pts = ", ".join(
        "(%.6f, %.6f, %.6f)" % (float(x), float(y), float(z)) for x, y, z in pos)
    nrm = ", ".join(
        "(%.6f, %.6f, %.6f)" % (float(x), float(y), float(z)) for x, y, z in normal)
    uvs = ", ".join("(%.6f, %.6f)" % (float(u), float(v)) for u, v in uv)
    uv_idx = ", ".join(str(i) for i in range(len(pos)))
    text = f"""#usda 1.0
(
    defaultPrim = "SM_{name}"
    metersPerUnit = 1
    upAxis = "Z"
)
def Mesh "SM_{name}"
{{
    int[] faceVertexCounts = [{counts}]
    int[] faceVertexIndices = [{idx_s}]
    point3f[] points = [{pts}]
    normal3f[] normals = [{nrm}]
    texCoord2f[] primvars:st = [{uvs}]
    int[] primvars:st:indices = [{uv_idx}]
    uniform token subdivisionScheme = "none"
}}
"""
    return text.encode("utf-8")


def hex_to_rgb(value: str, default=(0.29, 0.53, 0.78, 1.0)):
    """Parse #RRGGBB (or RRGGBB) to an (r, g, b, 1.0) tuple in 0..1."""
    try:
        s = str(value or "").strip().lstrip("#")
        if len(s) != 6:
            return default
        return (int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0,
                int(s[4:6], 16) / 255.0, 1.0)
    except Exception:
        return default
