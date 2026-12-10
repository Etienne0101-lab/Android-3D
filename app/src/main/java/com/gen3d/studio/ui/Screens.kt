package com.gen3d.studio.ui

import android.content.ContentResolver
import android.content.Intent
import android.net.Uri
import android.provider.OpenableColumns
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.gen3d.studio.*
import com.gen3d.studio.data.Api
import com.gen3d.studio.data.AssetDao
import com.gen3d.studio.data.AssetEntity
import com.gen3d.studio.data.DeployStatus
import com.gen3d.studio.export.UeExporter
import com.gen3d.studio.mesh.GlbParser
import com.gen3d.studio.mesh.GlbWriter
import com.gen3d.studio.mesh.MeshState
import com.gen3d.studio.mesh.ObjParser
import com.gen3d.studio.mesh.RepairReport
import kotlinx.coroutines.launch
import retrofit2.HttpException
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.abs

val TIERS = listOf(Triple("draft", "Draft · 8k tris · 10–30 s", true), Triple("standard", "Standard · 180k tris · 1–3 min", false), Triple("hd", "HD · 1.2M tris · 3–8 min", false))

// ---------------------------------------------------------------------------
// Shared helpers
// ---------------------------------------------------------------------------

private fun queryDisplayName(resolver: ContentResolver, uri: Uri): String? {
    resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { c ->
        if (c.moveToFirst()) {
            val i = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
            if (i >= 0) return c.getString(i)
        }
    }
    return uri.lastPathSegment
}

private fun readUriBytes(resolver: ContentResolver, uri: Uri): ByteArray? =
    try { resolver.openInputStream(uri)?.use { it.readBytes() } } catch (e: Exception) { null }

/**
 * Finish a backend job for real: poll while it is not done (the
 * shipped backend is synchronous, so this usually returns at once),
 * download the GLB, parse it, put the mesh in the viewport and save
 * the asset to Room. Progress/status come from the actual steps.
 * When no GLB can be downloaded, the procedural mesh is shown and
 * the provenance says so — never a silent substitution. */
private suspend fun finishJob(
    dao: AssetDao?,
    job: JobResponse,
    prompt: String,
    tier: String,
    onStatus: (Float, String) -> Unit
): GenerationState {
    var current = job
    if (current.status.lowercase() != "done") {
        onStatus(0.4f, "Job ${current.id} — waiting for backend…")
        current = Api.pollJob(current.id) { j ->
            val p = 0.4f + ((j.progress ?: 0.0).toFloat() / 100f) * 0.4f
            onStatus(p, "Job ${j.id} — ${j.stage ?: j.status} · ${(j.progress ?: 0.0).toInt()}%")
        }
    }
    onStatus(0.85f, "Job ${current.id} done — downloading GLB…")
    val glbBytes = Api.downloadGlbBytes(current.id)
    var mesh: GlbWriter.Mesh
    var meshName = "asset"
    var repair: RepairReport
    var prov = Api.provenanceLabel(current)
    if (glbBytes != null) {
        when (val parsed = GlbParser.parse(glbBytes)) {
            is GlbParser.Result.ParseOk -> {
                mesh = parsed.mesh; meshName = parsed.name
                repair = Api.repairReportOf(current) ?: GlbWriter.repairReport(mesh)
            }
            is GlbParser.Result.ParseError -> {
                mesh = Api.localMesh(prompt, tier); meshName = "procedural"
                repair = GlbWriter.repairReport(mesh)
                prov = "backend GLB unparsable (${parsed.message}) — procedural shown"
            }
        }
    } else {
        mesh = Api.localMesh(prompt, tier); meshName = "procedural"
        repair = GlbWriter.repairReport(mesh)
        prov = "backend GLB not available — procedural shown"
    }
    onStatus(0.95f, "Saving to library…")
    MeshState.set(MeshState.MeshData(mesh, meshName, prov, repair))
    val storedGlb = glbBytes ?: GlbWriter.writeGlb(mesh, meshName)
    dao?.insert(
        AssetEntity(
            id = current.id, name = prompt.take(48).ifBlank { meshName },
            tris = repair.triCount, tier = tier, provenance = prov,
            prompt = prompt, glb = storedGlb
        )
    )
    onStatus(1f, "Done — job ${current.id}")
    return GenerationState(current.id, prompt, tier, repair.triCount, prov, glb = storedGlb, repair = repair)
}

