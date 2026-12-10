package com.gen3d.studio.mesh

/**
 * Minimal Wavefront OBJ parser: `v` and `f` (with `a`, `a/b`, `a//c`,
 * `a/b/c` forms, 1-based and negative relative indices). Faces with
 * more than 3 vertices are fan-triangulated. UVs are not carried —
 * the mesh gets zero UVs. Normals are always computed from the faces
 * (per-vertex `vn` entries are ignored — the renderer shades from
 * computed smooth normals). Anything else (vt, mtl, curves, groups)
 * is ignored, not faked.
 */
object ObjParser {
    sealed class Result {
        data class ParseOk(val mesh: GlbWriter.Mesh) : Result()
        data class ParseError(val message: String) : Result()
    }

    fun parse(text: String): Result {
        val positions = ArrayList<Float>()
        val indices = ArrayList<Int>()
        var lineNo = 0
        try {
            for (raw in text.lineSequence()) {
                lineNo++
                val line = raw.trim()
                if (line.isEmpty() || line.startsWith("#")) continue
                val parts = line.split(Regex("\\s+"))
                when (parts[0]) {
                    "v" -> {
                        if (parts.size < 4) return Result.ParseError("OBJ line $lineNo: 'v' needs 3 coordinates")
                        positions += parts[1].toFloat(); positions += parts[2].toFloat(); positions += parts[3].toFloat()
                    }
                    "f" -> {
                        if (parts.size < 4) return Result.ParseError("OBJ line $lineNo: face needs at least 3 vertices")
                        val verts = ArrayList<Int>()
                        val vc = positions.size / 3
                        for (tok in parts.drop(1)) {
                            val vi = tok.split("/")[0].toIntOrNull()
                                ?: return Result.ParseError("OBJ line $lineNo: bad vertex index '$tok'")
                            val vIdx = if (vi < 0) vc + vi else vi - 1
                            if (vIdx < 0 || vIdx >= vc) return Result.ParseError("OBJ line $lineNo: vertex index $vi out of range")
                            verts += vIdx
                        }
                        for (k in 1 until verts.size - 1) {
                            indices += verts[0]; indices += verts[k]; indices += verts[k + 1]
                        }
                    }
                    // "vn", "vt", "o", "g", "s", "mtllib", "usemtl" and the rest are ignored.
                }
            }
        } catch (e: NumberFormatException) {
            return Result.ParseError("OBJ line $lineNo: not a number (${e.message})")
        }
        if (positions.isEmpty()) return Result.ParseError("OBJ has no vertices")
        if (indices.isEmpty()) return Result.ParseError("OBJ has no faces")
        val posArr = positions.toFloatArray()
        val idxArr = indices.toIntArray()
        val norArr = computeNormals(posArr, idxArr)
        val uvArr = FloatArray(posArr.size / 3 * 2)
        return Result.ParseOk(GlbWriter.Mesh(posArr, norArr, uvArr, idxArr))
    }

    /** Face-averaged smooth normals (also used by the renderer). */
    fun computeNormals(positions: FloatArray, indices: IntArray): FloatArray {
        val n = FloatArray(positions.size)
        var t = 0
        while (t + 2 < indices.size) {
            val a = indices[t] * 3; val b = indices[t + 1] * 3; val c = indices[t + 2] * 3
            val abx = positions[b] - positions[a]; val aby = positions[b + 1] - positions[a + 1]; val abz = positions[b + 2] - positions[a + 2]
            val acx = positions[c] - positions[a]; val acy = positions[c + 1] - positions[a + 1]; val acz = positions[c + 2] - positions[a + 2]
            var nx = aby * acz - abz * acy; var ny = abz * acx - abx * acz; var nz = abx * acy - aby * acx
            val len = kotlin.math.sqrt(nx * nx + ny * ny + nz * nz)
            if (len > 1e-9f) { nx /= len; ny /= len; nz /= len }
            for (v in intArrayOf(a, b, c)) { n[v] += nx; n[v + 1] += ny; n[v + 2] += nz }
            t += 3
        }
        var i = 0
        while (i < n.size) {
            val len = kotlin.math.sqrt(n[i] * n[i] + n[i + 1] * n[i + 1] + n[i + 2] * n[i + 2])
            if (len > 1e-9f) { n[i] /= len; n[i + 1] /= len; n[i + 2] /= len } else { n[i + 2] = 1f }
            i += 3
        }
        return n
    }
}
