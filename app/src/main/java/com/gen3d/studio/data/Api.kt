package com.gen3d.studio

import com.gen3d.studio.mesh.GlbWriter
import com.gen3d.studio.mesh.RepairReport
import kotlinx.coroutines.delay
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.RequestBody.Companion.toRequestBody
import retrofit2.HttpException
import retrofit2.Response
import retrofit2.Retrofit
import retrofit2.converter.gson.GsonConverterFactory
import retrofit2.http.Body
import retrofit2.http.GET
import retrofit2.http.Multipart
import retrofit2.http.POST
import retrofit2.http.Part
import retrofit2.http.Path
import retrofit2.http.Query
import retrofit2.http.Streaming
import okhttp3.ResponseBody
import java.util.concurrent.TimeUnit

data class GenerateRequest(val prompt: String, val tier: String, val input_kind: String = "text", val engine: String = "procedural")

/** One shape for every job endpoint. The backend returns this from
 *  POST /v1/generate, POST /v1/upload, GET /v1/jobs/{id} (and, when
 *  it ships, POST /v1/generate-image). Numbers arrive as Double via
 *  Gson; [repairReportOf] converts them. */
data class JobResponse(
    val id: String,
    val status: String,
    val progress: Double? = null,
    val stage: String? = null,
    val repair_report: Map<String, Any>? = null,
    val provenance: Map<String, Any>? = null,
    val filename: String? = null,
    val bytes: Long? = null
)

interface Gen3dApi {
    @POST("/v1/generate") suspend fun generate(@Body req: GenerateRequest): JobResponse

    /** Backend 1.3.0 implements this; on an older backend the call 404s
     *  and callers fall back to local procedural and say so. */
    @Multipart @POST("/v1/generate-image")
    suspend fun generateImage(
        @Part image: MultipartBody.Part,
        @Part("prompt") prompt: okhttp3.RequestBody,
        @Part("tier") tier: okhttp3.RequestBody
    ): JobResponse

    @Multipart @POST("/v1/upload")
    suspend fun upload(@Part file: MultipartBody.Part): JobResponse

    @GET("/v1/jobs/{id}") suspend fun getJob(@Path("id") id: String): JobResponse

    @Streaming @GET("/v1/jobs/{id}/download.glb")
    suspend fun downloadGlb(@Path("id") id: String): Response<ResponseBody>

    /** Backend 1.3.0 implements this; on an older backend it 404s and
     *  callers fall back to the local writers and say so. */
    @Streaming @GET("/v1/jobs/{id}/export")
    suspend fun exportJob(
        @Path("id") id: String,
        @Query("format") format: String,
        @Query("lod") lod: Int? = null,
        @Query("metallic") metallic: Float? = null,
        @Query("roughness") roughness: Float? = null,
        @Query("emissive") emissive: Float? = null,
        @Query("color") color: String? = null
    ): Response<ResponseBody>

    @GET("/v1/jobs/{id}/ue-manifest")
    suspend fun ueManifest(@Path("id") id: String): Response<ResponseBody>
}

/** Backend client. No API key is sent from the phone — the backend owns NIM.
 *  Generation on the shipped backend is synchronous, so POST /v1/generate
 *  usually already returns status "done"; [pollJob] still polls when it
 *  does not, and every step reports real progress to the caller. */
object Api {
    private val client = OkHttpClient.Builder()
        .connectTimeout(10, TimeUnit.SECONDS)
        .readTimeout(300, TimeUnit.SECONDS) // backend generation can take minutes
        .writeTimeout(120, TimeUnit.SECONDS)
        .build()

    private val api: Gen3dApi by lazy {
        Retrofit.Builder().baseUrl(BuildConfig.BACKEND_URL).client(client)
            .addConverterFactory(GsonConverterFactory.create()).build().create(Gen3dApi::class.java)
    }

    suspend fun generateJob(prompt: String, tier: String): JobResponse =
        api.generate(GenerateRequest(prompt, tier))

    suspend fun generateImageJob(imageBytes: ByteArray, fileName: String, prompt: String, tier: String): JobResponse {
        val part = MultipartBody.Part.createFormData(
            "image", fileName, imageBytes.toRequestBody("image/jpeg".toMediaType())
        )
        return api.generateImage(part, prompt.toRequestBody("text/plain".toMediaType()), tier.toRequestBody("text/plain".toMediaType()))
    }

