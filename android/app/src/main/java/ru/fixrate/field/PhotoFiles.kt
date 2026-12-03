package ru.fixrate.field

import android.content.ContentResolver
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.net.Uri
import android.util.Base64
import androidx.exifinterface.media.ExifInterface
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException

internal object PhotoFiles {
    private const val MAX_SOURCE = 50L * 1024 * 1024
    private const val MAX_DIMENSION = 4000

    fun preview(file: File): String {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(file.path, bounds)
        var sample = 1
        while (maxOf(bounds.outWidth, bounds.outHeight) / sample > 1280) sample *= 2
        val bitmap = BitmapFactory.decodeFile(file.path, BitmapFactory.Options().apply { inSampleSize = sample })
            ?: error("Не удалось открыть локальное фото.")
        try {
            val output = ByteArrayOutputStream()
            check(bitmap.compress(Bitmap.CompressFormat.JPEG, 82, output)) { "Не удалось открыть локальное фото." }
            return "data:image/jpeg;base64," + Base64.encodeToString(output.toByteArray(), Base64.NO_WRAP)
        } finally { bitmap.recycle() }
    }

    fun import(resolver: ContentResolver, uri: Uri, directory: File, destination: File) {
        directory.mkdirs()
        val source = File.createTempFile("import-", ".tmp", directory)
        try {
            resolver.openInputStream(uri)?.use { input ->
                source.outputStream().use { output ->
                    val buffer = ByteArray(32 * 1024)
                    var size = 0L
                    while (true) {
                        val count = input.read(buffer)
                        if (count < 0) break
                        size += count
                        if (size > MAX_SOURCE) throw IOException("Исходный снимок больше 50 МБ.")
                        output.write(buffer, 0, count)
                    }
                }
            } ?: throw IOException("Не удалось открыть снимок.")
            prepare(source, destination)
        } finally {
            source.delete()
        }
    }

    fun prepare(source: File, destination: File) {
        if (source.length() !in 1..MAX_SOURCE) throw IOException("Снимок пустой или больше 50 МБ.")
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(source.path, bounds)
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) throw IOException("Формат снимка не поддерживается.")
        var sample = 1
        while (maxOf(bounds.outWidth, bounds.outHeight) / sample > MAX_DIMENSION) sample *= 2
        val bitmap = BitmapFactory.decodeFile(source.path, BitmapFactory.Options().apply { inSampleSize = sample })
            ?: throw IOException("Не удалось прочитать снимок.")
        val prepared = try {
            val exif = runCatching { ExifInterface(source) }.getOrNull()
            val transform = Matrix().apply {
                if (exif?.isFlipped == true) postScale(-1f, 1f)
                postRotate((exif?.rotationDegrees ?: 0).toFloat())
            }
            if (transform.isIdentity) bitmap else Bitmap.createBitmap(bitmap, 0, 0, bitmap.width, bitmap.height, transform, true)
        } catch (error: Exception) {
            bitmap.recycle()
            throw error
        }
        try {
            val output = ByteArrayOutputStream()
            for (quality in listOf(92, 85, 76)) {
                output.reset()
                if (prepared.compress(Bitmap.CompressFormat.JPEG, quality, output) && output.size() in 1..MAX_PHOTO_BYTES) {
                    destination.writeAtomic(output.toByteArray())
                    return
                }
            }
            throw IOException("Не удалось подготовить снимок до 10 МБ.")
        } finally {
            if (prepared != bitmap) prepared.recycle()
            bitmap.recycle()
        }
    }
}
