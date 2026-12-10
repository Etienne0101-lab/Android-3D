package com.gen3d.studio.mesh

/**
 * Local mesh writers used when the backend export endpoint is not
 * reachable. GLB comes from [GlbWriter]; OBJ and STL are standard
 * text formats. FBX and USD are written as **ASCII** files by these
 * writers — they are NOT Autodesk binary FBX and NOT USD SDK output,
 * and the export UI says so. If the backend is reachable, its
 * exporters are preferred for FBX/USD.
 */
object Exporters {
    fun writeObj(mesh: GlbWriter.Mesh, name: String): ByteArray {
        val sb = StringBuilder()
        sb.append("# Gen3D Studio 2.1.0 — OBJ export of $name\n")
        sb.append("# ${mesh.positions.size / 3} vertices, ${mesh.indices.size / 3} triangles\n")
        var i = 0
        while (i < mesh.positions.size) {
            sb.append("v ${mesh.positions[i]} ${mesh.positions[i + 1]} ${mesh.positions[i + 2]}\n")
            i += 3
        }
        i = 0
        while (i < mesh.normals.size) {
            sb.append("vn ${mesh.normals[i]} ${mesh.normals[i + 1]} ${mesh.normals[i + 2]}\n")
            i += 3
        }
        var t = 0
        while (t + 2 < mesh.indices.size) {
            val a = mesh.indices[t] + 1; val b = mesh.indices[t + 1] + 1; val c = mesh.indices[t + 2] + 1
            sb.append("f $a//$a $b//$b $c//$c\n")
            t += 3
        }
        return sb.toString().toByteArray(Charsets.UTF_8)
    }

    fun writeStlAscii(mesh: GlbWriter.Mesh, name: String): ByteArray {
        val sb = StringBuilder()
        val clean = name.replace(Regex("[^A-Za-z0-9_]"), "_")
        sb.append("solid $clean\n")
        var t = 0
        while (t + 2 < mesh.indices.size) {
            val ia = mesh.indices[t] * 3; val ib = mesh.indices[t + 1] * 3; val ic = mesh.indices[t + 2] * 3
            val ax = mesh.positions[ia]; val ay = mesh.positions[ia + 1]; val az = mesh.positions[ia + 2]
            val bx = mesh.positions[ib]; val by = mesh.positions[ib + 1]; val bz = mesh.positions[ib + 2]
            val cx = mesh.positions[ic]; val cy = mesh.positions[ic + 1]; val cz = mesh.positions[ic + 2]
            var nx = (by - ay) * (cz - az) - (bz - az) * (cy - ay)
            var ny = (bz - az) * (cx - ax) - (bx - ax) * (cz - az)
            var nz = (bx - ax) * (cy - ay) - (by - ay) * (cx - ax)
            val len = kotlin.math.sqrt(nx * nx + ny * ny + nz * nz)
            if (len > 1e-9f) { nx /= len; ny /= len; nz /= len }
            sb.append("  facet normal $nx $ny $nz\n    outer loop\n")
            sb.append("      vertex $ax $ay $az\n      vertex $bx $by $bz\n      vertex $cx $cy $cz\n")
            sb.append("    endloop\n  endfacet\n")
            t += 3
        }
        sb.append("endsolid $clean\n")
        return sb.toString().toByteArray(Charsets.UTF_8)
    }

