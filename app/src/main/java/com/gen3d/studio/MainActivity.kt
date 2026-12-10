package com.gen3d.studio

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.gen3d.studio.ui.*
import com.gen3d.studio.data.DeployStatus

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
                LaunchedEffect(Unit) {
                    deployStatus = DeployStatus.check(BuildConfig.BACKEND_URL).message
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
                        Text("Vulkan-class viewport · UE5-ready export", style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(16.dp, 0.dp))
                        Text(deployStatus, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(16.dp, 0.dp))
                        Viewport3D(material, lod, wireframe, Modifier.fillMaxWidth().height(300.dp))
                        when (tab) {
                            "generate" -> GenerateScreen(onJob = { job = it; tab = "editor" })
                            "editor" -> EditorScreen(material, { material = it }, lod, { lod = it }, wireframe, { wireframe = it }, job)
                            "export" -> ExportScreen(job)
                            else -> LibraryScreen()
                        }
                    }
                }
            }
        }
    }
}

data class MaterialState(val color: Long = 0xFF4A86C8, val metallic: Float = 0.65f, val roughness: Float = 0.3f, val emissive: Float = 0f)
data class GenerationState(val id: String, val prompt: String, val tier: String, val tris: Int, val provenance: String)
