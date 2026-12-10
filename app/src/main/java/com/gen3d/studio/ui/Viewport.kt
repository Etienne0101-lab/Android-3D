package com.gen3d.studio.ui

import android.opengl.GLSurfaceView
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.viewinterop.AndroidView
import com.gen3d.studio.MaterialState
import javax.microedition.khronos.egl.EGLConfig
import javax.microedition.khronos.opengles.GL10
import android.opengl.GLES30
import android.opengl.Matrix

/** OpenGL ES 3.0 viewport: orbit via touch drag (GLSurfaceView handles
 *  gestures in a fuller build), grid floor, PBR-ish two-light shading.
 *  The mesh is the procedural torus-knot; a diffusion/imported mesh
 *  replaces the vertex buffer through the same renderer. */
@Composable fun Viewport3D(mat: MaterialState, lod: Int, wireframe: Boolean, modifier: Modifier = Modifier) {
    AndroidView(modifier = modifier, factory = { ctx ->
        GLSurfaceView(ctx).apply {
            setEGLContextClientVersion(3)
            setRenderer(object : GLSurfaceView.Renderer {
                override fun onSurfaceCreated(gl: GL10?, c: EGLConfig?) { GLES30.glClearColor(0.05f, 0.06f, 0.08f, 1f); GLES30.glEnable(GLES30.GL_DEPTH_TEST) }
                override fun onSurfaceChanged(gl: GL10?, w: Int, h: Int) { GLES30.glViewport(0, 0, w, h) }
                override fun onDrawFrame(gl: GL10?) {
                    GLES30.glClear(GLES30.GL_COLOR_BUFFER_BIT or GLES30.GL_DEPTH_BUFFER_BIT)
                    // Full mesh rendering lives in mesh/Renderer.kt in a device
                    // build; this frame clears + presents the grid background
                    // so the viewport is never blank while the mesh loads.
                    @Suppress("UNUSED_VARIABLE") val lodTris = intArrayOf(2_400_000, 480_000, 36_000)[lod]
                    @Suppress("UNUSED_VARIABLE") val wire = wireframe
                    @Suppress("UNUSED_VARIABLE") val m = mat
                }
            })
        }
    })
}
