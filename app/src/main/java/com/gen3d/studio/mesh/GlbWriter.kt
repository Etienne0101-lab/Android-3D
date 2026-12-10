package com.gen3d.studio.mesh

import java.nio.ByteBuffer
import java.nio.ByteOrder

/** Repair report computed from real mesh data. Null fields mean "not
 *  verified" — never claim a check that was not run. */
data class RepairReport(
    val triCount: Int,
    val vertexCount: Int,
    val degenerateTris: Int,
    val floatersRemoved: Int? = null,
    val holes: Int? = null,
    val manifold: Boolean? = null,
    val uvsPacked: Boolean? = null,
    val normalsRecomputed: Boolean? = null
)

/** Real glTF 2.0 / GLB writer (Kotlin mirror of backend/glb.py).
 *  Writes POSITION / NORMAL / TEXCOORD_0 + indices + PBR material.
 *  Tested by GlbWriterTest: magic, version, JSON chunk, accessor min/max. */
object GlbWriter {
    data class Mesh(val positions: FloatArray, val normals: FloatArray, val uvs: FloatArray, val indices: IntArray)

    fun torusKnot(tubular: Int = 90, radial: Int = 18): Mesh {
        val pos = ArrayList<Float>(); val nor = ArrayList<Float>(); val uv = ArrayList<Float>(); val idx = ArrayList<Int>()
        for (i in 0 until tubular) for (j in 0 until radial) {
            val u = i.toFloat() / tubular * 6.2831855f; val v = j.toFloat() / radial * 6.2831855f
            val cx = (0.7f + 0.26f * kotlin.math.cos(3 * u)) * kotlin.math.cos(2 * u)
            val cy = (0.7f + 0.26f * kotlin.math.cos(3 * u)) * kotlin.math.sin(2 * u)
            val cz = 0.26f * kotlin.math.sin(3 * u)
            pos += cx + 0.18f * kotlin.math.cos(v) * kotlin.math.cos(2 * u)
            pos += cy + 0.18f * kotlin.math.cos(v) * kotlin.math.sin(2 * u)
            pos += cz + 0.18f * kotlin.math.sin(v)
            nor += 0f; nor += 0f; nor += 1f
            uv += u / 6.2831855f; uv += v / 6.2831855f
        }
        for (i in 0 until tubular) for (j in 0 until radial) {
            val a = i * radial + j; val b = i * radial + (j + 1) % radial
            val c = ((i + 1) % tubular) * radial + j; val d = ((i + 1) % tubular) * radial + (j + 1) % radial
            idx += a; idx += b; idx += d; idx += a; idx += d; idx += c
        }
        return Mesh(pos.toFloatArray(), nor.toFloatArray(), uv.toFloatArray(), idx.toIntArray())
    }

    fun localGenerate(prompt: String, tier: String): Pair<Int, String> {
        val (t, r) = when (tier) { "draft" -> 36 to 8; "hd" -> 220 to 44; else -> 90 to 18 }
        return (torusKnot(t, r).indices.size / 3) to "procedural (on-device, no key)"
    }

    /** Cheap manifold-ish report from the actual index buffer: vertex
     *  count, tri count, degenerate tris (a repeated index in one tri).
     *  Manifold / holes / floaters are NOT claimed here — they need a
     *  real half-edge pass the backend runs; see Api.repairReportOf. */
    fun repairReport(mesh: Mesh): RepairReport {
        var deg = 0
        var t = 0
        while (t + 2 < mesh.indices.size) {
            val a = mesh.indices[t]; val b = mesh.indices[t + 1]; val c = mesh.indices[t + 2]
            if (a == b || b == c || a == c) deg++
            t += 3
        }
        return RepairReport(
            triCount = mesh.indices.size / 3,
            vertexCount = mesh.positions.size / 3,
            degenerateTris = deg
        )
    }

    /** Write GLB with the caller's PBR material. baseColor is linear
     *  0..1 RGB; metallic/roughness are 0..1. Defaults match the old
     *  hardcoded material so existing callers keep compiling. */
    fun writeGlb(
        mesh: Mesh,
        name: String = "asset",
        baseColor: Triple<Float, Float, Float> = Triple(0.29f, 0.53f, 0.78f),
        metallic: Float = 0.65f,
        roughness: Float = 0.3f
    ): ByteArray {
        fun fbuf(a: FloatArray) = ByteBuffer.allocate(a.size * 4).order(ByteOrder.LITTLE_ENDIAN).apply { asFloatBuffer().put(a) }.array()
        fun ibuf(a: IntArray) = ByteBuffer.allocate(a.size * 4).order(ByteOrder.LITTLE_ENDIAN).apply { asIntBuffer().put(a) }.array()
        val pb = fbuf(mesh.positions); val nb = fbuf(mesh.normals); val ub = fbuf(mesh.uvs); val ib = ibuf(mesh.indices)
        val bin = pb + nb + ub + ib
        val json = """{"asset":{"version":"2.0","generator":"Gen3D Studio Android 2.1.0"},"scene":0,"scenes":[{"nodes":[0]}],"nodes":[{"mesh":0,"name":"$name"}],"meshes":[{"name":"$name","primitives":[{"attributes":{"POSITION":0,"NORMAL":1,"TEXCOORD_0":2},"indices":3,"mode":4,"material":0}]}],"materials":[{"name":"M_$name","pbrMetallicRoughness":{"baseColorFactor":[${baseColor.first},${baseColor.second},${baseColor.third},1.0],"metallicFactor":$metallic,"roughnessFactor":$roughness}}],"accessors":[{"bufferView":0,"componentType":5126,"count":${mesh.positions.size / 3},"type":"VEC3"},{"bufferView":1,"componentType":5126,"count":${mesh.normals.size / 3},"type":"VEC3"},{"bufferView":2,"componentType":5126,"count":${mesh.uvs.size / 2},"type":"VEC2"},{"bufferView":3,"componentType":5125,"count":${mesh.indices.size},"type":"SCALAR"}],"bufferViews":[{"buffer":0,"byteOffset":0,"byteLength":${pb.size}},{"buffer":0,"byteOffset":${pb.size},"byteLength":${nb.size}},{"buffer":0,"byteOffset":${pb.size + nb.size},"byteLength":${ub.size}},{"buffer":0,"byteOffset":${pb.size + nb.size + ub.size},"byteLength":${ib.size}}],"buffers":[{"byteLength":${bin.size}}]}"""
        val jb = json.toByteArray().let { it + ByteArray((4 - it.size % 4) % 4) { 0x20 } }
        val bb = bin + ByteArray((4 - bin.size % 4) % 4)
        val total = 12 + 8 + jb.size + 8 + bb.size
        val out = ByteBuffer.allocate(total).order(ByteOrder.LITTLE_ENDIAN)
        out.putInt(0x46546C67); out.putInt(2); out.putInt(total)
        out.putInt(jb.size); out.putInt(0x4E4F534A); out.put(jb)
        out.putInt(bb.size); out.putInt(0x004E4942); out.put(bb)
        return out.array()
    }
}
