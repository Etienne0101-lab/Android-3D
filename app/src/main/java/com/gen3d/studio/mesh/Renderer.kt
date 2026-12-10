package com.gen3d.studio.mesh

import android.opengl.GLES30
import android.opengl.GLSurfaceView
import android.opengl.Matrix
import android.util.Log
import android.view.MotionEvent
import android.view.View
import com.gen3d.studio.MaterialState
import java.nio.ByteBuffer
import java.nio.ByteOrder
import java.nio.FloatBuffer
import java.nio.IntBuffer
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10
import kotlin.math.cos
import kotlin.math.max
import kotlin.math.min
import kotlin.math.sin
import kotlin.math.sqrt

/**
 * Real OpenGL ES 3.0 mesh renderer. Uploads the current [MeshState]
 * mesh to VBOs, draws triangles with two-light shading driven by the
 * live [MaterialState], and draws the same triangles as lines in
 * wireframe mode. Orbit is touch-drag (azimuth/elevation) + pinch
 * zoom. LOD 0/1/2 swaps the index buffer to every 1st / 2nd / 4th
 * triangle of the same mesh (preview decimation — the LODs are not
 * separate remeshed assets).
 *
 * Normals are always recomputed from the faces at upload (smooth,
 * face-averaged) so imported meshes without normals and the
 * procedural torus knot shade correctly.
 */
class MeshRenderer : GLSurfaceView.Renderer {
    @Volatile var material: MaterialState = MaterialState()
    @Volatile var lod: Int = 0
    @Volatile var wireframe: Boolean = false

    // Orbit state (written on the UI thread from the touch listener,
    // read on the GL thread — all @Volatile).
    @Volatile private var azimuth = 0.6f
    @Volatile private var elevation = 0.45f
    @Volatile private var distance = 4.2f

    private var program = 0
    private var gridProgram = 0
    private var vbo = 0
    private var nbo = 0
    private val ibo = IntArray(3) // one index buffer per LOD
    private val lineIbo = IntArray(3)
    private val lodTriCounts = IntArray(3)
    private val lodLineCounts = IntArray(3)
    private var uploadedVersion = -1L
    private var modelScale = 1f
    private var gridVbo = 0
    private var gridVertCount = 0
    private var viewW = 1
    private var viewH = 1

    private val projM = FloatArray(16)
    private val viewM = FloatArray(16)
    private val modelM = FloatArray(16)
    private val mvpM = FloatArray(16)
    private val tmpM = FloatArray(16)

    // ---------- touch: drag orbits, pinch zooms ----------
    private var lastX = 0f
    private var lastY = 0f
    private var prevPinch = 0f

    fun touchListener(): View.OnTouchListener = View.OnTouchListener { _, ev ->
        when (ev.actionMasked) {
            MotionEvent.ACTION_DOWN -> {
                lastX = ev.x; lastY = ev.y; prevPinch = 0f
            }
            MotionEvent.ACTION_POINTER_DOWN -> {
                if (ev.pointerCount == 2) prevPinch = pinchDist(ev)
            }
            MotionEvent.ACTION_MOVE -> {
                if (ev.pointerCount == 1 && prevPinch == 0f) {
                    val dx = ev.x - lastX; val dy = ev.y - lastY
                    lastX = ev.x; lastY = ev.y
                    azimuth -= dx * 0.009f
                    elevation = (elevation + dy * 0.009f).coerceIn(-1.45f, 1.45f)
                } else if (ev.pointerCount == 2) {
                    val d = pinchDist(ev)
                    if (prevPinch > 0f && d > 0f) {
                        distance = (distance * prevPinch / d).coerceIn(1.6f, 14f)
                    }
                    prevPinch = d
                    lastX = ev.x; lastY = ev.y
                }
            }
            MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> prevPinch = 0f
        }
        true
    }

    private fun pinchDist(ev: MotionEvent): Float {
        val dx = ev.getX(0) - ev.getX(1)
        val dy = ev.getY(0) - ev.getY(1)
        return sqrt(dx * dx + dy * dy)
    }

