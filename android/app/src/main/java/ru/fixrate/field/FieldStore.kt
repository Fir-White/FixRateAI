package ru.fixrate.field

import java.io.File
import java.io.FileOutputStream
import java.io.InputStream
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.MessageDigest
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.asStateFlow

internal fun ByteArray.sha256(): String = MessageDigest.getInstance("SHA-256").digest(this).hex()
internal fun File.sha256(): String = inputStream().use { it.sha256() }
internal fun InputStream.sha256(): String {
    val digest = MessageDigest.getInstance("SHA-256")
    val buffer = ByteArray(32 * 1024)
    while (true) {
        val size = read(buffer)
        if (size < 0) break
        digest.update(buffer, 0, size)
    }
    return digest.digest().hex()
}

private fun ByteArray.hex(): String = joinToString("") { "%02x".format(it) }

internal fun File.writeAtomic(bytes: ByteArray) {
    parentFile?.mkdirs()
    val temp = File.createTempFile(".save-", ".tmp", parentFile)
    try {
        FileOutputStream(temp).use { it.write(bytes); it.fd.sync() }
        Files.move(temp.toPath(), toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
    } finally {
        temp.delete()
    }
}

class FieldStore(private val root: File) {
    private val changesMutable = MutableStateFlow(0L)
    val changes = changesMutable.asStateFlow()

    private fun directory(account: Account) = File(root, account.key)
    private fun taskDir(account: Account, id: String) = File(directory(account), id.toByteArray().sha256())
    private fun metadata(account: Account, id: String) = File(taskDir(account, id), "report.json")
    private fun File.load(): Entry? =
        if (isFile) wireJson.decodeFromString<Entry>(readText()) else null

    @Synchronized
    fun get(account: Account, id: String): Entry? = metadata(account, id).load()

    @Synchronized
    fun list(account: Account): List<Entry> =
        directory(account).listFiles().orEmpty().mapNotNull { File(it, "report.json").load() }

    @Synchronized
    fun put(account: Account, entry: Entry) {
        metadata(account, entry.bundle.task.id).writeAtomic(wireJson.encodeToString(entry).toByteArray())
        changesMutable.value++
    }

    @Synchronized
    fun update(account: Account, id: String, transform: (Entry) -> Entry): Entry? =
        get(account, id)?.let { before -> transform(before).also { if (it != before) put(account, it) } }

    @Synchronized
    fun cache(account: Account, bundle: Bundle) {
        val saved = get(account, bundle.task.id)
        if (saved?.draft == null && (saved == null || bundle.task.revision >= saved.bundle.task.revision)) {
            if (saved?.bundle != bundle) put(account, Entry(bundle))
        }
    }

    @Synchronized
    fun prune(account: Account, visible: Set<String>) {
        for (entry in list(account).filter { it.draft == null && it.bundle.task.id !in visible }) {
            taskDir(account, entry.bundle.task.id).deleteRecursively()
            changesMutable.value++
        }
    }

    fun photoFile(account: Account, task: String, id: String): File =
        File(taskDir(account, task), "${id.toByteArray().sha256()}.jpg")

    private fun captureFile(account: Account) = File(directory(account), "capture.json")

    @Synchronized
    internal fun pendingCapture(account: Account): Capture? =
        captureFile(account).takeIf(File::isFile)?.let { wireJson.decodeFromString<Capture>(it.readText()) }

    @Synchronized
    internal fun reserveCapture(account: Account, target: Capture): Boolean {
        require(account.key == target.accountKey)
        if (pendingCapture(account) != null) return false
        captureFile(account).writeAtomic(wireJson.encodeToString(target).toByteArray())
        return true
    }

    @Synchronized
    internal fun endCapture(account: Account, id: String) {
        if (pendingCapture(account)?.id == id) Files.deleteIfExists(captureFile(account).toPath())
    }
}
