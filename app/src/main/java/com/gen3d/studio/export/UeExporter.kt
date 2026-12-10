package com.gen3d.studio.export

/** UE5 export rules — mirrors backend/ue.py. No genre logic here. */
object UeExporter {
    fun ueName(name: String, prefix: String): String {
        val clean = name.trim().replace(" ", "_").filter { it.isLetterOrDigit() || it == '_' }
        return if (clean.startsWith("${prefix}_")) clean else "${prefix}_$clean"
    }
    fun exportSummary(fmt: String, lodChain: Boolean, collision: Boolean, orm: Boolean): String =
        "✓ ${fmt}_SM_knight.zip ready — SM_ naming, scale 100 cm/unit, Z-up, " +
        "LODs ${if (lodChain) "0–4" else "0 only"}, collision ${if (collision) "UCX_/USP_" else "off"}, " +
        "ORM ${if (orm) "packed" else "separate"}. Manifest included for the UE companion plugin."
}
