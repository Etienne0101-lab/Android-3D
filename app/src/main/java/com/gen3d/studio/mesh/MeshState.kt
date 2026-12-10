package com.gen3d.studio.mesh

/** Single holder shared between MainActivity / the screens and the GL
 *  renderer. The renderer runs on the GL thread; it re-uploads the
 *  vertex buffers whenever [version] changes. [current] is the base
 *  (LOD0) mesh — LOD decimation happens in the renderer from the same
 *  index buffer, so no second copy of the geometry is kept. */
object MeshState {
    data class MeshData(
        val mesh: GlbWriter.Mesh,
        val name: String,
        val source: String,
        val repair: RepairReport
    )

    @Volatile var current: MeshData? = null
        private set

    @Volatile var version: Long = 0L
        private set

    fun set(data: MeshData) {
        current = data
        version++
    }

    fun setMesh(mesh: GlbWriter.Mesh, name: String, source: String) {
        set(MeshData(mesh, name, source, GlbWriter.repairReport(mesh)))
    }
}
