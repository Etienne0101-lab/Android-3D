package com.gen3d.studio.mesh

import java.nio.ByteBuffer
import java.nio.ByteOrder

/**
 * Minimal GLB (glTF 2.0 binary) parser: POSITION / NORMAL / TEXCOORD_0
 * + indices from the first mesh primitive. Only non-interleaved
 * bufferViews are supported (byteStride must be absent); anything else
 * fails with a plain-language error instead of rendering garbage.
 * No JSON dependency — org.json is test-only in this module — so the
 * JSON chunk is read by the small [MiniJson] parser below.
 *
 * Result is either [ParseOk] or [ParseError]; the UI shows the error
 * text and never pretends an unparsable file rendered.
 */
object GlbParser {
    sealed class Result {
        data class ParseOk(val mesh: GlbWriter.Mesh, val name: String) : Result()
        data class ParseError(val message: String) : Result()
    }

    fun parse(bytes: ByteArray): Result {
        if (bytes.size < 20) return Result.ParseError("File too small to be a GLB  (glTF) (${bytes.size} bytes)")
        val bb = ByteBuffer.wrap(bytes).order(ByteOrder.LITTLE_ENDIAN)
        if (bb.int != 0x46546C67) return Result.ParseError("Not a GLB file (bad magic — expected 'glTF')")
        val version = bb.int
        if (version != 2) return Result.ParseError("Unsupported glTF version $version (only 2.0 is supported)")
        bb.int // total length, unused
        val jsonLen = bb.int
        val jsonType = bb.int
        if (jsonType != 0x4E4F534A) return Result.ParseError("GLB JSON chunk missing")
        if (jsonLen < 0 || 20 + jsonLen > bytes.size) return Result.ParseError("GLB JSON chunk overruns the file")
        val jsonBytes = ByteArray(jsonLen)
        bb.get(jsonBytes)
        val jsonText = String(jsonBytes, Charsets.UTF_8).trim()
        val root = try {
            MiniJson.parse(jsonText) as? Map<*, *>
                ?: return Result.ParseError("GLB JSON chunk is not an object")
        } catch (e: Exception) {
            return Result.ParseError("GLB JSON chunk did not parse: ${e.message}")
        }
        // BIN chunk (optional but required for embedded geometry).
        var bin: ByteArray? = null
        var binOffset = 20 + jsonLen
        while (binOffset + 8 <= bytes.size) {
            val cb = ByteBuffer.wrap(bytes, binOffset, bytes.size - binOffset).order(ByteOrder.LITTLE_ENDIAN)
            val chunkLen = cb.int
            val chunkType = cb.int
            if (chunkLen < 0) return Result.ParseError("GLB chunk has a negative length")
            if (chunkType == 0x004E4942) {
                val start = binOffset + 8
                if (start + chunkLen > bytes.size) return Result.ParseError("GLB BIN chunk overruns the file")
                bin = bytes.copyOfRange(start, start + chunkLen)
                break
            }
            binOffset += 8 + chunkLen
        }
        // Copy to a val so the local readers below can use it (a captured
        // mutable var cannot be smart-cast non-null inside them).
        val binData: ByteArray = bin
            ?: return Result.ParseError("GLB has no BIN chunk — external .bin buffers are not supported")

        val meshes = root["meshes"] as? List<*> ?: return Result.ParseError("GLB has no meshes")
        val mesh0 = meshes.firstOrNull() as? Map<*, *> ?: return Result.ParseError("GLB mesh list is empty")
        val name = (mesh0["name"] as? String) ?: "imported"
        val prims = mesh0["primitives"] as? List<*> ?: return Result.ParseError("GLB mesh has no primitives")
        val prim = prims.firstOrNull() as? Map<*, *> ?: return Result.ParseError("GLB primitive list is empty")
        val attrs = prim["attributes"] as? Map<*, *> ?: return Result.ParseError("GLB primitive has no attributes")
        val accessors = root["accessors"] as? List<*> ?: return Result.ParseError("GLB has no accessors")
        val bufferViews = root["bufferViews"] as? List<*> ?: return Result.ParseError("GLB has no bufferViews")

        fun accessor(idx: Any?): Map<*, *>? = (idx as? Number)?.toInt()?.let { accessors.getOrNull(it) as? Map<*, *> }

        fun readFloats(accIdx: Any?, components: Int): FloatArray? {
            val acc = accessor(accIdx) ?: return null
            val bvIdx = (acc["bufferView"] as? Number)?.toInt() ?: return null
            val bv = bufferViews.getOrNull(bvIdx) as? Map<*, *> ?: return null
            if (bv["byteStride"] != null) return null // interleaved: unsupported, caller reports it
            val compType = (acc["componentType"] as? Number)?.toInt() ?: return null
            if (compType != 5126) return null // only float32 supported
            val count = (acc["count"] as? Number)?.toInt() ?: return null
            val accOff = (acc["byteOffset"] as? Number)?.toInt() ?: 0
            val bvOff = (bv["byteOffset"] as? Number)?.toInt() ?: 0
            val start = bvOff + accOff
            val total = count * components
            if (start < 0 || start + total * 4 > binData.size) return null
            val out = FloatArray(total)
            ByteBuffer.wrap(binData, start, total * 4).order(ByteOrder.LITTLE_ENDIAN).asFloatBuffer().get(out)
            return out
        }

        fun readIndices(accIdx: Any?): IntArray? {
            val acc = accessor(accIdx) ?: return null
            val bvIdx = (acc["bufferView"] as? Number)?.toInt() ?: return null
            val bv = bufferViews.getOrNull(bvIdx) as? Map<*, *> ?: return null
            if (bv["byteStride"] != null) return null
            val compType = (acc["componentType"] as? Number)?.toInt() ?: return null
            val count = (acc["count"] as? Number)?.toInt() ?: return null
            val accOff = (acc["byteOffset"] as? Number)?.toInt() ?: 0
            val bvOff = (bv["byteOffset"] as? Number)?.toInt() ?: 0
            val start = bvOff + accOff
            return when (compType) {
                5125 -> { // uint32
                    if (start < 0 || start + count * 4 > binData.size) return null
                    val out = IntArray(count)
                    ByteBuffer.wrap(binData, start, count * 4).order(ByteOrder.LITTLE_ENDIAN).asIntBuffer().get(out)
                    out
                }
                5123 -> { // uint16
                    if (start < 0 || start + count * 2 > binData.size) return null
                    val src = ByteBuffer.wrap(binData, start, count * 2).order(ByteOrder.LITTLE_ENDIAN).asShortBuffer()
                    IntArray(count) { src.get(it).toInt() and 0xFFFF }
                }
                5121 -> { // uint8
                    if (start < 0 || start + count > binData.size) return null
                    IntArray(count) { binData[start + it].toInt() and 0xFF }
                }
                else -> null
            }
        }

        val positions = readFloats(attrs["POSITION"], 3)
            ?: return Result.ParseError("GLB POSITION accessor is missing, interleaved, or not float32")
        val normals = readFloats(attrs["NORMAL"], 3) ?: FloatArray(positions.size)
        val uvs = readFloats(attrs["TEXCOORD_0"], 2) ?: FloatArray(positions.size / 3 * 2)
        val indices = readIndices(prim["indices"])
            ?: return Result.ParseError("GLB index accessor is missing, interleaved, or an unsupported component type")
        return Result.ParseOk(GlbWriter.Mesh(positions, normals, uvs, indices), name)
    }
}

