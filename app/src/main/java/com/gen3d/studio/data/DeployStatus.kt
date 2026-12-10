package com.gen3d.studio.data

import java.net.HttpURLConnection
import java.net.URL
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/** First-run deploy status check. No new dependencies: plain
 *  java.net.HttpURLConnection, 5 s timeouts, GET /health on the backend.
 *  The Gen3D Cloud API lives on the same host at :8080 — its health
 *  endpoint is GET /healthz (see cloudHealthUrl). Never holds an API key. */
data class DeployStatusResult(
    val ok: Boolean,
    val llmProvider: String?,
    val message: String
)

object DeployStatus {

    /** Derive the cloud /healthz URL from a backend URL (same host, :8080). */
    fun cloudHealthUrl(backendUrl: String): String {
        val base = backendUrl.trimEnd('/')
        return if (":8000" in base) base.replace(":8000", ":8080") + "/healthz"
        else "$base:8080/healthz"
    }

    suspend fun check(backendUrl: String): DeployStatusResult = withContext(Dispatchers.IO) {
        try {
            val url = URL(backendUrl.trimEnd('/') + "/health")
            val conn = url.openConnection() as HttpURLConnection
            conn.requestMethod = "GET"
            conn.connectTimeout = 5000
            conn.readTimeout = 5000
            try {
                if (conn.responseCode != 200) {
                    return@withContext DeployStatusResult(
                        false, null,
                        "Backend: unreachable — start it with deploy/install.sh"
                    )
                }
                val body = conn.inputStream.bufferedReader().use { it.readText() }
                val provider = Regex("\"llm_provider\"\\s*:\\s*\"([^\"]*)\"")
                    .find(body)?.groupValues?.getOrNull(1)
                DeployStatusResult(
                    true, provider,
                    "Backend: online · LLM: ${provider ?: "unknown"} · Cloud: ${cloudHealthUrl(backendUrl)}"
                )
            } finally {
                conn.disconnect()
            }
        } catch (e: Exception) {
            DeployStatusResult(
                false, null,
                "Backend: unreachable — start it with deploy/install.sh"
            )
        }
    }
}