    suspend fun uploadJob(fileBytes: ByteArray, fileName: String): JobResponse {
        val part = MultipartBody.Part.createFormData(
            "file", fileName, fileBytes.toRequestBody("application/octet-stream".toMediaType())
        )
        return api.upload(part)
    }

    suspend fun getJob(id: String): JobResponse = api.getJob(id)

    /** Poll until the job is done, failed, or the timeout elapses.
     *  [onStatus] is called with every real job state so the UI can
     *  show the backend's own stage + progress, not a staged timer. */
    suspend fun pollJob(id: String, timeoutMs: Long = 300_000, onStatus: (JobResponse) -> Unit = {}): JobResponse {
        val deadline = System.currentTimeMillis() + timeoutMs
        while (true) {
            val job = api.getJob(id)
            onStatus(job)
            when (job.status.lowercase()) {
                "done", "complete", "completed" -> return job
                "failed", "error" -> throw IllegalStateException("Backend job $id failed (status=${job.status})")
            }
            if (System.currentTimeMillis() > deadline) throw IllegalStateException("Timed out waiting for backend job $id")
            delay(1500)
        }
    }

    /** Download the job GLB. Returns null when the backend says the
     *  GLB is not ready (404) instead of throwing a bare exception. */
    suspend fun downloadGlbBytes(id: String): ByteArray? {
        val resp = api.downloadGlb(id)
        if (!resp.isSuccessful) return null
        return resp.body()?.bytes()
    }

    /** Backend export bytes, or null when the endpoint is absent (404)
     *  or the backend is unreachable — the caller writes locally then. */
    suspend fun tryBackendExport(
        id: String, format: String, lod: Int, metallic: Float, roughness: Float, emissive: Float, colorHex: String
    ): ByteArray? {
        return try {
            val resp = api.exportJob(id, format.lowercase(), lod, metallic, roughness, emissive, colorHex)
            if (!resp.isSuccessful) null else resp.body()?.bytes()
        } catch (e: Exception) {
            null
        }
    }

    /** Backend UE manifest JSON, or null when unavailable. */
    suspend fun tryBackendManifest(id: String): String? {
        return try {
            val resp = api.ueManifest(id)
            if (!resp.isSuccessful) null else resp.body()?.string()
        } catch (e: Exception) {
            null
        }
    }

    /** Convert a backend repair_report map (Gson: numbers are Double)
     *  into a [RepairReport]. Returns null when the map is absent. */
    fun repairReportOf(job: JobResponse): RepairReport? {
        val r = job.repair_report ?: return null
        fun num(key: String): Int? = (r[key] as? Number)?.toInt()
        fun bool(key: String): Boolean? = r[key] as? Boolean
        val tris = num("tri_count") ?: return null
        return RepairReport(
            triCount = tris,
            vertexCount = num("vertex_count") ?: 0,
            degenerateTris = num("degenerate_tris") ?: 0,
            floatersRemoved = num("floaters_removed"),
            holes = num("holes"),
            manifold = bool("manifold"),
            uvsPacked = bool("uvs_packed"),
            normalsRecomputed = bool("normals_recomputed")
        )
    }

    /** Short honest provenance label from the job response. */
    fun provenanceLabel(job: JobResponse): String {
        val p = job.provenance
        val geometry = p?.get("geometry") as? String
        val engine = p?.get("engine") as? String
        return when {
            geometry != null -> geometry
            engine != null -> engine
            else -> "backend"
        }
    }

    /** True when the response came back with HTTP 404 — i.e. the
     *  endpoint is absent on this backend build (older than 1.3.0). */
    fun isNotFound(e: HttpException): Boolean = e.code() == 404

    /** Local procedural fallback kept for offline use; labelled
     *  procedural wherever it is shown. */
    fun localMesh(prompt: String, tier: String): GlbWriter.Mesh {
        val (t, r) = when (tier) { "draft" -> 36 to 8; "hd" -> 220 to 44; else -> 90 to 18 }
        return GlbWriter.torusKnot(t, r)
    }
}
