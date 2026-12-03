package ru.fixrate.field

import java.io.OutputStream
import java.util.Base64

internal const val WORKSPACE_DOWNLOAD_LIMIT = 32L * 1024 * 1024
internal const val WORKSPACE_DOWNLOAD_CHUNK = 32 * 1024

internal class WorkspaceBlob(
    private val output: OutputStream,
    private val cap: Long = WORKSPACE_DOWNLOAD_LIMIT,
) {
    private var size: Long? = null
    private var written = 0L
    private var complete = false

    fun accept(message: String): Boolean {
        require(!complete)
        when {
            message.startsWith("size:") -> {
                require(size == null)
                size = message.removePrefix("size:").toLongOrNull()?.takeIf { it in 1..cap }
                    ?: throw IllegalArgumentException("Invalid download size")
            }
            message.startsWith("chunk:") -> {
                val declared = requireNotNull(size)
                val encoded = message.removePrefix("chunk:")
                require(encoded.length in 1..((WORKSPACE_DOWNLOAD_CHUNK + 2) / 3) * 4)
                val bytes = Base64.getDecoder().decode(encoded)
                require(bytes.size in 1..WORKSPACE_DOWNLOAD_CHUNK && written + bytes.size <= declared)
                output.write(bytes)
                written += bytes.size
            }
            message == "end" -> {
                require(size != null && written == size)
                output.flush()
                complete = true
            }
            else -> throw IllegalArgumentException("Invalid download command")
        }
        return complete
    }
}
