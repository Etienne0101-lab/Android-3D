package com.gen3d.studio.ui

import android.opengl.GLSurfaceView
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.compose.ui.viewinterop.AndroidView
import com.gen3d.studio.MaterialState
import com.gen3d.studio.mesh.MeshRenderer

/** OpenGL ES 3.0 viewport: the [MeshRenderer] draws the current
 *  [com.gen3d.studio.mesh.MeshState] mesh with two-light shading from
 *  the live material. Drag orbits, pinch zooms, LOD swaps the index
 *  buffer, wireframe draws the triangle edges as lines. */
@Composable fun Viewport3D(mat: MaterialState, lod: Int, wireframe: Boolean, modifier: Modifier = Modifier) {
    val renderer = remember { MeshRenderer() }
    AndroidView(
        modifier = modifier,
        factory = { ctx ->
            GLSurfaceView(ctx).apply {
                setEGLContextClientVersion(3)
                setRenderer(renderer)
                setOnTouchListener(renderer.touchListener())
            }
        },
        update = {
            renderer.material = mat
            renderer.lod = lod
            renderer.wireframe = wireframe
        }
    )
}
