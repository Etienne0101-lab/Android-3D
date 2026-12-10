package com.gen3d.studio

import com.gen3d.studio.mesh.Exporters
import com.gen3d.studio.mesh.GlbParser
import com.gen3d.studio.mesh.GlbWriter
import com.gen3d.studio.mesh.ObjParser
import org.junit.Assert.*
import org.junit.Test

class MeshPipelineTest {
    @Test fun glbRoundTrip() {
        val mesh = GlbWriter.torusKnot(36, 8)
        val bytes = GlbWriter.writeGlb(mesh, "roundtrip")
        val parsed = GlbParser.parse(bytes)
        assertTrue(parsed is GlbParser.Result.ParseOk)
        val ok = parsed as GlbParser.Result.ParseOk
        assertEquals("roundtrip", ok.name)
        assertEquals(mesh.positions.size, ok.mesh.positions.size)
        assertEquals(mesh.indices.size, ok.mesh.indices.size)
        assertEquals(mesh.positions[0], ok.mesh.positions[0], 1e-6f)
        assertEquals(mesh.indices[5], ok.mesh.indices[5])
    }

    @Test fun glbRejectsNonGlb() {
        val r = GlbParser.parse("hello world".toByteArray())
        assertTrue(r is GlbParser.Result.ParseError)
        assertTrue((r as GlbParser.Result.ParseError).message.contains("glTF"))
    }

    @Test fun glbMaterialParamsLandInJson() {
        val bytes = GlbWriter.writeGlb(GlbWriter.torusKnot(12, 4), "m", Triple(1f, 0f, 0f), 0.1f, 0.9f)
        val json = String(bytes, Charsets.UTF_8)
        assertTrue(json.contains("[1.0,0.0,0.0,1.0]"))
        assertTrue(json.contains("\"metallicFactor\":0.1"))
        assertTrue(json.contains("\"roughnessFactor\":0.9"))
    }

    @Test fun objQuadFanTriangulates() {
        val text = """
            v 0 0 0
            v 1 0 0
            v 1 1 0
            v 0 1 0
            f 1 2 3 4
        """.trimIndent()
        val r = ObjParser.parse(text)
        assertTrue(r is ObjParser.Result.ParseOk)
        val mesh = (r as ObjParser.Result.ParseOk).mesh
        assertEquals(2, mesh.indices.size / 3) // one quad -> two triangles
        assertEquals(4, mesh.positions.size / 3)
        assertEquals(12, mesh.normals.size)
    }

    @Test fun objRejectsEmpty() {
        val r = ObjParser.parse("# nothing here\n")
        assertTrue(r is ObjParser.Result.ParseError)
    }

    @Test fun repairReportCountsDegenerate() {
        val mesh = GlbWriter.Mesh(
            floatArrayOf(0f, 0f, 0f, 1f, 0f, 0f, 0f, 1f, 0f, 0f, 0f, 1f),
            FloatArray(12), FloatArray(8),
            intArrayOf(0, 0, 1, 0, 1, 2, 1, 2, 3)
        )
        val report = GlbWriter.repairReport(mesh)
        assertEquals(3, report.triCount)
        assertEquals(4, report.vertexCount)
        assertEquals(1, report.degenerateTris)
        assertNull(report.manifold) // not verified locally — must stay null, not faked
    }

    @Test fun exportersProduceExpectedMarkers() {
        val mesh = GlbWriter.torusKnot(12, 4)
        val obj = String(Exporters.writeObj(mesh, "t"), Charsets.UTF_8)
        assertTrue(obj.startsWith("# Gen3D Studio"))
        assertTrue(obj.contains("\nv "))
        assertTrue(obj.contains("\nf "))
        val stl = String(Exporters.writeStlAscii(mesh, "t"), Charsets.UTF_8)
        assertTrue(stl.startsWith("solid t"))
        assertTrue(stl.trimEnd().endsWith("endsolid t"))
        assertTrue(stl.contains("facet normal"))
        val fbx = String(Exporters.writeFbxAscii(mesh, "t"), Charsets.UTF_8)
        assertTrue(fbx.contains("FBXHeaderExtension"))
        assertTrue(fbx.contains("PolygonVertexIndex"))
        assertTrue(fbx.contains("not the Autodesk SDK"))
        val usd = String(Exporters.writeUsda(mesh, "t"), Charsets.UTF_8)
        assertTrue(usd.startsWith("#usda 1.0"))
        assertTrue(usd.contains("faceVertexCounts"))
        assertTrue(usd.contains("not the Pixar USD SDK"))
    }

    @Test fun fbxNegatesLastPolygonIndex() {
        val mesh = GlbWriter.Mesh(
            floatArrayOf(0f, 0f, 0f, 1f, 0f, 0f, 0f, 1f, 0f),
            floatArrayOf(0f, 0f, 1f, 0f, 0f, 1f, 0f, 0f, 1f),
            FloatArray(6), intArrayOf(0, 1, 2)
        )
        val fbx = String(Exporters.writeFbxAscii(mesh, "tri"), Charsets.UTF_8)
        assertTrue(fbx.contains("0,1,-3"))
    }
}
