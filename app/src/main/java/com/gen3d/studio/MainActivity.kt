package com.gen3d.studio

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.room.Room
import com.gen3d.studio.data.AppDatabase
import com.gen3d.studio.data.DeployStatus
import com.gen3d.studio.mesh.GlbWriter
import com.gen3d.studio.mesh.MeshState
import com.gen3d.studio.mesh.RepairReport
import com.gen3d.studio.ui.*

/** Gen3D Studio — Generate / Editor / Export / Library.
 *  The app never holds an API key and never calls NVIDIA directly;
 *  all generation goes through the backend (BuildConfig.BACKEND_URL). */
class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            MaterialTheme(colorScheme = darkColorScheme()) {
                var tab by remember { mutableStateOf("generate") }
                var material by remember { mutableStateOf(MaterialState()) }
                var lod by remember { mutableIntStateOf(0) }
                var wireframe by remember { mutableStateOf(false) }
                var job by remember { mutableStateOf<GenerationState?>(null) }
                var deployStatus by remember { mutableStateOf("Checking backend…") }
                // Bump to force the editor to re-read MeshState after a
                // load/generate (MeshState itself is not Compose state).
                var meshTick by remember { mutableLongStateOf(0L) }
                val db = remember {
                    Room.databaseBuilder(applicationContext, AppDatabase::class.java, "gen3d.db")
                        .fallbackToDestructiveMigration()
                        .build()
                }
                val dao = remember(db) { db.assets() }
                LaunchedEffect(Unit) {
                    deployStatus = DeployStatus.check(BuildConfig.BACKEND_URL).message
                    if (MeshState.current == null) {
                        val mesh = GlbWriter.torusKnot()
                        MeshState.set(MeshState.MeshData(mesh, "torus-knot", "procedural starter mesh", GlbWriter.repairReport(mesh)))
                    }
                }
                Scaffold(bottomBar = {
                    NavigationBar {
                        listOf("generate", "editor", "export", "library").forEach { t ->
                            NavigationBarItem(selected = tab == t, onClick = { tab = t },
                                label = { Text(t.replaceFirstChar { it.uppercase() }) },
                                icon = { Text(when (t) { "generate" -> "✦"; "editor" -> "◐"; "export" -> "⇪"; else -> "▤" }) })
                        }
                    }
                }) { pad ->
                    Column(Modifier.padding(pad).fillMaxSize()) {
                        Text("Gen3D Studio", style = MaterialTheme.typography.titleLarge, modifier = Modifier.padding(16.dp, 12.dp, 16.dp, 0.dp))
                        Text("OpenGL ES 3.0 viewport · UE5-ready export", style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(16.dp, 0.dp))
                        Text(deployStatus, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(16.dp, 0.dp))
                        Viewport3D(material, lod, wireframe, Modifier.fillMaxWidth().height(300.dp))
                        when (tab) {
                            "generate" -> GenerateScreen(dao, onJob = { job = it; meshTick++; tab = "editor" })
                            "editor" -> key(meshTick) {
                                EditorScreen(material, { material = it }, lod, { lod = it }, wireframe, { wireframe = it }, job)
                            }
                            "export" -> ExportScreen(job, material)
                            else -> LibraryScreen(dao, onLoad = { asset, mesh ->
                                MeshState.set(
                                    MeshState.MeshData(mesh, asset.name, asset.provenance, GlbWriter.repairReport(mesh))
                                )
                                job = GenerationState(
                                    asset.id, asset.prompt.ifBlank { asset.name }, asset.tier,
                                    asset.tris, asset.provenance, glb = asset.glb,
                                    repair = GlbWriter.repairReport(mesh)
                                )
                                meshTick++
                                tab = "editor"
                            })
                        }
                    }
                }
            }
        }
    }
}

data class MaterialState(val color: Long = 0xFF4A86C8, val metallic: Float = 0.65f, val roughness: Float = 0.3f, val emissive: Float = 0f)

/** A completed generation/import. [glb] holds the downloaded or
 *  locally written GLB bytes when available; [repair] is the report
 *  for the mesh actually shown (backend report when the backend
 *  returned one, otherwise computed from the mesh). */
data class GenerationState(
    val id: String,
    val prompt: String,
    val tier: String,
    val tris: Int,
    val provenance: String,
    val glb: ByteArray? = null,
    val repair: RepairReport? = null
)