/** Local procedural mesh seeded from arbitrary bytes (used when the
 *  image endpoint is absent). The seed only varies the torus-knot
 *  density — the result is still procedural and labelled as such. */
private fun seededProcedural(bytes: ByteArray): GlbWriter.Mesh {
    var h = 7L
    for (b in bytes) h = h * 31 + (b.toInt() and 0xFF)
    val tubular = 60 + (abs(h) % 60).toInt()
    val radial = 12 + (abs(h / 7) % 12).toInt()
    return GlbWriter.torusKnot(tubular, radial)
}

// ---------------------------------------------------------------------------
// Generate
// ---------------------------------------------------------------------------

@Composable fun GenerateScreen(dao: AssetDao?, onJob: (GenerationState) -> Unit) {
    var prompt by remember { mutableStateOf("armored space knight, worn cerulean plating, cinematic detail") }
    var tier by remember { mutableStateOf("standard") }
    var busy by remember { mutableStateOf(false) }
    var progress by remember { mutableFloatStateOf(0f) }
    var status by remember { mutableStateOf("") }
    var error by remember { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    val resolver = LocalContext.current.contentResolver

    fun fail(msg: String) { error = msg; status = ""; busy = false }

    val imageLauncher = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        scope.launch {
            busy = true; progress = 0.05f; error = ""; status = "Reading image…"
            val bytes = readUriBytes(resolver, uri)
            if (bytes == null) { fail("Could not read the selected image."); return@launch }
            val reachable = DeployStatus.check(BuildConfig.BACKEND_URL).ok
            if (reachable) {
                try {
                    status = "Uploading image to backend…"; progress = 0.2f
                    val job = Api.generateImageJob(bytes, "input.jpg", prompt, tier)
                    val state = finishJob(dao, job, prompt, tier) { p, s -> progress = p; status = s }
                    busy = false; onJob(state); return@launch
                } catch (e: HttpException) {
                    if (!Api.isNotFound(e)) { fail("Image generation failed: HTTP ${e.code()}"); return@launch }
                    // 404: backend older than 1.3.0 has no /v1/generate-image — fall through to local.
                } catch (e: Exception) {
                    fail("Image generation failed (${e.message}) — backend unreachable."); return@launch
                }
            }
            // Local path: procedural mesh seeded from the image bytes.
            status = "Backend image endpoint unavailable — procedural mesh seeded from the image…"
            val mesh = seededProcedural(bytes)
            val repair = GlbWriter.repairReport(mesh)
            val prov = "procedural seeded from image bytes (backend image endpoint unavailable)"
            MeshState.set(MeshState.MeshData(mesh, "image-seed", prov, repair))
            val glb = GlbWriter.writeGlb(mesh, "image-seed")
            val id = "img-${System.currentTimeMillis()}"
            dao?.insert(AssetEntity(id, prompt.take(48).ifBlank { "image-seed" }, repair.triCount, tier, prov, prompt = prompt, glb = glb))
            progress = 1f; status = "Done — procedural from image seed"
            busy = false
            onJob(GenerationState(id, prompt, tier, repair.triCount, prov, glb = glb, repair = repair))
        }
    }

    val fileLauncher = rememberLauncherForActivityResult(ActivityResultContracts.GetContent()) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        scope.launch {
            busy = true; progress = 0.05f; error = ""; status = "Reading file…"
            val bytes = readUriBytes(resolver, uri)
            val name = queryDisplayName(resolver, uri) ?: "upload"
            if (bytes == null) { fail("Could not read the selected file."); return@launch }
            val ext = name.substringAfterLast('.', "").lowercase()
            val reachable = DeployStatus.check(BuildConfig.BACKEND_URL).ok
            if (reachable) {
                try {
                    status = "Uploading $name to backend…"; progress = 0.2f
                    val job = Api.uploadJob(bytes, name)
                    val state = finishJob(dao, job, "imported $name", "standard") { p, s -> progress = p; status = s }
                    busy = false; onJob(state); return@launch
                } catch (e: Exception) {
                    status = "Backend upload failed (${e.message}) — trying local parse…"
                }
            }
            // Local parse: GLB and OBJ only. Other types are reported, not faked.
            when (ext) {
                "glb" -> when (val parsed = GlbParser.parse(bytes)) {
                    is GlbParser.Result.ParseOk -> {
                        val repair = GlbWriter.repairReport(parsed.mesh)
                        MeshState.set(MeshState.MeshData(parsed.mesh, parsed.name, "local GLB parse", repair))
                        val id = "imp-${System.currentTimeMillis()}"
                        dao?.insert(AssetEntity(id, name.take(48), repair.triCount, "import", "local GLB parse", prompt = "imported $name", glb = bytes))
                        progress = 1f; status = "Done — imported $name (local GLB parse)"
                        busy = false
                        onJob(GenerationState(id, "imported $name", "import", repair.triCount, "local GLB parse", glb = bytes, repair = repair))
                    }
                    is GlbParser.Result.ParseError -> fail("Could not parse $name as GLB: ${parsed.message}")
                }
                "obj" -> when (val parsed = ObjParser.parse(String(bytes, Charsets.UTF_8))) {
                    is ObjParser.Result.ParseOk -> {
                        val repair = GlbWriter.repairReport(parsed.mesh)
                        val glb = GlbWriter.writeGlb(parsed.mesh, name)
                        MeshState.set(MeshState.MeshData(parsed.mesh, name, "local OBJ parse", repair))
                        val id = "imp-${System.currentTimeMillis()}"
                        dao?.insert(AssetEntity(id, name.take(48), repair.triCount, "import", "local OBJ parse", prompt = "imported $name", glb = glb))
                        progress = 1f; status = "Done — imported $name (local OBJ parse)"
                        busy = false
                        onJob(GenerationState(id, "imported $name", "import", repair.triCount, "local OBJ parse", glb = glb, repair = repair))
                    }
                    is ObjParser.Result.ParseError -> fail("Could not parse $name as OBJ: ${parsed.message}")
                }
                else -> fail("Cannot parse .$ext locally — only GLB and OBJ are supported on-device. Start the backend and retry for STL / FBX / PLY / USD.")
            }
        }
    }

    Column(Modifier.padding(16.dp).fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text("Prompt", style = MaterialTheme.typography.labelSmall)
        OutlinedTextField(prompt, { prompt = it }, Modifier.fillMaxWidth(), minLines = 3)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton({ imageLauncher.launch("image/*") }, Modifier.weight(1f), enabled = !busy) { Text("🖼 Image") }
            OutlinedButton({ fileLauncher.launch("*/*") }, Modifier.weight(1f), enabled = !busy) { Text("📁 File") }
        }
        Text("Quality tier", style = MaterialTheme.typography.labelSmall)
        TIERS.forEach { (id, label, onDevice) ->
            FilterChip(selected = tier == id, onClick = { tier = id }, label = { Text(label + if (onDevice) " · On-device" else "") })
        }
        Button({
            busy = true; progress = 0.05f; error = ""; status = "Contacting backend…"
            scope.launch {
                try {
                    val job = Api.generateJob(prompt, tier)
                    status = "Job ${job.id} created (${job.status})"; progress = 0.3f
                    val state = finishJob(dao, job, prompt, tier) { p, s -> progress = p; status = s }
                    busy = false; onJob(state)
                } catch (e: Exception) {
                    // Offline fallback: procedural, labelled with the cause.
                    val mesh = Api.localMesh(prompt, tier)
                    val repair = GlbWriter.repairReport(mesh)
                    val prov = "procedural (on-device, backend unreachable: ${e.message})"
                    MeshState.set(MeshState.MeshData(mesh, "procedural", prov, repair))
                    val glb = GlbWriter.writeGlb(mesh, "procedural")
                    val id = "local-${System.currentTimeMillis()}"
                    dao?.insert(AssetEntity(id, prompt.take(48), repair.triCount, tier, prov, prompt = prompt, glb = glb))
                    progress = 1f; status = "Backend unreachable — procedural fallback shown"
                    busy = false
                    onJob(GenerationState(id, prompt, tier, repair.triCount, prov, glb = glb, repair = repair))
                }
            }
        }, enabled = !busy, modifier = Modifier.fillMaxWidth()) { Text(if (busy) "Generating…" else "Generate 3D model") }
        if (busy || status.isNotEmpty()) {
            LinearProgressIndicator(progress, Modifier.fillMaxWidth())
            Text("$status · ${(progress * 100).toInt()}%", style = MaterialTheme.typography.bodySmall)
        }
        if (error.isNotEmpty()) Text(error, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
        Text("Backend: ${BuildConfig.BACKEND_URL} — no key on device. Offline fallback is procedural and labelled as such.", style = MaterialTheme.typography.bodySmall)
    }
}