    // ---------- GL lifecycle ----------
    override fun onSurfaceCreated(gl: GL10?, config: EGLConfig?) {
        GLES30.glClearColor(0.05f, 0.06f, 0.08f, 1f)
        GLES30.glEnable(GLES30.GL_DEPTH_TEST)
        program = buildProgram(VERT_SRC, FRAG_SRC)
        gridProgram = buildProgram(GRID_VERT_SRC, GRID_FRAG_SRC)
        val vbos = IntArray(1)
        GLES30.glGenBuffers(1, vbos, 0); vbo = vbos[0]
        GLES30.glGenBuffers(1, vbos, 0); nbo = vbos[0]
        GLES30.glGenBuffers(3, ibo, 0)
        GLES30.glGenBuffers(3, lineIbo, 0)
        // Static grid floor on y = -1.05, 17x17 lines over [-2, 2].
        val grid = ArrayList<Float>()
        var g = -2f
        while (g <= 2.001f) {
            grid += g; grid += -1.05f; grid += -2f; grid += g; grid += -1.05f; grid += 2f
            grid += -2f; grid += -1.05f; grid += g; grid += 2f; grid += -1.05f; grid += g
            g += 0.25f
        }
        gridVertCount = grid.size / 3
        GLES30.glGenBuffers(1, vbos, 0); gridVbo = vbos[0]
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, gridVbo)
        GLES30.glBufferData(GLES30.GL_ARRAY_BUFFER, grid.size * 4, floatBuffer(grid.toFloatArray()), GLES30.GL_STATIC_DRAW)
        uploadedVersion = -1L // force re-upload after context loss
    }

    override fun onSurfaceChanged(gl: GL10?, w: Int, h: Int) {
        viewW = max(w, 1); viewH = max(h, 1)
        GLES30.glViewport(0, 0, viewW, viewH)
    }

    override fun onDrawFrame(gl: GL10?) {
        GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT or GLES30.GL_DEPTH_BUFFER_BIT)
        val data = MeshState.current
        if (data != null && MeshState.version != uploadedVersion) upload(data.mesh)
        drawGrid()
        if (data == null || uploadedVersion < 0) return
        val level = lod.coerceIn(0, 2)
        if (lodTriCounts[level] == 0) return

        val eyeX = distance * cos(elevation) * sin(azimuth)
        val eyeY = distance * sin(elevation)
        val eyeZ = distance * cos(elevation) * cos(azimuth)
        Matrix.perspectiveM(projM, 0, 45f, viewW.toFloat() / viewH, 0.1f, 100f)
        Matrix.setLookAtM(viewM, 0, eyeX, eyeY, eyeZ, 0f, 0f, 0f, 0f, 1f, 0f)
        Matrix.setIdentityM(modelM, 0)
        Matrix.scaleM(modelM, 0, modelScale, modelScale, modelScale)
        Matrix.multiplyMM(tmpM, 0, viewM, 0, modelM, 0)
        Matrix.multiplyMM(mvpM, 0, projM, 0, tmpM, 0)

        GLES30.glUseProgram(program)
        GLES30.glUniformMatrix4fv(GLES30.glGetUniformLocation(program, "uMVP"), 1, false, mvpM, 0)
        GLES30.glUniformMatrix4fv(GLES30.glGetUniformLocation(program, "uModel"), 1, false, modelM, 0)
        // Model is a uniform scale, so the normal matrix is identity.
        GLES30.glUniformMatrix3fv(GLES30.glGetUniformLocation(program, "uNormalMat"), 1, false, floatArrayOf(1f, 0f, 0f, 0f, 1f, 0f, 0f, 0f, 1f), 0)
        val mat = material
        val r = ((mat.color shr 16) and 0xFF) / 255f
        val gg = ((mat.color shr 8) and 0xFF) / 255f
        val b = (mat.color and 0xFF) / 255f
        GLES30.glUniform3f(GLES30.glGetUniformLocation(program, "uColor"), r, gg, b)
        GLES30.glUniform1f(GLES30.glGetUniformLocation(program, "uMetallic"), mat.metallic)
        GLES30.glUniform1f(GLES30.glGetUniformLocation(program, "uRoughness"), mat.roughness)
        GLES30.glUniform1f(GLES30.glGetUniformLocation(program, "uEmissive"), mat.emissive)
        GLES30.glUniform3f(GLES30.glGetUniformLocation(program, "uCamPos"), eyeX, eyeY, eyeZ)
        GLES30.glUniform1f(GLES30.glGetUniformLocation(program, "uWire"), if (wireframe) 1f else 0f)

        val posLoc = GLES30.glGetAttribLocation(program, "aPos")
        val norLoc = GLES30.glGetAttribLocation(program, "aNormal")
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, vbo)
        GLES30.glEnableVertexAttribArray(posLoc)
        GLES30.glVertexAttribPointer(posLoc, 3, GLES30.GL_FLOAT, false, 0, 0)
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, nbo)
        GLES30.glEnableVertexAttribArray(norLoc)
        GLES30.glVertexAttribPointer(norLoc, 3, GLES30.GL_FLOAT, false, 0, 0)

        if (wireframe) {
            GLES30.glBindBuffer(GLES30.GL_ELEMENT_ARRAY_BUFFER, lineIbo[level])
            GLES30.glDrawElements(GLES30.GL_LINES, lodLineCounts[level], GLES30.GL_UNSIGNED_INT, 0)
        } else {
            GLES30.glBindBuffer(GLES30.GL_ELEMENT_ARRAY_BUFFER, ibo[level])
            GLES30.glDrawElements(GLES30.GL_TRIANGLES, lodTriCounts[level] * 3, GLES30.GL_UNSIGNED_INT, 0)
        }
        GLES30.glDisableVertexAttribArray(posLoc)
        GLES30.glDisableVertexAttribArray(norLoc)
    }

    private fun drawGrid() {
        if (gridProgram == 0 || gridVertCount == 0) return
        Matrix.perspectiveM(projM, 0, 45f, viewW.toFloat() / viewH, 0.1f, 100f)
        val eyeX = distance * cos(elevation) * sin(azimuth)
        val eyeY = distance * sin(elevation)
        val eyeZ = distance * cos(elevation) * cos(azimuth)
        Matrix.setLookAtM(viewM, 0, eyeX, eyeY, eyeZ, 0f, 0f, 0f, 0f, 1f, 0f)
        Matrix.multiplyMM(mvpM, 0, projM, 0, viewM, 0)
        GLES30.glUseProgram(gridProgram)
        GLES30.glUniformMatrix4fv(GLES30.glGetUniformLocation(gridProgram, "uMVP"), 1, false, mvpM, 0)
        val posLoc = GLES30.glGetAttribLocation(gridProgram, "aPos")
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, gridVbo)
        GLES30.glEnableVertexAttribArray(posLoc)
        GLES30.glVertexAttribPointer(posLoc, 3, GLES30.GL_FLOAT, false, 0, 0)
        GLES30.glDrawArrays(GLES30.GL_LINES, 0, gridVertCount)
        GLES30.glDisableVertexAttribArray(posLoc)
    }

    /** Upload positions + computed smooth normals; build one triangle
     *  index buffer and one deduplicated edge (line) index buffer per
     *  LOD level. Also fits the mesh to a unit sphere. */
    private fun upload(mesh: GlbWriter.Mesh) {
        val normals = ObjParser.computeNormals(mesh.positions, mesh.indices)
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, vbo)
        GLES30.glBufferData(GLES30.GL_ARRAY_BUFFER, mesh.positions.size * 4, floatBuffer(mesh.positions), GLES30.GL_STATIC_DRAW)
        GLES30.glBindBuffer(GLES30.GL_ARRAY_BUFFER, nbo)
        GLES30.glBufferData(GLES30.GL_ARRAY_BUFFER, normals.size * 4, floatBuffer(normals), GLES30.GL_STATIC_DRAW)
        // Fit to unit sphere.
        var cx = 0f; var cy = 0f; var cz = 0f
        val vc = mesh.positions.size / 3
        for (i in 0 until vc) { cx += mesh.positions[i * 3]; cy += mesh.positions[i * 3 + 1]; cz += mesh.positions[i * 3 + 2] }
        if (vc > 0) { cx /= vc; cy /= vc; cz /= vc }
        var maxR = 0f
        for (i in 0 until vc) {
            val dx = mesh.positions[i * 3] - cx; val dy = mesh.positions[i * 3 + 1] - cy; val dz = mesh.positions[i * 3 + 2] - cz
            maxR = max(maxR, sqrt(dx * dx + dy * dy + dz * dz))
        }
        modelScale = if (maxR > 1e-6f) 1f / maxR else 1f
        // NOTE: the mesh is not re-centred — modelScale only fits the
        // radius. Torus-knot and backend primitives are already centred.
        for (level in 0..2) {
            val step = when (level) { 1 -> 2; 2 -> 4; else -> 1 }
            val tris = ArrayList<Int>()
            var t = 0
            var k = 0
            while (t + 2 < mesh.indices.size) {
                if (k % step == 0) { tris += mesh.indices[t]; tris += mesh.indices[t + 1]; tris += mesh.indices[t + 2] }
                t += 3; k++
            }
            val triArr = tris.toIntArray()
            lodTriCounts[level] = triArr.size / 3
            GLES30.glBindBuffer(GLES30.GL_ELEMENT_ARRAY_BUFFER, ibo[level])
            GLES30.glBufferData(GLES30.GL_ELEMENT_ARRAY_BUFFER, triArr.size * 4, intBuffer(triArr), GLES30.GL_STATIC_DRAW)
            val edges = LinkedHashSet<Long>()
            var e = 0
            while (e + 2 < triArr.size) {
                for ((a, b) in arrayOf(triArr[e] to triArr[e + 1], triArr[e + 1] to triArr[e + 2], triArr[e + 2] to triArr[e])) {
                    val lo = min(a, b).toLong(); val hi = max(a, b).toLong()
                    edges += (lo shl 32) or hi
                }
                e += 3
            }
            val lineArr = IntArray(edges.size * 2)
            var li = 0
            for (key in edges) { lineArr[li++] = (key shr 32).toInt(); lineArr[li++] = (key and 0xFFFFFFFFL).toInt() }
            lodLineCounts[level] = lineArr.size
            GLES30.glBindBuffer(GLES30.GL_ELEMENT_ARRAY_BUFFER, lineIbo[level])
            GLES30.glBufferData(GLES30.GL_ELEMENT_ARRAY_BUFFER, lineArr.size * 4, intBuffer(lineArr), GLES30.GL_STATIC_DRAW)
        }
        uploadedVersion = MeshState.version
    }

    private fun floatBuffer(a: FloatArray): FloatBuffer =
        ByteBuffer.allocateDirect(a.size * 4).order(ByteOrder.nativeOrder()).asFloatBuffer().apply { put(a); position(0) }

    private fun intBuffer(a: IntArray): IntBuffer =
        ByteBuffer.allocateDirect(a.size * 4).order(ByteOrder.nativeOrder()).asIntBuffer().apply { put(a); position(0) }

    private fun buildProgram(vs: String, fs: String): Int {
        val v = compile(GLES30.GL_VERTEX_SHADER, vs)
        val f = compile(GLES30.GL_FRAGMENT_SHADER, fs)
        if (v == 0 || f == 0) return 0
        val p = GLES30.glCreateProgram()
        GLES30.glAttachShader(p, v); GLES30.glAttachShader(p, f); GLES30.glLinkProgram(p)
        val linked = IntArray(1)
        GLES30.glGetProgramiv(p, GLES30.GL_LINK_STATUS, linked, 0)
        if (linked[0] == 0) { Log.e("MeshRenderer", "program link failed: ${GLES30.glGetProgramInfoLog(p)}"); return 0 }
        return p
    }

    private fun compile(type: Int, src: String): Int {
        val s = GLES30.glCreateShader(type)
        GLES30.glShaderSource(s, src)
        GLES30.glCompileShader(s)
        val ok = IntArray(1)
        GLES30.glGetShaderiv(s, GLES30.GL_COMPILE_STATUS, ok, 0)
        if (ok[0] == 0) { Log.e("MeshRenderer", "shader compile failed: ${GLES30.glGetShaderInfoLog(s)}"); return 0 }
        return s
    }

    companion object {
        private const val VERT_SRC = """
            #version 300 es
            uniform mat4 uMVP;
            uniform mat4 uModel;
            uniform mat3 uNormalMat;
            in vec3 aPos;
            in vec3 aNormal;
            out vec3 vNormal;
            out vec3 vWorldPos;
            void main() {
                vec4 wp = uModel * vec4(aPos, 1.0);
                vWorldPos = wp.xyz;
                vNormal = uNormalMat * aNormal;
                gl_Position = uMVP * vec4(aPos, 1.0);
            }
        """
        private const val FRAG_SRC = """
            #version 300 es
            precision mediump float;
            uniform vec3 uColor;
            uniform float uMetallic;
            uniform float uRoughness;
            uniform float uEmissive;
            uniform vec3 uCamPos;
            uniform float uWire;
            in vec3 vNormal;
            in vec3 vWorldPos;
            out vec4 fragColor;
            void main() {
                vec3 N = normalize(vNormal);
                if (!gl_FrontFacing) N = -N;
                vec3 V = normalize(uCamPos - vWorldPos);
                vec3 L1 = normalize(vec3(0.5, 0.8, 0.6));
                vec3 L2 = normalize(vec3(-0.6, 0.3, -0.5));
                float d1 = max(dot(N, L1), 0.0);
                float d2 = max(dot(N, L2), 0.0);
                vec3 diff = uColor * (0.25 + 0.65 * d1 + 0.35 * d2);
                vec3 H = normalize(L1 + V);
                float shin = mix(8.0, 128.0, 1.0 - uRoughness);
                float spec = pow(max(dot(N, H), 0.0), shin);
                vec3 specColor = mix(vec3(0.04), uColor, uMetallic);
                vec3 col = diff + specColor * spec * (0.4 + 0.6 * (1.0 - uRoughness));
                col += uColor * uEmissive * 0.5;
                if (uWire > 0.5) col = mix(col, uColor, 0.35) + vec3(0.08);
                fragColor = vec4(col, 1.0);
            }
        """
        private const val GRID_VERT_SRC = """
            #version 300 es
            uniform mat4 uMVP;
            in vec3 aPos;
            void main() { gl_Position = uMVP * vec4(aPos, 1.0); }
        """
        private const val GRID_FRAG_SRC = """
            #version 300 es
            precision mediump float;
            out vec4 fragColor;
            void main() { fragColor = vec4(0.22, 0.26, 0.32, 1.0); }
        """
    }
}
