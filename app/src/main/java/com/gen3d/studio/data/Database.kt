package com.gen3d.studio.data

import androidx.room.*

@Entity(tableName = "assets")
data class AssetEntity(@PrimaryKey val id: String, val name: String, val tris: Int, val tier: String, val provenance: String, val createdAt: Long = System.currentTimeMillis())

@Dao interface AssetDao {
    @Query("SELECT * FROM assets ORDER BY createdAt DESC") suspend fun all(): List<AssetEntity>
    @Insert(onConflict = OnConflictStrategy.REPLACE) suspend fun insert(a: AssetEntity)
    @Query("DELETE FROM assets WHERE id = :id") suspend fun delete(id: String)
}

@Database(entities = [AssetEntity::class], version = 1, exportSchema = false)
abstract class AppDatabase : RoomDatabase() { abstract fun assets(): AssetDao }