// ---------------------------------------------------------------------------
// Editor
// ---------------------------------------------------------------------------

private data class EditorSnapshot(val mat: MaterialState, val lod: Int, val wireframe: Boolean)

private val SWATCHES = listOf(
    0xFF4A86C8L to "Blue", 0xFFC84A4AL to "Red", 0xFF4AC86BL to "Green",
    0xFFC8A44AL to "Gold", 0xFF8A4AC8L to "Purple", 0xFFCCCCCCL to "Light grey",
    0xFF222222L to "Dark", 0xFFFFFFFFL to "White"
)

@Composable fun EditorScreen(mat: MaterialState, setMat: (MaterialState) -> Unit, lod: Int, setLod: (Int) -> Unit, wireframe: Boolean, setWireframe: (Boolean) -> Unit, job: GenerationState?) {
    val past = remember { mutableStateListOf<EditorSnapshot>() }
    val future = remember { mutableStateListOf<EditorSnapshot>() }
    var hexText by remember { mutableStateOf("#%06X".format(mat.color and 0xFFFFFF)) }
    var hexError by remember { mutableStateOf("") }

    fun current() = EditorSnapshot(mat, lod, wireframe)
    fun pushHistory() { past.add(current()); future.clear() }
    fun applySnapshot(s: EditorSnapshot) { setMat(s.mat); setLod(s.lod); setWireframe(s.wireframe) }
    fun undo() { val prev = past.removeLastOrNull() ?: return; future.add(current()); applySnapshot(prev) }
    fun redo() { val next = future.removeLastOrNull() ?: return; past.add(current()); applySnapshot(next) }

    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        Text("Material", style = MaterialTheme.typography.labelSmall)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            SWATCHES.forEach { (c, label) ->
                Box(
                    Modifier.size(32.dp).background(Color(c), CircleShape)
                        .border(2.dp, if (mat.color == c) Color.White else Color.Transparent, CircleShape)
                        .clickable {
                            pushHistory()
                            setMat(mat.copy(color = c))
                            hexText = "#%06X".format(c and 0xFFFFFF); hexError = ""
                        }
                ) {}
            }
        }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
            OutlinedTextField(hexText, { hexText = it; hexError = "" }, Modifier.weight(1f), singleLine = true, label = { Text("Hex #RRGGBB") })
            Button({
                val clean = hexText.trim().removePrefix("#")
                val parsed = clean.toLongOrNull(16)
                if (clean.length == 6 && parsed != null) {
                    pushHistory()
                    setMat(mat.copy(color = 0xFF000000L or parsed))
                    hexText = "#$clean".uppercase(); hexError = ""
                } else {
                    hexError = "Enter 6 hex digits, e.g. #4A86C8"
                }
            }) { Text("Apply") }
        }
        if (hexError.isNotEmpty()) Text(hexError, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
        EditorSlider("Metallic", mat.metallic, current(), { setMat(mat.copy(metallic = it)) }) { past.add(it); future.clear() }
        EditorSlider("Roughness", mat.roughness, current(), { setMat(mat.copy(roughness = it)) }) { past.add(it); future.clear() }
        EditorSlider("Emissive", mat.emissive / 2f, current(), { setMat(mat.copy(emissive = it * 2f)) }) { past.add(it); future.clear() }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            listOf("LOD0", "LOD1", "LOD2").forEachIndexed { i, l ->
                FilterChip(i == lod, { if (i != lod) { pushHistory(); setLod(i) } }, { Text(l) })
            }
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) { Text("Wireframe"); Switch(wireframe, { pushHistory(); setWireframe(it) }) }
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlinedButton({ undo() }, enabled = past.isNotEmpty()) { Text("Undo (${past.size})") }
            OutlinedButton({ redo() }, enabled = future.isNotEmpty()) { Text("Redo (${future.size})") }
        }
        // Real repair report from the mesh actually in the viewport.
        val data = MeshState.current
        val report = data?.repair ?: job?.repair
        if (report != null) {
            Text(
                "Repair report (from the current mesh): ${report.triCount} tris · ${report.vertexCount} verts · " +
                    "degenerate tris ${report.degenerateTris} · manifold ${report.manifold?.let { if (it) "yes" else "no" } ?: "not verified"} · " +
                    "floaters removed ${report.floatersRemoved ?: "—"} · holes ${report.holes ?: "—"}",
                style = MaterialTheme.typography.bodySmall
            )
        } else {
            Text("Repair report: no mesh loaded yet.", style = MaterialTheme.typography.bodySmall)
        }
        job?.let { Text("Last job: ${it.prompt} · ${it.tier} · ${it.tris} tris · provenance: ${it.provenance}", style = MaterialTheme.typography.bodySmall) }
    }
}

