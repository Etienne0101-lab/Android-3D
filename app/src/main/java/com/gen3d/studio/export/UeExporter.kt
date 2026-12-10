package com.gen3d.studio.export

import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.core.content.FileProvider
import com.gen3d.studio.GenerationState
import com.gen3d.studio.MaterialState
import com.gen3d.studio.data.Api
import com.gen3d.studio.mesh.Exporters
import com.gen3d.studio.mesh.GlbWriter
import com.gen3d.studio.mesh.MeshState
import java.io.File

/** One written export. [source] says honestly where the bytes came
 *  from: "backend" (the backend export endpoint) or "local" (an
 *  on-device writer — FBX/USD locals are ASCII writers, not the
 *  Autodesk / Pixar SDKs). */
data class ExportedFile(
    val file: File,
    val format: String,
    val bytes: Long,
    val source: String,
    val extraFiles: List<File> = emptyList()
)

/** UE5 export — mirrors backend/ue.py naming. Writes real files under
 *  the app's files dir (exports/) and shares them through FileProvider.
 *  Nothing here claims a file exists before it is written. */
object UeExporter {
    fun ueName(name: String, prefix: String): String {
        val clean = name.trim().replace(" ", "_").filter { it.isLetterOrDigit() || it == '_' }
        return if (clean.startsWith("${prefix}_")) clean else "${prefix}_$clean"
    }

    private fun colorHex(mat: MaterialState): String {
        val r = ((mat.color shr 16) and 0xFF).toInt()
        val g = ((mat.color shr 8) and 0xFF).toInt()
        val b = (mat.color and 0xFF).toInt()
        return "%02X%02X%02X".format(r, g, b)
    }

    private fun baseColorTriple(mat: MaterialState): Triple<Float, Float, Float> {
        val r = ((mat.color shr 16) and 0xFF) / 255f
        val g = ((mat.color shr 8) and 0xFF) / 255f
        val b = (mat.color and 0xFF) / 255f
        return Triple(r, g, b)
    }

    private fun exportsDir(context: Context): File =
        File(context.filesDir, "exports").apply { mkdirs() }

    private fun writeFile(dir: File, fileName: String, bytes: ByteArray): File =
        File(dir, fileName).apply { writeBytes(bytes) }

    /** Local UE manifest JSON (same fields as backend/ue.py manifest)
     *  used when the backend manifest endpoint is unreachable. */
    fun localManifestJson(job: GenerationState?, meshName: String, mesh: GlbWriter.Mesh, lodChain: Boolean, collision: Boolean, orm: Boolean): String {
        val sm = ueName(meshName, "SM")
        val tris = mesh.indices.size / 3
        val lods = if (lodChain) (0..4).joinToString(",") { i -> """{"lod":$i,"file":"${sm}_LOD$i.glb"}""" } else ""
        // Fragments built with regular strings: raw strings do not
        // process \" escapes, so \" inside them would corrupt the JSON.
        val ormVal = if (orm) "\"" + ueName(meshName + "_ORM", "T") + "\"" else "null"
        val collisionVal = if (collision) "[\"" + ueName(meshName, "UCX") + "\",\"" + ueName(meshName, "USP") + "\"]" else "[]"
        return """{"generator":"Gen3D Studio 2.1.0 (local manifest — backend manifest unavailable)","asset":"$sm","static_mesh":"$sm","material":"${ueName(meshName, "M")}","textures":{"base_color":"${ueName(meshName + "_BaseColor", "T")}","normal":"${ueName(meshName + "_Normal", "T")}","orm_packed":$ormVal},"scale_cm":100,"axis":"Z-up, right-handed on UE import (glTF Y-up converted by importer preset)","origin":"floor, pivot centred","tier":"${job?.tier ?: "standard"}","tri_count":$tris,"lods":[$lods],"collision":{"enabled":$collision,"presets":$collisionVal},"orm_packing":$orm,"provenance":"${job?.provenance ?: "local"}"}"""
    }

