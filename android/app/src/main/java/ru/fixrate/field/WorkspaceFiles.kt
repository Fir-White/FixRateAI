package ru.fixrate.field

import android.net.Uri
import android.os.Handler
import android.os.HandlerThread
import android.webkit.WebMessage
import android.webkit.WebMessagePort
import android.webkit.WebView
import java.io.File
import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeout
import okhttp3.OkHttpClient
import okhttp3.Request

internal object WorkspaceFiles {
    private val http = OkHttpClient.Builder()
        .followRedirects(false).followSslRedirects(false).callTimeout(35, TimeUnit.SECONDS).build()

    fun get(workspace: WorkspaceOrigin, url: String, cookie: String, output: File) {
        require(workspace.downloadTarget(url) == WorkspaceDownloadTarget.HTTP)
        val request = Request.Builder().url(url).header("Cookie", cookie).build()
        http.newCall(request).execute().use { response ->
            val body = response.body ?: throw IOException("Missing download response")
            val mime = body.contentType()
            if (!response.isSuccessful || mime?.subtype in setOf("html", "json") ||
                body.contentLength() > WORKSPACE_DOWNLOAD_LIMIT
            ) throw IOException("Download rejected")
            body.byteStream().use { input ->
                output.outputStream().buffered().use { stream ->
                    val buffer = ByteArray(WORKSPACE_DOWNLOAD_CHUNK)
                    var total = 0L
                    while (true) {
                        val size = input.read(buffer)
                        if (size < 0) break
                        total += size
                        if (total > WORKSPACE_DOWNLOAD_LIMIT) throw IOException("Download too large")
                        stream.write(buffer, 0, size)
                    }
                    if (total == 0L) throw IOException("Empty download")
                }
            }
        }
    }

    suspend fun getBlob(view: WebView, workspace: WorkspaceOrigin, url: String, output: File,
                        limit: Long = WORKSPACE_DOWNLOAD_LIMIT) {
        require(workspace.downloadTarget(url) == WorkspaceDownloadTarget.BLOB)
        require(workspace.contains(view.url.orEmpty()))
        withTimeout(25_000) {
            suspendCancellableCoroutine<Unit> { continuation ->
                val ports = view.createWebMessageChannel()
                val local = ports[0]
                val stream = output.outputStream().buffered()
                val receive = WorkspaceBlob(stream, limit)
                val worker = HandlerThread("fixrate-file").apply { start() }
                val guard = Any()
                var ended = false
                fun complete(error: Throwable?) = synchronized(guard) {
                    if (!ended) {
                        ended = true
                        runCatching { local.close() }
                        val closeError = runCatching { stream.close() }.exceptionOrNull()
                        worker.quitSafely()
                        val failure = error ?: closeError
                        if (continuation.isActive) {
                            if (failure == null) continuation.resume(Unit)
                            else continuation.resumeWithException(failure)
                        }
                    }
                }
                continuation.invokeOnCancellation { complete(it) }
                try {
                    local.setWebMessageCallback(object : WebMessagePort.WebMessageCallback() {
                        override fun onMessage(port: WebMessagePort, message: WebMessage) = synchronized(guard) {
                            if (!ended) {
                                try {
                                    if (receive.accept(message.data.orEmpty())) complete(null)
                                } catch (error: Exception) {
                                    complete(error)
                                }
                            }
                        }
                    }, Handler(worker.looper))
                    view.postWebMessage(WebMessage("fixrate-download:$url", arrayOf(ports[1])), Uri.parse(workspace.base))
                } catch (error: Exception) {
                    runCatching { ports[1].close() }
                    complete(error)
                }
            }
        }
    }
}
