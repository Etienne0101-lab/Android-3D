package com.gen3d.studio.data

import androidx.room.*

/** Version 2 adds [AssetEntity.prompt] and the stored [AssetEntity.glb]
 *  bytes so a saved asset can be re-opened in the viewport. The app
 *  builds the database with fallbackToDestructiveMigration, so the
 *  bump wipes v1 rows (which had no mesh bytes anyway). */
@Entity(tableName = "assets")
data class AssetEntity(
    @PrimaryKey val id: String,
    val name: String,
    val tris: Int,
    val tier: String,
    val provenance: String,
    val createdAt: Long = System.currentTimeMillis(),
    val prompt: String = "",
    @ColumnInfo(typeAffinity = ColumnInfo.BLOB) val glb: ByteArray? = null
)

@Dao interface AssetDao {
    @Query("SELECT * FROM assets ORDER BY createdAt DESC") suspend fun all(): List<AssetEntity>
    @Query("SELECT * FROM assets WHERE id = :id") suspend fun get(id: String): AssetEntity?
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun insert(a: AssetEntity)
    @Query("DELETE FROM assets WHERE id = :id") suspend fun delete(id: String)
    @Query("UPDATE assets SET name = :name WHERE id = :id") suspend fun rename(id: String, name: String)
}

@Database(entities = [AssetEntity::class], version = 2, exportSchema = false)
abstract class AppDatabase : RoomDatabase() { abstract fun assets(): AssetDao }
