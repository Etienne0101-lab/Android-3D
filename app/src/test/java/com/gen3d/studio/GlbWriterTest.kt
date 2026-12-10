package com.gen3d.studio

import com.gen3d.studio.export.UeExporter
import com.gen3d.studio.mesh.GlbWriter
import org.junit.Assert.*
import org.junit.Test
import java.nio.ByteBuffer
import java.nio.ByteOrder

class GlbWriterTest {
    @Test fun glbContract() {
        val mesh = GlbWriter.torusKnot(36, 8)
        val data = GlbWriter.writeGlb(mesh, "test")
        assertEquals(0x46546C67, ByteBuffer.wrap(data, 0, 4).order(ByteOrder.LITTLE_ENDIAN).int)
        assertEquals(2, ByteBuffer.wrap(data, 4, 4).order(ByteOrder.LITTLE_ENDIAN).int)
        val jsonLen = ByteBuffer.wrap(data, 12, 4).order(ByteOrder.LITTLE_ENDIAN).int
        val json = String(data, 20, jsonLen).trim()
        assertTrue(json.contains("\"version\":\"2.0\""))
        assertTrue(mesh.indices.size % 3 == 0)
    }
    @Test fun ueNaming() {
        assertEquals("SM_knight", UeExporter.ueName("knight", "SM"))
        assertEquals("T_knight_BaseColor", UeExporter.ueName("knight_BaseColor", "T"))
    }
    @Test fun localGenerateHonest() {
        val (tris, prov) = GlbWriter.localGenerate("test", "draft")
        assertTrue(tris > 0); assertTrue(prov.contains("procedural"))
    }
}