/** Tiny recursive-descent JSON reader: objects -> LinkedHashMap,
 *  arrays -> List, numbers -> Double, strings, true/false/null.
 *  Only what a GLB JSON chunk needs; not a general JSON library. */
internal object MiniJson {
    fun parse(text: String): Any? {
        val p = Parser(text)
        val v = p.value()
        p.ws()
        if (p.pos != text.length) throw IllegalArgumentException("trailing data at ${p.pos}")
        return v
    }

    private class Parser(val s: String) {
        var pos = 0
        fun ws() { while (pos < s.length && s[pos].isWhitespace()) pos++ }
        fun peek(): Char = if (pos < s.length) s[pos] else '\u0000'
        fun expect(c: Char) {
            ws()
            if (peek() != c) throw IllegalArgumentException("expected '$c' at $pos")
            pos++
        }

        fun value(): Any? {
            ws()
            return when (peek()) {
                '{' -> obj()
                '[' -> arr()
                '"' -> str()
                't' -> { lit("true"); true }
                'f' -> { lit("false"); false }
                'n' -> { lit("null"); null }
                else -> num()
            }
        }

        fun lit(word: String) {
            if (!s.startsWith(word, pos)) throw IllegalArgumentException("bad literal at $pos")
            pos += word.length
        }

        fun obj(): Map<String, Any?> {
            expect('{')
            val m = LinkedHashMap<String, Any?>()
            ws()
            if (peek() == '}') { pos++; return m }
            while (true) {
                val k = str()
                expect(':')
                m[k] = value()
                ws()
                when (peek()) {
                    ',' -> pos++
                    '}' -> { pos++; return m }
                    else -> throw IllegalArgumentException("expected ',' or '}' at $pos")
                }
            }
        }

        fun arr(): List<Any?> {
            expect('[')
            val list = ArrayList<Any?>()
            ws()
            if (peek() == ']') { pos++; return list }
            while (true) {
                list += value()
                ws()
                when (peek()) {
                    ',' -> pos++
                    ']' -> { pos++; return list }
                    else -> throw IllegalArgumentException("expected ',' or ']' at $pos")
                }
            }
        }

        fun str(): String {
            expect('"')
            val out = StringBuilder()
            while (pos < s.length) {
                val c = s[pos++]
                when (c) {
                    '"' -> return out.toString()
                    '\\' -> {
                        val e = s[pos++]
                        when (e) {
                            '"' -> out.append('"')
                            '\\' -> out.append('\\')
                            '/' -> out.append('/')
                            'b' -> out.append('\b')
                            'f' -> out.append('\u000C')
                            'n' -> out.append('\n')
                            'r' -> out.append('\r')
                            't' -> out.append('\t')
                            'u' -> {
                                val hex = s.substring(pos, pos + 4); pos += 4
                                out.append(hex.toInt(16).toChar())
                            }
                            else -> throw IllegalArgumentException("bad escape '\\$e' at $pos")
                        }
                    }
                    else -> out.append(c)
                }
            }
            throw IllegalArgumentException("unterminated string")
        }

        fun num(): Double {
            ws()
            val start = pos
            while (pos < s.length && "-+0123456789.eE".contains(s[pos])) pos++
            val txt = s.substring(start, pos)
            return txt.toDoubleOrNull() ?: throw IllegalArgumentException("bad number '$txt' at $start")
        }
    }
}
