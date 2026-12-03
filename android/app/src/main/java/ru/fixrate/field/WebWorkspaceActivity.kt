package ru.fixrate.field

import android.annotation.SuppressLint
import android.app.AlertDialog
import android.app.Dialog
import android.content.ActivityNotFoundException
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.Color
import android.net.ConnectivityManager
import android.net.Network
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.Message
import android.text.InputType
import android.view.View
import android.view.Window
import android.view.WindowManager
import android.webkit.CookieManager
import android.webkit.URLUtil
import android.webkit.ValueCallback
import android.webkit.WebMessage
import android.webkit.WebMessagePort
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ProgressBar
import android.widget.TextView
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.activity.SystemBarStyle
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.core.content.FileProvider
import androidx.core.graphics.Insets
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.lifecycle.lifecycleScope
import java.io.ByteArrayInputStream
import java.io.File
import java.io.IOException
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.*

/** Uses the FixRate SPA with an origin-bound channel for bundled report pages. */
class WebWorkspaceActivity : ComponentActivity() {
    private val app get() = application as FieldApplication
    private val offline by viewModels<FieldViewModel>()
    private val connectivity by lazy { getSystemService(ConnectivityManager::class.java) }
    private val prefs by lazy { getSharedPreferences("web-workspace", MODE_PRIVATE) }
    private lateinit var browser: WebView
    private lateinit var status: LinearLayout
    private lateinit var message: TextView
    private lateinit var loader: ProgressBar
    @Volatile private var origin: WorkspaceOrigin? = null
    private var mainFrameFailed = false
    private var loginPageLoading = true
    private var loginInsets = Insets.NONE
    private var loginEdgeRequest = 0
    private var loginEdges = false
    private var defaultNavigationBarColor = Color.BLACK
    private var defaultNavigationBarContrast = false
    private var upgradeSessionAvailable = false
    private var fileResult: ValueCallback<Array<Uri>>? = null
    private var rawCamera: File? = null
    private var sessionLink: Job? = null
    private var linked: WorkspaceCredentials? = null
    private var downloadJob: Job? = null
    private var pendingDownload: StagedDownload? = null
    private var popup: Dialog? = null
    private var popupBrowser: WebView? = null
    private var reportPort: WebMessagePort? = null
    private var reportChannelReady = false
    private val reports by lazy { WorkspaceReport(app.store) }
    private val recoveryScreen = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        signalReport("recovery")
    }
    private var reportCaptureId: String? = null
    private val reportCamera = registerForActivityResult(FieldCamera()) { ok ->
        val id = reportCaptureId ?: return@registerForActivityResult
        lifecycleScope.launch {
            try {
                withContext(Dispatchers.IO) {
                    app.network.withLock {
                        val account = app.identity.value.account ?: return@withLock
                        val pending = app.store.pendingCapture(account)?.takeIf { it.id == id } ?: return@withLock
                        val raw = reportCameraFile(pending)
                        if (ok) reports.finishCamera(account, pending) { PhotoFiles.prepare(raw, it) }
                        else app.store.endCapture(account, id)
                        raw.delete()
                    }
                }
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                notifyFile("Не удалось прикрепить снимок. Откройте локальный черновик.")
            } finally {
                if (reportCaptureId == id) reportCaptureId = null
                signalReport("camera")
            }
        }
    }

    private fun reportCameraFile(capture: Capture) = File(app.captureDir, "${capture.id.toByteArray().sha256()}.jpg")

    private fun signalReport(kind: String) {
        if (origin?.contains(browser.url.orEmpty()) == true) {
            browser.evaluateJavascript("window.dispatchEvent(new Event('fixrate-report-$kind'))", null)
        }
    }

    private data class StagedDownload(
        val file: File, val workspace: String, val credentials: WorkspaceCredentials, val accountScope: String?,
    )

    private val saveDocument = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        val pending = pendingDownload ?: return@registerForActivityResult
        pendingDownload = null
        val destination = result.data?.data?.takeIf { result.resultCode == RESULT_OK && it.scheme == "content" }
        if (destination == null || !ownsDownload(pending)) {
            pending.file.delete()
            if (destination != null) notifyFile("Учётная запись изменилась. Скачайте файл заново.")
            return@registerForActivityResult
        }
        downloadJob = lifecycleScope.launch {
            try {
                withContext(Dispatchers.IO) {
                    val output = contentResolver.openOutputStream(destination, "w") ?: throw IOException()
                    output.use { out -> pending.file.inputStream().use { it.copyTo(out) } }
                }
                notifyFile("Файл сохранён.")
            } catch (error: Exception) {
                if (error is CancellationException) throw error
                notifyFile("Не удалось сохранить файл. Повторите выгрузку.")
            } finally {
                pending.file.delete()
            }
        }
    }

    private val openDocument = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        val data = it.data
        val uris = if (it.resultCode != RESULT_OK || data == null) emptyList() else buildList {
            data.data?.let(::add)
            data.clipData?.let { clip ->
                repeat(clip.itemCount.coerceAtMost(30)) { index -> clip.getItemAt(index).uri?.let(::add) }
            }
        }.filter { uri -> uri.scheme == "content" }.distinct()
        completeFile(uris.toTypedArray().takeIf { it.isNotEmpty() })
    }

    private val camera = registerForActivityResult(FieldCamera()) { ok ->
        val source = rawCamera
        rawCamera = null
        if (!ok || source == null) {
            source?.delete()
            completeFile(null)
        } else lifecycleScope.launch {
            var output: File? = null
            try {
                output = withContext(Dispatchers.IO) {
                    File.createTempFile("web-image-", ".jpg", app.captureDir).also { PhotoFiles.prepare(source, it) }
                }
                completeFile(arrayOf(cameraUri(output)))
            } catch (_: IOException) {
                output?.delete()
                completeFile(null)
                Toast.makeText(this@WebWorkspaceActivity, "Не удалось подготовить снимок.", Toast.LENGTH_SHORT).show()
            } finally {
                source.delete()
            }
        }
    }

    private val network = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) = runOnUiThread { showStatus() }
        override fun onLost(network: Network) = runOnUiThread { showStatus() }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        reportCaptureId = savedInstanceState?.getString("report-camera-id")
        enableEdgeToEdge(
            statusBarStyle = SystemBarStyle.dark(Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(Color.BLACK),
        )
        @Suppress("DEPRECATION")
        val navigationBarColor = window.navigationBarColor
        defaultNavigationBarColor = navigationBarColor
        if (Build.VERSION.SDK_INT >= 29) defaultNavigationBarContrast = window.isNavigationBarContrastEnforced
        window.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        val layout = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.BLACK)
            ViewCompat.setOnApplyWindowInsetsListener(this) { view, insets ->
                val system = insets.getInsets(WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout())
                val keyboard = insets.getInsets(WindowInsetsCompat.Type.ime())
                if (loginInsets != system) {
                    loginInsets = system
                    if (::browser.isInitialized) updateLoginEdges(browser.url)
                }
                view.setPadding(
                    system.left,
                    if (loginEdges) 0 else system.top,
                    system.right,
                    if (loginEdges) keyboard.bottom else maxOf(system.bottom, keyboard.bottom),
                )
                insets
            }
        }
        browser = WebView(this).apply { setBackgroundColor(Color.rgb(2, 7, 6)) }
        loader = ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal).apply { visibility = View.GONE }
        status = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            visibility = View.GONE
            setBackgroundColor(Color.WHITE)
        }
        message = TextView(this).apply { setPadding(24, 14, 24, 6) }
        status.addView(message)
        status.addView(LinearLayout(this).apply {
            addView(action("Повторить") { origin?.let { load(it) } ?: serverDialog() }, weighted())
            addView(action("Сервер") { serverDialog() }, weighted())
        })
        status.addView(action("Офлайн-задания") { openOffline() })
        layout.addView(loader, LinearLayout.LayoutParams(-1, -2))
        layout.addView(status, LinearLayout.LayoutParams(-1, -2))
        layout.addView(browser, LinearLayout.LayoutParams(-1, 0, 1f))
        installBrowserPolicy()
        setContentView(layout)
        ViewCompat.requestApplyInsets(layout)
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (browser.canGoBack()) browser.goBack() else finish()
            }
        })
        val previousOrigin = prefs.getString("origin", null)
        upgradeSessionAvailable = previousOrigin == null
        val saved = previousOrigin ?: app.identity.value.account?.origin
        val configured = saved?.let { runCatching { WorkspaceOrigin.parse(it, BuildConfig.DEBUG) }.getOrNull() }
        if (configured == null) serverDialog()
        else {
            origin = configured
            if (savedInstanceState?.getBundle("web-history")?.let { browser.restoreState(it) } == null) load(configured)
        }
        showStatus()
    }

    override fun onStart() {
        super.onStart()
        connectivity.registerDefaultNetworkCallback(network)
    }

    override fun onStop() {
        connectivity.unregisterNetworkCallback(network)
        CookieManager.getInstance().flush()
        super.onStop()
    }

    override fun onResume() {
        super.onResume()
        browser.url?.let(::linkSession)
        showStatus()
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putBundle("web-history", Bundle().also(browser::saveState))
        outState.putString("report-camera-id", reportCaptureId)
        super.onSaveInstanceState(outState)
    }

    override fun onDestroy() {
        closeReportChannel()
        popup?.dismiss()
        completeFile(null)
        downloadJob?.cancel()
        pendingDownload?.file?.delete()
        pendingDownload = null
        (browser.parent as? LinearLayout)?.removeView(browser)
        browser.destroy()
        super.onDestroy()
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun settingsFor(view: WebView, windows: Boolean) {
        view.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            allowFileAccess = false
            allowContentAccess = false
            mixedContentMode = android.webkit.WebSettings.MIXED_CONTENT_NEVER_ALLOW
            setSupportMultipleWindows(windows)
            mediaPlaybackRequiresUserGesture = true
            userAgentString = "$userAgentString FixRateAndroid/${BuildConfig.VERSION_NAME}" +
                if (view == browser && hasBundledSpa()) " FixRateReports/1" else ""
        }
        view.setDownloadListener { url, _, disposition, mime, size ->
            download(view, url.orEmpty(), disposition, mime, size)
        }
        CookieManager.getInstance().setAcceptThirdPartyCookies(view, false)
    }

    private fun allowsWorkbookResource(request: WebResourceRequest, workspace: WorkspaceOrigin): Boolean {
        val session = app.identity.value.session ?: return false
        val profile = session.account.profile
        if (session.account.origin != workspace.base || profile.role != "chief_engineer" ||
            session.expiresAt <= System.currentTimeMillis() ||
            profile.permissionProfile == "mvp" && "edit_source_workbook" !in profile.permissions ||
            !workspace.allowsWorkbookResource(request.url.toString(), profile.workbookEditorOrigin, request.isForMainFrame, BuildConfig.DEBUG)
        ) return false
        val web = workspaceCredentials(CookieManager.getInstance().getCookie(workspace.base))
        return web?.session == session.cookie && web.csrf == session.csrf
    }

    private fun workspaceResponse(request: WebResourceRequest, workspace: WorkspaceOrigin?, workbook: Boolean = false): WebResourceResponse? {
        val url = request.url.toString()
        if (workbook && workspace != null && allowsWorkbookResource(request, workspace)) return null
        if (workspace == null || !workspace.contains(url)) return WebResourceResponse(
            "text/plain", "utf-8", 403, "Forbidden", emptyMap(), ByteArrayInputStream(byteArrayOf()),
        )
        val asset = workspace.packagedAsset(url, request.method, request.isForMainFrame) ?: return null
        return bundledResponse(asset, workbook && BuildConfig.DEBUG && workspace.supportsLocalWorkbook)
    }

    private fun installBrowserPolicy() {
        settingsFor(browser, windows = true)
        browser.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean =
                origin?.let { workspace -> !workspace.contains(request.url.toString()) && !allowsWorkbookResource(request, workspace) } ?: true

            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? =
                workspaceResponse(request, origin, workbook = true)

            override fun onPageStarted(view: WebView, url: String, favicon: Bitmap?) {
                closeReportChannel()
                if (origin?.contains(url) != true) { view.stopLoading(); return }
                loginPageLoading = true
                mainFrameFailed = false
                showStatus()
            }

            override fun onPageFinished(view: WebView, url: String) {
                if (view.url == url) {
                    loginPageLoading = false
                    updateLoginEdges(url)
                }
                if (!mainFrameFailed) {
                    linkSession(url)
                    if (view.url == url) openReportChannel(url)
                }
            }

            override fun doUpdateVisitedHistory(view: WebView, url: String, reload: Boolean) {
                if (view.url == url) updateLoginEdges(url)
                if (!mainFrameFailed) linkSession(url)
            }

            override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                if (request.isForMainFrame) { mainFrameFailed = true; showStatus() }
            }

            override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
                if (request.isForMainFrame && response.statusCode >= 400) { mainFrameFailed = true; showStatus() }
            }
        }
        browser.webChromeClient = object : WebChromeClient() {
            override fun onCreateWindow(view: WebView, isDialog: Boolean, isUserGesture: Boolean, resultMsg: Message): Boolean =
                view == browser && openPopup(view, isUserGesture, resultMsg)

            override fun onCloseWindow(window: WebView) {
                if (window == popupBrowser) popup?.dismiss()
            }

            override fun onProgressChanged(view: WebView, progress: Int) {
                if (view != browser) return
                loader.progress = progress
                loader.visibility = if (progress == 100) View.GONE else View.VISIBLE
                if (progress == 100) updateLoginEdges(view.url)
            }

            override fun onShowFileChooser(
                view: WebView, callback: ValueCallback<Array<Uri>>, params: FileChooserParams,
            ): Boolean {
                completeFile(null)
                if (origin?.contains(view.url.orEmpty()) != true) {
                    callback.onReceiveValue(null)
                    return true
                }
                fileResult = callback
                val image = params.acceptTypes.flatMap { it.split(',') }.any {
                    it.trim() in setOf("image/*", "image/jpeg", ".jpg", ".jpeg")
                }
                if (image && params.isCaptureEnabled) launchCamera()
                else if (image) AlertDialog.Builder(this@WebWorkspaceActivity)
                    .setTitle("Добавить фотографию")
                    .setItems(arrayOf("Снять камерой", "Выбрать снимок")) { _, index ->
                        if (index == 0) launchCamera() else launchDocument(params)
                    }.setOnCancelListener { completeFile(null) }.show()
                else launchDocument(params)
                return true
            }
        }
    }

    private fun hasBundledSpa(): Boolean =
        runCatching { assets.open("workspace/index.html").use { true } }.getOrDefault(false)

    private fun closeReportChannel() {
        reportPort?.let { runCatching { it.close() } }
        reportPort = null
        reportChannelReady = false
    }

    private fun reportSession(workspace: WorkspaceOrigin, channel: WebMessagePort): Session? {
        if (channel != reportPort || origin?.base != workspace.base || !workspace.contains(browser.url.orEmpty())) return null
        val credentials = workspaceCredentials(CookieManager.getInstance().getCookie(workspace.base)) ?: return null
        return app.identity.value.session?.takeIf {
            it.account.origin == workspace.base && it.account.profile.role == "executor" &&
                it.expiresAt > System.currentTimeMillis() && it.cookie == credentials.session && it.csrf == credentials.csrf
        }
    }

    private fun openReportChannel(url: String) {
        val workspace = origin ?: return
        if (reportChannelReady || workspace.packagedAsset(url, "GET", true) != "workspace/index.html" || !hasBundledSpa()) return
        val channel = browser.createWebMessageChannel()
        reportPort = channel[0]
        channel[0].setWebMessageCallback(object : WebMessagePort.WebMessageCallback() {
            override fun onMessage(port: WebMessagePort, message: WebMessage) {
                val raw = message.data?.takeIf { it.length <= 256_000 } ?: return
                val command = runCatching { wireJson.parseToJsonElement(raw).jsonObject }.getOrNull() ?: return
                val id = (command["id"] as? JsonPrimitive)?.intOrNull ?: return
                lifecycleScope.launch {
                    val result = try {
                        buildJsonObject { put("id", id); put("result", reportCommand(workspace, port, command)) }
                    } catch (error: Exception) {
                        if (error is CancellationException && error !is kotlinx.coroutines.TimeoutCancellationException) throw error
                        buildJsonObject {
                            put("id", id)
                            put("error", (if (error is IllegalStateException || error is ApiFailure) error.message else null)
                                ?: "Не удалось выполнить локальную операцию. Данные не отмечены как отправленные.")
                        }
                    }
                    if (reportPort == port) runCatching { port.postMessage(WebMessage(result.toString())) }
                }
            }
        })
        try {
            browser.postWebMessage(WebMessage("fixrate-reports", arrayOf(channel[1])), Uri.parse(workspace.base))
            reportChannelReady = true
        } catch (_: IllegalStateException) {
            runCatching { channel[1].close() }
            closeReportChannel()
        }
    }

    private suspend fun reportCommand(workspace: WorkspaceOrigin, port: WebMessagePort, command: JsonObject): JsonElement {
        fun field(key: String) = command.getValue(key).jsonPrimitive.content
        val action = field("action")
        if (action == "prepare") {
            browser.url?.let(::linkSession)
            sessionLink?.join()
        }
        val session = reportSession(workspace, port)
        if (action == "profile") return wireJson.encodeToJsonElement(session?.account?.profile)
        val verified = checkNotNull(session) { "Войдите в тот же аккаунт FixRate, чтобы открыть локальный отчёт." }
        val account = verified.account
        if (action in setOf("openRecovery", "previewPhoto", "prepareCamera")) {
            val target = if (action == "prepareCamera") wireJson.decodeFromJsonElement<WorkspaceReportTarget>(command.getValue("target")) else null
            val taskId = target?.taskId ?: field("taskId")
            fun matches() = reportSession(workspace, port) == verified && Uri.parse(browser.url).path == "/executor/tasks/$taskId"
            check(matches()) { "Откройте нужный отчёт." }
            when (action) {
                "openRecovery" -> {
                    check(withContext(Dispatchers.IO) {
                        app.store.get(account, taskId)?.draft != null || app.store.pendingCapture(account)?.taskId == taskId
                    } && matches()) { "Локальный черновик недоступен для текущей сессии." }
                    recoveryScreen.launch(Intent(this, MainActivity::class.java).putExtra(MainActivity.EXTRA_RECOVERY_TASK, taskId))
                }
                "previewPhoto" -> {
                    val encoded = withContext(Dispatchers.IO) {
                        val id = field("photoId")
                        check(app.store.get(account, taskId)?.draft?.photos?.any { it.id == id && it.actKind == null } == true) {
                            "Снимок не найден в локальном отчёте."
                        }
                        PhotoFiles.preview(app.store.photoFile(account, taskId, id))
                    }
                    check(matches()) { "Сессия изменилась." }
                    return JsonPrimitive(encoded)
                }
                "prepareCamera" -> {
                    check(reportCaptureId == null) { "Сначала завершите предыдущую съёмку." }
                    val capture = withContext(Dispatchers.IO) {
                        app.network.withLock {
                            check(withContext(Dispatchers.Main) { matches() }) { "Сессия изменилась." }
                            reports.reserveCamera(account, checkNotNull(target), field("itemId"), field("phase"), field("viewKey"))
                        }
                    }
                    if (!matches()) {
                        app.store.endCapture(account, capture.id)
                        error("Сессия изменилась.")
                    }
                    val raw = reportCameraFile(capture)
                    reportCaptureId = capture.id
                    try {
                        check(raw.createNewFile())
                        reportCamera.launch(cameraUri(raw))
                    } catch (error: Exception) {
                        reportCaptureId = null
                        app.store.endCapture(account, capture.id)
                        raw.delete()
                        if (error is ActivityNotFoundException) error("На устройстве нет доступной камеры.")
                        throw error
                    }
                }
            }
            return JsonNull
        }
        if (action in setOf("save", "photo", "act", "remove")) {
            val target = wireJson.decodeFromJsonElement<WorkspaceReportTarget>(command.getValue("target"))
            check(Uri.parse(browser.url).path == "/executor/tasks/${target.taskId}") { "Откройте нужный отчёт." }
        }
        var staged: File? = null
        try {
            if (action == "photo" || action == "act") {
                val incoming = File.createTempFile("report-photo-", ".tmp", cacheDir)
                staged = incoming
                WorkspaceFiles.getBlob(browser, workspace, field("blob"), incoming, MAX_PHOTO_BYTES)
            }
            val result = withContext(Dispatchers.IO) {
                app.network.withLock {
                    check(withContext(Dispatchers.Main) { reportSession(workspace, port) == verified }) {
                        "Сессия изменилась. Откройте отчёт заново."
                    }
                    when (action) {
                        "list" -> wireJson.encodeToJsonElement(app.store.list(account).map { it.bundle.task })
                        "get" -> workspaceEntry(account, app.store.get(account, field("taskId")))
                        "prepare" -> {
                            val id = field("taskId")
                            val current = app.api(verified).task(id)
                            check(withContext(Dispatchers.Main) { reportSession(workspace, port) == verified }) { "Сессия изменилась." }
                            app.store.cache(account, current)
                            workspaceEntry(account, app.store.get(account, id))
                        }
                        "save", "photo", "act", "remove" -> {
                            val target = wireJson.decodeFromJsonElement<WorkspaceReportTarget>(command.getValue("target"))
                            val entry = when (action) {
                                "save" -> reports.save(account, target,
                                    wireJson.decodeFromJsonElement(command.getValue("text")),
                                    WorkspaceReportAction.valueOf(field("mode")))
                                "photo" -> reports.stagePhoto(account, target, field("itemId"), field("phase"), field("viewKey")) {
                                    PhotoFiles.prepare(checkNotNull(staged), it)
                                }
                                "act" -> reports.stageAct(account, target, field("kind")) {
                                    PhotoFiles.prepare(checkNotNull(staged), it)
                                }
                                else -> reports.removePhoto(account, target, field("photoId"))
                            }
                            workspaceEntry(account, entry)
                        }
                        else -> error("Команда недоступна.")
                    }
                }
            }
            if (action == "save" && field("mode") != "DRAFT") app.wakeSender()
            check(reportSession(workspace, port) == verified) { "Сессия изменилась. Откройте отчёт заново." }
            return result
        } finally {
            staged?.delete()
        }
    }

    private fun workspaceEntry(account: Account, entry: Entry?): JsonElement {
        if (entry == null) return JsonNull
        return buildJsonObject {
            if (app.store.pendingCapture(account)?.taskId == entry.bundle.task.id) put("cameraPending", true)
            workspaceReportJson.encodeToJsonElement(entry.bundle).jsonObject.forEach { (key, value) -> put(key, value) }
            entry.draft?.let { draft ->
                val data = wireJson.encodeToJsonElement(draft).jsonObject
                put("draft", JsonObject(data - "intent" + ("locked" to JsonPrimitive(draft.intent != null || draft.start)) +
                    ("photos" to JsonArray(draft.photos.map {
                    JsonObject(wireJson.encodeToJsonElement(it).jsonObject - "sha256")
                }))))
            }
        }
    }

    private fun openPopup(parent: WebView, gesture: Boolean, result: Message): Boolean {
        if (popup != null) return false
        val workspace = origin?.takeIf { it.allowsPopup(parent.url.orEmpty(), gesture) } ?: return false
        val transport = result.obj as? WebView.WebViewTransport ?: return false
        val dialog = Dialog(this)
        val child = WebView(this)
        settingsFor(child, windows = false)
        child.webChromeClient = parent.webChromeClient
        child.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                if (origin?.base == workspace.base && workspace.contains(request.url.toString())) return false
                if (request.isForMainFrame) {
                    notifyFile("Этот адрес не относится к вашему серверу FixRate.")
                    dialog.dismiss()
                }
                return true
            }

            override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? =
                workspaceResponse(request, workspace.takeIf { origin?.base == it.base })
        }
        dialog.requestWindowFeature(Window.FEATURE_NO_TITLE)
        dialog.window?.addFlags(WindowManager.LayoutParams.FLAG_SECURE)
        val content = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            addView(action("Закрыть отдельный экран") { dialog.dismiss() }, LinearLayout.LayoutParams(-1, -2))
            addView(child, LinearLayout.LayoutParams(-1, 0, 1f))
        }
        dialog.setContentView(content)
        dialog.setOnDismissListener {
            popup = null
            popupBrowser = null
            completeFile(null)
            child.stopLoading()
            content.removeView(child)
            child.destroy()
            CookieManager.getInstance().flush()
            parent.url?.let(::linkSession)
        }
        popup = dialog
        popupBrowser = child
        dialog.show()
        dialog.window?.setLayout(-1, -1)
        transport.webView = child
        result.sendToTarget()
        return true
    }

    private fun ownsDownload(download: StagedDownload): Boolean =
        origin?.base == download.workspace &&
            workspaceCredentials(CookieManager.getInstance().getCookie(download.workspace)) == download.credentials &&
            app.identity.value.account?.screenKey == download.accountScope

    private fun download(view: WebView, url: String, disposition: String?, mime: String?, size: Long) {
        if (pendingDownload != null || downloadJob?.isActive == true) {
            notifyFile("Дождитесь завершения предыдущей выгрузки.")
            return
        }
        val workspace = origin?.takeIf { it.contains(view.url.orEmpty()) } ?: return
        val kind = workspace.downloadTarget(url)
        if (kind == null || size > WORKSPACE_DOWNLOAD_LIMIT) {
            notifyFile("Неподдерживаемый формат или слишком большой файл.")
            return
        }
        val cookies = CookieManager.getInstance()
        val credentials = workspaceCredentials(cookies.getCookie(workspace.base))
        if (credentials == null) { notifyFile("Войдите повторно, чтобы скачать файл."); return }
        val accountScope = app.identity.value.account?.screenKey
        val mediaType = mime?.substringBefore(';')?.trim()
            ?.takeIf { Regex("[A-Za-z0-9.+-]+/[A-Za-z0-9.+-]+").matches(it) }
            ?: "application/octet-stream"
        val fileName = URLUtil.guessFileName(url, disposition, mediaType)
            .replace(Regex("[\\\\/:*?\"<>|\\p{Cntrl}]"), "_").take(160).trim().trimStart('.').ifBlank { "fixrate-file" }
        val cookie = if (kind == WorkspaceDownloadTarget.HTTP) cookies.getCookie(url) else null
        downloadJob = lifecycleScope.launch {
            var file: File? = null
            try {
                val staged = withContext(Dispatchers.IO) { File.createTempFile("workspace-download-", ".tmp", cacheDir).also { file = it } }
                when (kind) {
                    WorkspaceDownloadTarget.HTTP -> withContext(Dispatchers.IO) {
                        WorkspaceFiles.get(workspace, url, cookie ?: throw IOException(), staged)
                    }
                    WorkspaceDownloadTarget.BLOB -> WorkspaceFiles.getBlob(view, workspace, url, staged)
                }
                val ready = StagedDownload(staged, workspace.base, credentials, accountScope)
                if (!ownsDownload(ready)) throw IOException()
                pendingDownload = ready
                try {
                    saveDocument.launch(Intent(Intent.ACTION_CREATE_DOCUMENT).apply {
                        addCategory(Intent.CATEGORY_OPENABLE)
                        type = mediaType
                        putExtra(Intent.EXTRA_TITLE, fileName)
                    })
                    file = null
                } catch (error: Exception) {
                    pendingDownload = null
                    throw error
                }
            } catch (error: Exception) {
                if (error is CancellationException && error !is kotlinx.coroutines.TimeoutCancellationException) throw error
                notifyFile("Не удалось подготовить файл. Повторите выгрузку.")
            } finally {
                file?.delete()
            }
        }
    }

    private fun notifyFile(message: String) {
        Toast.makeText(this, message, Toast.LENGTH_SHORT).show()
    }

    private fun bundledResponse(asset: String, localWorkbook: Boolean): WebResourceResponse? {
        val mime = when (asset.substringAfterLast('.')) {
            "html" -> "text/html"
            "js" -> "text/javascript"
            "css" -> "text/css"
            "woff2" -> "font/woff2"
            "svg" -> "image/svg+xml"
            "png" -> "image/png"
            "webp" -> "image/webp"
            "ico" -> "image/x-icon"
            else -> return null
        }
        val stream = try { assets.open(asset) } catch (_: IOException) { return null }
        val headers = mutableMapOf("X-FixRate-Workspace" to "bundled", "X-Content-Type-Options" to "nosniff")
        if (mime == "text/html") {
            headers["Cache-Control"] = "no-store"
            headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; " +
                "img-src 'self' data: blob:; connect-src 'self' blob:; worker-src 'self' blob:; " +
                "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'" +
                if (localWorkbook) "; frame-src 'self' http://localhost:*" else ""
        }
        return WebResourceResponse(mime, if (mime.startsWith("text/")) "UTF-8" else null, 200, "OK", headers, stream)
    }

    private fun load(workspace: WorkspaceOrigin) {
        val changed = origin?.base?.let { it != workspace.base } == true
        if (changed) popup?.dismiss()
        closeReportChannel()
        origin = workspace
        prefs.edit().putString("origin", workspace.base).apply()
        sessionLink?.cancel()
        linked = null
        mainFrameFailed = false
        val entry = "${workspace.base}/"
        if (changed) {
            browser.stopLoading()
            browser.clearHistory()
            CookieManager.getInstance().removeAllCookies { browser.loadUrl(entry) }
        } else if (upgradeSessionAvailable) {
            upgradeSessionAvailable = false
            val local = app.identity.value.session?.takeIf {
                it.account.origin == workspace.base && it.expiresAt > System.currentTimeMillis()
            }
            val cookies = CookieManager.getInstance()
            if (local != null && workspaceCredentials(cookies.getCookie(entry)) == null) {
                val secure = if (entry.startsWith("https:")) "; Secure" else ""
                cookies.setCookie(entry, "fixrate_session=${local.cookie}; Path=/; HttpOnly$secure")
                cookies.setCookie(entry, "fixrate_csrf=${local.csrf}; Path=/$secure")
            }
            browser.loadUrl(entry)
        } else browser.loadUrl(entry)
    }

    private fun linkSession(url: String) {
        val workspace = origin?.takeIf { it.contains(url) } ?: return
        val cookies = workspaceCredentials(CookieManager.getInstance().getCookie(workspace.base))
        if (cookies == null) {
            if (Uri.parse(url).path == "/login" && app.identity.value.session?.account?.origin == workspace.base) {
                sessionLink?.cancel()
                linked = null
                lifecycleScope.launch(Dispatchers.IO) {
                    app.network.withLock {
                        val stillSignedOut = withContext(Dispatchers.Main) {
                            origin?.base == workspace.base &&
                                workspaceCredentials(CookieManager.getInstance().getCookie(workspace.base)) == null
                        }
                        if (stillSignedOut && app.identity.value.account?.origin == workspace.base) app.useIdentity(Identity())
                    }
                }
            }
            return
        }
        if (linked == cookies && app.identity.value.session?.cookie == cookies.session || sessionLink?.isActive == true) return
        sessionLink = lifecycleScope.launch {
            val candidate = Session(Account(workspace.base, Profile("", "", "", "")), cookies.session, cookies.csrf,
                System.currentTimeMillis() + 8 * 60 * 60 * 1000)
            fun matches() = origin?.base == workspace.base &&
                workspaceCredentials(CookieManager.getInstance().getCookie(workspace.base)) == cookies
            val verified = try {
                withContext(Dispatchers.IO) {
                    val profile = FieldApi(workspace.base, candidate).currentProfile()
                    val session = candidate.copy(account = Account(workspace.base, profile))
                    app.network.withLock {
                        if (!withContext(Dispatchers.Main) { matches() }) return@withLock null
                        app.useIdentity(Identity(session.account, session))
                        profile
                    }
                }
            } catch (error: IOException) {
                if (error is ApiFailure && error.status == 401 && matches()) withContext(Dispatchers.IO) {
                    app.network.withLock {
                        val active = app.identity.value.session
                        if (active?.account?.origin == workspace.base && active.cookie == cookies.session) app.expire(active)
                    }
                }
                null
            } ?: return@launch
            linked = cookies
            app.wakeSender()
            if (verified.role == "executor") offline.refresh()
        }
    }

    private fun canShowLoginEdges(url: String?): Boolean =
        url != null && url == browser.url && origin?.contains(url) == true &&
            Uri.parse(url).path?.trimEnd('/') == "/login" && hasBundledSpa() &&
            !loginPageLoading && !mainFrameFailed && status.visibility == View.GONE && loader.visibility == View.GONE

    private fun updateLoginEdges(url: String?) {
        val request = ++loginEdgeRequest
        if (!canShowLoginEdges(url)) {
            setLoginEdges(false)
            return
        }
        val density = browser.resources.displayMetrics.density
        val top = loginInsets.top / density
        val bottom = loginInsets.bottom / density
        browser.evaluateJavascript("""
            (() => {
                if (!/^\/login\/?$/.test(location.pathname)) return false;
                const root = document.documentElement;
                root.style.setProperty('--fixrate-login-top', '${top}px');
                root.style.setProperty('--fixrate-login-bottom', '${bottom}px');
                root.dataset.fixrateLoginEdges = 'true';
                return true;
            })()
        """.trimIndent()) { ready ->
            if (!isDestroyed && request == loginEdgeRequest && browser.url == url) {
                setLoginEdges(ready == "true" && canShowLoginEdges(url))
            }
        }
    }

    @Suppress("DEPRECATION")
    private fun setLoginEdges(enabled: Boolean) {
        if (loginEdges == enabled) return
        loginEdges = enabled
        if (!enabled && origin?.contains(browser.url.orEmpty()) == true) {
            browser.evaluateJavascript("document.documentElement?.removeAttribute('data-fixrate-login-edges')", null)
        }
        window.navigationBarColor = if (enabled) Color.TRANSPARENT else defaultNavigationBarColor
        if (Build.VERSION.SDK_INT >= 29) window.isNavigationBarContrastEnforced = !enabled && defaultNavigationBarContrast
        (browser.parent as? View)?.let(ViewCompat::requestApplyInsets)
    }

    private fun showStatus() {
        val disconnected = connectivity.activeNetwork == null
        status.visibility = if (mainFrameFailed || disconnected) View.VISIBLE else View.GONE
        message.text = if (mainFrameFailed) "Сервер FixRate недоступен." else "Нет сети."
        updateLoginEdges(browser.url)
    }

    private fun openOffline() {
        val workspace = origin
        val current = app.identity.value
        val web = workspace?.let { workspaceCredentials(CookieManager.getInstance().getCookie(it.base)) }
        if (workspace != null && (current.account?.origin != workspace.base ||
                web != null && current.session?.cookie != web.session)) {
            Toast.makeText(this, "Откройте задания при связи при первом входе.", Toast.LENGTH_LONG).show()
            return
        }
        startActivity(Intent(this, MainActivity::class.java))
    }

    private fun serverDialog() {
        val input = EditText(this).apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_URI
            hint = "https://fixrate.example"
            setText(origin?.base.orEmpty())
        }
        val dialog = AlertDialog.Builder(this).setTitle("Сервер FixRate").setView(input)
            .setPositiveButton("Открыть", null).setNegativeButton("Отмена", null).create()
        dialog.setOnShowListener {
            dialog.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener {
                val parsed = runCatching { WorkspaceOrigin.parse(input.text.toString(), BuildConfig.DEBUG) }
                parsed.onSuccess { load(it); dialog.dismiss() }.onFailure { input.error = it.message }
            }
        }
        dialog.show()
    }

    private fun launchCamera() {
        try {
            rawCamera = File.createTempFile("web-capture-", ".jpg", app.captureDir)
            camera.launch(cameraUri(checkNotNull(rawCamera)))
        } catch (_: ActivityNotFoundException) {
            rawCamera?.delete()
            rawCamera = null
            completeFile(null)
        } catch (_: IOException) {
            completeFile(null)
        }
    }

    private fun launchDocument(params: WebChromeClient.FileChooserParams) {
        try { openDocument.launch(params.createIntent()) }
        catch (_: ActivityNotFoundException) { completeFile(null) }
    }

    private fun completeFile(value: Array<Uri>?) {
        val pending = fileResult
        fileResult = null
        pending?.onReceiveValue(value)
    }

    private fun cameraUri(file: File): Uri =
        FileProvider.getUriForFile(this, "$packageName.capture", file)

    private fun action(caption: String, click: () -> Unit) = Button(this).apply {
        text = caption
        setOnClickListener { click() }
    }

    private fun weighted() = LinearLayout.LayoutParams(0, -2, 1f)
}