/** Slider that updates the viewport live while dragging, but records
 *  only one undo step per drag (the pre-drag snapshot). */
@Composable private fun EditorSlider(
    label: String,
    value: Float,
    snapshot: EditorSnapshot,
    onLive: (Float) -> Unit,
    pushHistory: (EditorSnapshot) -> Unit
) {
    var dragStart by remember { mutableStateOf<EditorSnapshot?>(null) }
    Column {
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) { Text(label); Text("%.2f".format(value)) }
        Slider(
            value = value,
            onValueChange = { v ->
                if (dragStart == null) dragStart = snapshot
                onLive(v)
            },
            onValueChangeFinished = {
                dragStart?.let { start -> if (start != snapshot) pushHistory(start) }
                dragStart = null
            },
            valueRange = 0f..1f
        )
    }
}

// ---------------------------------------------------------------------------
// Export
// ---------------------------------------------------------------------------

private fun mimeFor(fmt: String): String = when (fmt.uppercase()) {
    "GLB" -> "model/gltf-binary"
    "OBJ" -> "text/plain"
    "STL" -> "model/stl"
    "FBX" -> "application/octet-stream"
    "USD" -> "text/plain"
    "DATASMITH" -> "application/json"
    else -> "application/octet-stream"
}

@Composable fun ExportScreen(job: GenerationState?, mat: MaterialState) {
    val context = LocalContext.current
    var fmt by remember { mutableStateOf("GLB") }
    var lodChain by remember { mutableStateOf(true) }
    var collision by remember { mutableStateOf(true) }
    var orm by remember { mutableStateOf(true) }
    var result by remember { mutableStateOf<com.gen3d.studio.export.ExportedFile?>(null) }
    var error by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Text("Format", style = MaterialTheme.typography.labelSmall)
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            listOf("GLB", "OBJ", "STL", "FBX", "USD", "Datasmith").forEach { f ->
                FilterChip(f == fmt, { fmt = f; result = null; error = "" }, { Text(f) })
            }
        }
        Text("Unreal Engine profile (UE5 preset)", style = MaterialTheme.typography.labelSmall)
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) { Text("Export LOD chain"); Switch(lodChain, { lodChain = it }) }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) { Text("UCX_ collision meshes"); Switch(collision, { collision = it }) }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) { Text("ORM channel packing"); Switch(orm, { orm = it }) }
        Text(
            "GLB/OBJ/STL are written on-device. FBX/USD use the backend export endpoint when reachable, otherwise local ASCII writers (not the Autodesk FBX SDK or Pixar USD SDK). Datasmith writes a UE manifest JSON + GLB sidecar — not a native .udatasmith file.",
            style = MaterialTheme.typography.bodySmall
        )
        Button({
            busy = true; error = ""; result = null
            scope.launch {
                try {
                    result = UeExporter.export(context, job, mat, fmt, lodChain, collision, orm)
                } catch (e: Exception) {
                    error = "Export failed: ${e.message}"
                }
                busy = false
            }
        }, enabled = !busy, modifier = Modifier.fillMaxWidth()) { Text(if (busy) "Exporting…" else "Export $fmt (UE5 preset)") }
        if (error.isNotEmpty()) Text(error, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error)
        result?.let { r ->
            Text("Saved: ${r.file.absolutePath}", style = MaterialTheme.typography.bodySmall)
            Text("Size: ${r.bytes} bytes · Format: ${r.format} · Source: ${r.source}", style = MaterialTheme.typography.bodySmall)
            r.extraFiles.forEach { f -> Text("Also wrote: ${f.name} (${f.length()} bytes)", style = MaterialTheme.typography.bodySmall) }
            Button({
                val intent = Intent.createChooser(UeExporter.shareIntent(context, r.file, mimeFor(r.format)), "Share ${r.format}")
                context.startActivity(intent)
            }, Modifier.fillMaxWidth()) { Text("Share ${r.format}") }
        }
    }
}

