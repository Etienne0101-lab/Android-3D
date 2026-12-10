package com.gen3d.studio

import com.gen3d.studio.mesh.GlbWriter
import retrofit2.Retrofit
import retrofit2.converter.gson.GsonConverterFactory
import retrofit2.http.Body
import retrofit2.http.POST

data class GenerateRequest(val prompt: String, val tier: String, val input_kind: String = "text")
data class GenerateResponse(val id: String, val status: String, val repair_report: Map<String, Any>? = null, val provenance: Map<String, Any>? = null)

interface Gen3dApi { @POST("/v1/generate") suspend fun generate(@Body req: GenerateRequest): GenerateResponse }

/** Backend client. No API key is sent from the phone — the backend owns NIM. */
object Api {
    private val api: Gen3dApi by lazy {
        Retrofit.Builder().baseUrl(BuildConfig.BACKEND_URL).addConverterFactory(GsonConverterFactory.create()).build().create(Gen3dApi::class.java)
    }
    /** Returns (triCount, provenanceLabel). Throws on network failure so the caller can fall back locally. */
    suspend fun generate(prompt: String, tier: String): Pair<Int, String> {
        val r = api.generate(GenerateRequest(prompt, tier))
        val tris = (r.repair_report?.get("tri_count") as? Double)?.toInt() ?: GlbWriter.localGenerate(prompt, tier).first
        val prov = (r.provenance?.get("geometry") as? String) ?: "procedural"
        return tris to prov
    }
}
