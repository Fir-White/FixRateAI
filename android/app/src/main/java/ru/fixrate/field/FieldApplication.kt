package ru.fixrate.field

import android.app.Application
import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import androidx.work.*
import java.io.File
import java.security.KeyStore
import java.util.concurrent.TimeUnit
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable

@Serializable
internal data class Identity(val account: Account? = null, val session: Session? = null)

class FieldApplication : Application() {
    internal val store by lazy { FieldStore(File(noBackupFilesDir, "reports")) }
    private val vault by lazy { SessionVault(File(noBackupFilesDir, "field-account.bin")) }
    internal val identity by lazy { MutableStateFlow(vault.load()) }
    internal val network = Mutex()
    internal val captureDir by lazy { File(filesDir, "capture").apply { mkdirs() } }

    internal fun useIdentity(value: Identity) {
        vault.save(value)
        identity.value = value
    }

    internal fun expire(session: Session) {
        val active = identity.value
        if (active.session == session) useIdentity(Identity(active.account))
    }

    internal fun api(session: Session): FieldApi =
        FieldApi(session.account.origin, session) { (task, photo) -> store.photoFile(session.account, task, photo) }

    override fun onCreate() {
        super.onCreate()
        val request = PeriodicWorkRequestBuilder<ReportWorker>(15, TimeUnit.MINUTES)
            .setConstraints(networkConstraint).build()
        WorkManager.getInstance(this).enqueueUniquePeriodicWork("report-recovery", ExistingPeriodicWorkPolicy.KEEP, request)
    }

    internal fun wakeSender() {
        val request = OneTimeWorkRequestBuilder<ReportWorker>().setConstraints(networkConstraint)
            .setBackoffCriteria(BackoffPolicy.EXPONENTIAL, 15, TimeUnit.SECONDS).build()
        WorkManager.getInstance(this).enqueueUniqueWork("report-sync", ExistingWorkPolicy.KEEP, request)
    }
}

private val networkConstraint = Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build()

class ReportWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result = withContext(Dispatchers.IO) {
        val app = applicationContext as FieldApplication
        val current = app.identity.value
        val account = current.account ?: return@withContext Result.success()
        if (current.session == null || account.profile.role != "executor") return@withContext Result.success()
        var retry = false
        for (entry in app.store.list(account).filter { it.draft?.queued == true }) {
            val outcome = app.network.withLock {
                val session = app.identity.value.session?.takeIf { it.account.key == account.key && it.account.profile.role == "executor" }
                    ?: return@withLock SyncResult.AUTH
                SyncEngine(app.store, app.api(session)).send(account, entry.bundle.task.id).also {
                    if (it == SyncResult.AUTH) app.expire(session)
                }
            }
            if (outcome == SyncResult.AUTH) return@withContext Result.success()
            if (outcome == SyncResult.RETRY) retry = true
        }
        if (retry) Result.retry() else Result.success()
    }
}

private class SessionVault(private val path: File) {
    fun load(): Identity = runCatching {
        if (!path.isFile) return Identity()
        val bytes = path.readBytes()
        require(bytes.size >= 28)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, bytes.copyOfRange(0, 12)))
        wireJson.decodeFromString<Identity>(cipher.doFinal(bytes, 12, bytes.size - 12).decodeToString())
    }.getOrDefault(Identity())

    fun save(value: Identity) {
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, key())
        path.writeAtomic(cipher.iv + cipher.doFinal(wireJson.encodeToString(value).toByteArray()))
    }

    private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey("fixrate-session-v1", null) as? SecretKey)?.let { return it }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").apply {
            init(KeyGenParameterSpec.Builder("fixrate-session-v1", KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256).build())
        }.generateKey()
    }
}