// ---------------------------------------------------------------------------
// Library
// ---------------------------------------------------------------------------

@Composable fun LibraryScreen(dao: AssetDao?, onLoad: (AssetEntity, GlbWriter.Mesh) -> Unit) {
    var assets by remember { mutableStateOf<List<AssetEntity>>(emptyList()) }
    var error by remember { mutableStateOf("") }
    var renaming by remember { mutableStateOf<AssetEntity?>(null) }
    var renameText by remember { mutableStateOf("") }
    val scope = rememberCoroutineScope()
    val dateFmt = remember { SimpleDateFormat("MMM d", Locale.US) }

    fun refresh() { scope.launch { assets = dao?.all() ?: emptyList() } }
    LaunchedEffect(Unit) { assets = dao?.all() ?: emptyList() }

    LazyColumn(Modifier.padding(16.dp)) {
        if (assets.isEmpty()) {
            item { Text("No saved assets yet — generate or import one.", style = MaterialTheme.typography.bodyMedium) }
        }
        items(assets, key = { it.id }) { a ->
            ListItem(
                headlineContent = { Text(a.name) },
                supportingContent = {
                    Text("${a.tris} tris · ${a.tier} · ${a.provenance} · ${dateFmt.format(Date(a.createdAt))}")
                },
                trailingContent = {
                    Row {
                        TextButton({
                            scope.launch {
                                val bytes = a.glb
                                if (bytes == null) {
                                    error = "Asset \"${a.name}\" has no stored mesh bytes (saved before v2.1.0) — regenerate it."
                                    return@launch
                                }
                                when (val parsed = GlbParser.parse(bytes)) {
                                    is GlbParser.Result.ParseOk -> { error = ""; onLoad(a, parsed.mesh) }
                                    is GlbParser.Result.ParseError -> error = "Could not parse stored GLB for \"${a.name}\": ${parsed.message}"
                                }
                            }
                        }) { Text("Load") }
                        TextButton({ renaming = a; renameText = a.name }) { Text("Rename") }
                        TextButton({
                            scope.launch { dao?.delete(a.id); refresh() }
                        }) { Text("Delete") }
                    }
                }
            )
        }
        if (error.isNotEmpty()) {
            item { Text(error, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.error) }
        }
    }

    renaming?.let { a ->
        AlertDialog(
            onDismissRequest = { renaming = null },
            title = { Text("Rename asset") },
            text = { OutlinedTextField(renameText, { renameText = it }, singleLine = true) },
            confirmButton = {
                TextButton({
                    scope.launch {
                        if (renameText.isNotBlank()) dao?.rename(a.id, renameText.trim())
                        renaming = null; refresh()
                    }
                }) { Text("Save") }
            },
            dismissButton = { TextButton({ renaming = null }) { Text("Cancel") } }
        )
    }
}