    /**
     * Export [format] (GLB, OBJ, STL, FBX, USD, Datasmith).
     * GLB/OBJ/STL/FBX/USD: backend export endpoint first when a job id
     * exists; otherwise the local writer. FBX/USD local output is ASCII
     * (see mesh/Exporters.kt). Datasmith writes the UE manifest JSON +
     * a GLB sidecar — it is a manifest package, not a native
     * .udatasmith file, and the returned source note says so.
     * Throws on I/O failure; never returns a success for a file that
     * was not written.
     */
    suspend fun export(
        context: Context,
        job: GenerationState?,
        mat: MaterialState,
        format: String,
        lodChain: Boolean,
        collision: Boolean,
        orm: Boolean
    ): ExportedFile {
        val data = MeshState.current
            ?: throw IllegalStateException("No mesh loaded — generate or import a model first")
        val mesh = data.mesh
        val baseName = ueName(data.name.ifBlank { "asset" }, "SM")
        val dir = exportsDir(context)
        val fmt = format.uppercase()

        if (fmt == "DATASMITH") {
            val backendManifest = job?.let { Api.tryBackendManifest(it.id) }
            val manifestText = backendManifest
                ?: localManifestJson(job, data.name, mesh, lodChain, collision, orm)
            val manifestFile = writeFile(dir, "${baseName}_manifest.json", manifestText.toByteArray(Charsets.UTF_8))
            val glbBytes = GlbWriter.writeGlb(mesh, data.name, baseColorTriple(mat), mat.metallic, mat.roughness)
            val glbFile = writeFile(dir, "$baseName.glb", glbBytes)
            val src = if (backendManifest != null) "backend manifest + local GLB" else "local manifest + local GLB"
            return ExportedFile(manifestFile, "Datasmith", manifestFile.length(), src, extraFiles = listOf(glbFile))
        }

        val ext = when (fmt) { "GLB" -> "glb"; "OBJ" -> "obj"; "STL" -> "stl"; "FBX" -> "fbx"; "USD" -> "usd"; else -> fmt.lowercase() }
        val fileName = "$baseName.$ext"

        // Backend first (only when there is a real backend job id).
        if (job != null) {
            val backendBytes = Api.tryBackendExport(job.id, fmt, 0, mat.metallic, mat.roughness, mat.emissive, colorHex(mat))
            if (backendBytes != null) {
                val f = writeFile(dir, fileName, backendBytes)
                return ExportedFile(f, fmt, f.length(), "backend export endpoint")
            }
        }

        val localBytes: ByteArray = when (fmt) {
            "GLB" -> GlbWriter.writeGlb(mesh, data.name, baseColorTriple(mat), mat.metallic, mat.roughness)
            "OBJ" -> Exporters.writeObj(mesh, data.name)
            "STL" -> Exporters.writeStlAscii(mesh, data.name)
            "FBX" -> Exporters.writeFbxAscii(mesh, data.name)
            "USD" -> Exporters.writeUsda(mesh, data.name)
            else -> throw IllegalArgumentException("Unknown export format: $format")
        }
        val f = writeFile(dir, fileName, localBytes)
        val src = when (fmt) {
            "FBX" -> "local ASCII FBX writer (not Autodesk SDK; backend export unavailable)"
            "USD" -> "local ASCII USDA writer (not Pixar USD SDK; backend export unavailable)"
            else -> "local writer (backend export unavailable)"
        }
        return ExportedFile(f, fmt, f.length(), src)
    }

    /** Share intent for a written export file via FileProvider. */
    fun shareIntent(context: Context, file: File, mimeType: String): Intent {
        val uri: Uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", file)
        return Intent(Intent.ACTION_SEND).apply {
            type = mimeType
            putExtra(Intent.EXTRA_STREAM, uri)
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
    }
}