    /** Minimal ASCII FBX 7.4: one Model + one Geometry with Vertices,
     *  PolygonVertexIndex and Normals. Imports into Blender / UE as a
     *  static mesh. This is a hand-written ASCII writer, not the
     *  Autodesk SDK — the export screen labels it as such. */
    fun writeFbxAscii(mesh: GlbWriter.Mesh, name: String): ByteArray {
        val clean = name.replace(Regex("[^A-Za-z0-9_]"), "_")
        val sb = StringBuilder()
        sb.append("; FBX 7.4.0 ASCII — written by Gen3D Studio 2.1.0 (local ASCII writer, not the Autodesk SDK)\n")
        sb.append("FBXHeaderExtension:  {\n\tFBXHeaderVersion: 1003\n\tFBXVersion: 7400\n\tCreator: \"Gen3D Studio 2.1.0\"\n}\n")
        sb.append("Definitions:  {\n\tCount: 2\n\tObjectType: \"Model\" {\n\t\tCount: 1\n\t}\n\tObjectType: \"Geometry\" {\n\t\tCount: 1\n\t}\n}\n")
        sb.append("Objects:  {\n")
        sb.append("\tModel: 1, \"Model::$clean\", \"Mesh\" {\n\t\tVersion: 232\n\t}\n")
        sb.append("\tGeometry: 2, \"Geometry::$clean\", \"Mesh\" {\n\t\tVertices: *${mesh.positions.size} {\n\t\t\ta: ")
        sb.append(mesh.positions.joinToString(","))
        sb.append("\n\t\t}\n\t\tPolygonVertexIndex: *${mesh.indices.size} {\n\t\t\ta: ")
        // FBX ends each polygon with a negated (bitwise-NOT) last index.
        val poly = StringBuilder()
        var t = 0
        while (t + 2 < mesh.indices.size) {
            poly.append(mesh.indices[t]).append(",").append(mesh.indices[t + 1]).append(",").append(-mesh.indices[t + 2] - 1).append(",")
            t += 3
        }
        sb.append(poly.toString().trimEnd(','))
        sb.append("\n\t\t}\n\t\tGeometryVersion: 124\n\t\tLayerElementNormal: 0 {\n\t\t\tVersion: 102\n\t\t\tName: \"\"\n\t\t\tMappingInformationType: \"ByVertice\"\n\t\t\tReferenceInformationType: \"Direct\"\n\t\t\tNormals: *${mesh.normals.size} {\n\t\t\t\ta: ")
        sb.append(mesh.normals.joinToString(","))
        sb.append("\n\t\t\t}\n\t\t}\n\t}\n}\n")
        sb.append("Connections:  {\n\tC: \"OO\", 2, 1\n}\n")
        return sb.toString().toByteArray(Charsets.UTF_8)
    }

    /** Minimal USDA: one Xform + one Mesh with points, face indices and
     *  normals. This is a hand-written ASCII writer, not the Pixar USD
     *  SDK — the export screen labels it as such. */
    fun writeUsda(mesh: GlbWriter.Mesh, name: String): ByteArray {
        val clean = name.replace(Regex("[^A-Za-z0-9_]"), "_")
        val sb = StringBuilder()
        sb.append("#usda 1.0\n# Gen3D Studio 2.1.0 — local ASCII USD writer (not the Pixar USD SDK)\n")
        sb.append("def Xform \"$clean\" {\n")
        sb.append("    def Mesh \"Mesh\" {\n")
        sb.append("        float3[] points = [")
        val pts = ArrayList<String>()
        var i = 0
        while (i < mesh.positions.size) {
            pts.add("(${mesh.positions[i]}, ${mesh.positions[i + 1]}, ${mesh.positions[i + 2]})")
            i += 3
        }
        sb.append(pts.joinToString(", "))
        sb.append("]\n")
        sb.append("        int[] faceVertexIndices = [")
        sb.append(mesh.indices.joinToString(", "))
        sb.append("]\n")
        sb.append("        int[] faceVertexCounts = [")
        sb.append(List(mesh.indices.size / 3) { 3 }.joinToString(", "))
        sb.append("]\n")
        sb.append("        normal3f[] normals = [")
        val nrm = ArrayList<String>()
        i = 0
        while (i < mesh.normals.size) {
            nrm.add("(${mesh.normals[i]}, ${mesh.normals[i + 1]}, ${mesh.normals[i + 2]})")
            i += 3
        }
        sb.append(nrm.joinToString(", "))
        sb.append("]\n")
        sb.append("        uniform token subdivisionScheme = \"none\"\n")
        sb.append("    }\n}\n")
        return sb.toString().toByteArray(Charsets.UTF_8)
    }
}
