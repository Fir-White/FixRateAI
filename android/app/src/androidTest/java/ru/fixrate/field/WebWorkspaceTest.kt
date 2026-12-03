package ru.fixrate.field

import android.graphics.Color
import android.os.ParcelFileDescriptor
import android.graphics.drawable.ColorDrawable
import android.net.ConnectivityManager
import android.view.View
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.WebView
import androidx.core.view.WindowCompat
import androidx.core.view.ViewCompat
import androidx.core.view.WindowInsetsCompat
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.io.File
import kotlinx.serialization.json.JsonPrimitive
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class WebWorkspaceTest {
    @Test fun systemBarsHaveBlackBackdropAndLightIcons() {
        ActivityScenario.launch(WebWorkspaceActivity::class.java).use { scenario ->
            scenario.onActivity { activity ->
                val content = activity.findViewById<ViewGroup>(android.R.id.content).getChildAt(0)
                assertEquals(Color.BLACK, (content.background as? ColorDrawable)?.color)
                val insets = WindowCompat.getInsetsController(activity.window, content)
                assertFalse(insets.isAppearanceLightStatusBars)
                assertFalse(insets.isAppearanceLightNavigationBars)
            }
        }
    }

    @Test fun loginBackgroundReachesSystemBarsWithoutMovingControlsUnderThem() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val port = InstrumentationRegistry.getArguments().getString("authEdgesPort")?.toIntOrNull()
        assumeTrue(port != null)
        val origin = "http://10.0.2.2:$port"
        val prefs = instrumentation.targetContext.getSharedPreferences("web-workspace", 0)
        val previous = prefs.getString("origin", null)
        prefs.edit().putString("origin", origin).commit()
        try {
            ActivityScenario.launch(WebWorkspaceActivity::class.java).use { scenario ->
                waitFor("bundled login") {
                    script(scenario, "Boolean(document.querySelector('#login-email') && document.querySelector('.auth-aurora'))") == "true"
                }
                fun verticalInsets(): List<Int> {
                    var values = emptyList<Int>()
                    scenario.onActivity { activity ->
                        val web = checkNotNull(findWebView(activity.window.decorView))
                        val root = activity.findViewById<ViewGroup>(android.R.id.content).getChildAt(0)
                        val bars = ViewCompat.getRootWindowInsets(root)!!.getInsets(
                            WindowInsetsCompat.Type.systemBars() or WindowInsetsCompat.Type.displayCutout(),
                        )
                        val parent = IntArray(2).also(root::getLocationInWindow)
                        val child = IntArray(2).also(web::getLocationInWindow)
                        values = listOf(child[1] - parent[1], parent[1] + root.height - child[1] - web.height, bars.top, bars.bottom)
                    }
                    return values
                }
                waitFor("login WebView reaches both system bars") {
                    val (top, bottom, systemTop, systemBottom) = verticalInsets()
                    systemTop > 0 && systemBottom > 0 && top == 0 && bottom == 0
                }
                assertEquals("true", script(scenario, """
                    (() => {
                        const style = getComputedStyle(document.querySelector('.auth-panel'));
                        const root = document.documentElement.style;
                        const top = parseFloat(root.getPropertyValue('--fixrate-login-top'));
                        const bottom = parseFloat(root.getPropertyValue('--fixrate-login-bottom'));
                        return top > 0 && bottom > 0 && parseFloat(style.paddingTop) >= 28 + top - .1 &&
                            parseFloat(style.paddingBottom) >= 24 + bottom - .1;
                    })()
                """.trimIndent()))
                val link = JSONObject(checkNotNull(script(scenario, """
                    (() => {
                        const link = document.querySelector('a[href="/register"]');
                        link.scrollIntoView({ block: 'center', behavior: 'instant' });
                        const rect = link.getBoundingClientRect();
                        return {
                            x: Math.round((rect.left + rect.width / 2) * devicePixelRatio),
                            y: Math.round((rect.top + rect.height / 2) * devicePixelRatio),
                        };
                    })()
                """.trimIndent())))
                val location = IntArray(2)
                scenario.onActivity { checkNotNull(findWebView(it.window.decorView)).getLocationOnScreen(location) }
                val x = location[0] + link.getInt("x")
                val y = location[1] + link.getInt("y")
                ParcelFileDescriptor.AutoCloseInputStream(
                    instrumentation.uiAutomation.executeShellCommand("input tap $x $y"),
                ).use { it.readBytes() }
                waitFor("registration restores its native padding") {
                    val (top, bottom, systemTop, systemBottom) = verticalInsets()
                    script(scenario, "location.pathname === '/register'") == "true" && top == systemTop && bottom == systemBottom
                }
                scenario.onActivity {
                    val web = checkNotNull(findWebView(it.window.decorView))
                    assertTrue("Physical registration navigation must leave a Back entry", web.canGoBack())
                    web.goBack()
                }
                waitFor("Back restores the login background") {
                    val (top, bottom) = verticalInsets()
                    script(scenario, "location.pathname === '/login'") == "true" && top == 0 && bottom == 0
                }
            }
        } finally {
            prefs.edit().putString("origin", previous).commit()
        }
    }

    @Test fun webReportKeepsBoundCameraPhotoAcrossActivityRecreationAndOpensOnlineRecovery() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val port = InstrumentationRegistry.getArguments().getString("isolatedFixRatePort")?.toIntOrNull()
        val password = InstrumentationRegistry.getArguments().getString("syntheticPassword")
        assumeTrue(port != null && password != null)
        val origin = "http://10.0.2.2:$port"
        val app = instrumentation.targetContext.applicationContext as FieldApplication
        val old = app.identity.value
        val config = app.getSharedPreferences("web-workspace", 0)
        val priorOrigin = config.getString("origin", null)
        val bootstrap = FieldApi(origin).login("fixrate-demo-1@example.test", checkNotNull(password))
        val api = FieldApi(origin, bootstrap)
        val initial = api.list(false).single { "чистка учебного узла" in it.title }
        val live = api.apply(initial.id, IntentRecord(Step.START, initial.revision), Draft(initial.revision, start = true))
        val account = bootstrap.account
        val path = "$origin/executor/tasks/${live.task.id}"
        fun shell(command: String) { ParcelFileDescriptor.AutoCloseInputStream(instrumentation.uiAutomation.executeShellCommand(command)).use { it.readBytes() } }
        config.edit().putString("origin", origin).commit()
        app.useIdentity(Identity(account, bootstrap))
        CookieManager.getInstance().apply {
            setCookie(origin, "fixrate_session=${bootstrap.cookie}; Path=/; HttpOnly")
            setCookie(origin, "fixrate_csrf=${bootstrap.csrf}; Path=/")
            flush()
        }
        try {
            ActivityScenario.launch(WebWorkspaceActivity::class.java).use { window ->
                window.onActivity { findWebView(it.window.decorView)!!.loadUrl(path) }
                val showPhotos = "Array.from(document.querySelectorAll('.journey-steps button')).find(b=>b.textContent.includes('Фото'))?.click()"
                waitFor("editable report inside the WebView") {
                    script(window, "Boolean(document.querySelector('.execution-checklist input:not(:disabled)'))") == "true"
                }
                script(window, showPhotos)
                shell("cmd connectivity airplane-mode enable")
                val connection = app.getSystemService(ConnectivityManager::class.java)
                waitFor("airplane mode without a default network") { connection.activeNetwork == null }
                shell("settings put global always_finish_activities 1")
                script(window, """document.querySelector('button[aria-label^="Снять фото до:"]').click()""")
                waitFor("native camera opens with a reserved report photo") {
                    app.store.pendingCapture(account) != null &&
                        instrumentation.uiAutomation.rootInActiveWindow?.packageName?.toString()?.contains("camera", ignoreCase = true) == true
                }
                val capture = requireNotNull(app.store.pendingCapture(account))
                assertEquals(live.task.id, capture.taskId)
                assertEquals(live.execution!!.id, capture.executionId)
                val raw = File(app.captureDir, "${capture.id.toByteArray().sha256()}.jpg")
                val camera = instrumentation.uiAutomation.rootInActiveWindow.packageName.toString()
                fun node(vararg ids: String) = ids.firstNotNullOfOrNull { id ->
                    instrumentation.uiAutomation.rootInActiveWindow?.findAccessibilityNodeInfosByViewId("$camera:id/$id")?.firstOrNull()
                }
                waitFor("system camera shutter") { node("shutter_button", "shutter")?.performAction(16) == true }
                waitFor("system camera confirmation") { node("done_button", "btn_done", "review_done", "button_done")?.performAction(16) == true }
                waitFor("same photo saved after Activity recreation") {
                    app.store.get(account, live.task.id)?.draft?.photos?.singleOrNull()?.id == capture.id &&
                        app.store.pendingCapture(account) == null && !raw.exists()
                }
                shell("settings put global always_finish_activities 0")
                waitFor("restored WebView") { script(window, "document.querySelector('main h1')?.textContent")?.contains(live.task.title) == true }
                script(window, showPhotos)
                waitFor("saved camera photo is visible and can be opened") {
                    script(window, "Array.from(document.querySelectorAll('button')).some(b=>b.textContent==='Открыть фото до на телефоне')") == "true"
                }
                script(window, "Array.from(document.querySelectorAll('button')).find(b=>b.textContent==='Открыть фото до на телефоне').click()")
                waitFor("local photo pixels load") {
                    script(window, "document.querySelector('[role=dialog] img')?.naturalWidth > 0") == "true"
                }
                shell("cmd connectivity airplane-mode disable")
                waitFor("Android reconnected") { connection.activeNetwork != null }
                api.apply(live.task.id, IntentRecord(Step.SAVE, live.task.revision, live.execution.id), Draft(live.task.revision, live.execution.id, narrative = "Изменение сервера"))
                window.onActivity { findWebView(it.window.decorView)!!.reload() }
                waitFor("online conflict recovery action") {
                    script(window, "Array.from(document.querySelectorAll('button')).some(b=>b.textContent==='Открыть локальный черновик')") == "true"
                }
                script(window, "Array.from(document.querySelectorAll('button')).find(b=>b.textContent==='Открыть локальный черновик').click()")
                waitFor("native recovery for this specific task") {
                    instrumentation.uiAutomation.rootInActiveWindow?.findAccessibilityNodeInfosByText("Сверить с сервером")?.isNotEmpty() == true
                }
                val compare = instrumentation.uiAutomation.rootInActiveWindow.findAccessibilityNodeInfosByText("Сверить с сервером").first()
                if (!compare.performAction(16)) assertTrue(compare.parent.performAction(16))
                waitFor("local photo retained after safe revision comparison") {
                    val draft = app.store.get(account, live.task.id)?.draft
                    draft?.baseRevision == live.task.revision + 1 && draft.photos.singleOrNull()?.id == capture.id && !draft.queued
                }
                shell("input keyevent KEYCODE_BACK")
                waitFor("recovered WebView report becomes editable again") {
                    script(window, "Boolean(document.querySelector('.execution-checklist input:not(:disabled)'))") == "true"
                }
            }
        } finally {
            shell("settings put global always_finish_activities 0")
            shell("cmd connectivity airplane-mode disable")
            config.edit().putString("origin", priorOrigin).commit()
            CookieManager.getInstance().removeAllCookies(null)
            app.useIdentity(old)
        }
    }

    @Test fun originalMobileWebLoginOpensExecutorWorkspaceAndCachesTasks() {
        val args = InstrumentationRegistry.getArguments()
        val port = (args.getString("workspacePort") ?: args.getString("isolatedFixRatePort"))?.toIntOrNull()
        val password = args.getString("workspacePassword") ?: args.getString("syntheticPassword")
        assumeTrue(port != null && port in 1..65535 && password != null)
        val origin = "http://10.0.2.2:$port"
        val app = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext as FieldApplication
        val previous = app.identity.value
        val config = app.getSharedPreferences("web-workspace", 0)
        val priorOrigin = config.getString("origin", null)
        config.edit().putString("origin", origin).commit()
        try {
            ActivityScenario.launch(WebWorkspaceActivity::class.java).use { window ->
                waitFor("existing FixRate login") {
                    script(window, "document.querySelector('#login-title')?.textContent === 'Вход в систему'") == "true"
                }
                waitFor("existing HTML login form") {
                    script(window, "Boolean(document.querySelector('#login-email') && document.querySelector('#login-password'))") == "true"
                }
                val escaped = JsonPrimitive(checkNotNull(password)).toString()
                script(window, """
                    (() => {
                        const setInput = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
                        for (const [id, value] of [['login-email', 'fixrate-demo-1@example.test'], ['login-password', $escaped]]) {
                            const field = document.getElementById(id);
                            setInput.call(field, value);
                            field.dispatchEvent(new Event('input', { bubbles: true }));
                        }
                        return true;
                    })()
                """.trimIndent())
                script(window, "document.querySelector('#login-email').form.querySelector('button[type=submit]').click()")
                waitFor("executor workspace in the original SPA") {
                    script(window, "location.pathname === '/executor' && document.querySelector('main h1')?.textContent === 'Мой день'") == "true"
                }
                waitFor("mobile web session validated and task cached") {
                    app.identity.value.account?.takeIf { it.origin == origin && it.profile.role == "executor" }?.let {
                        app.store.list(it).any { entry ->
                            entry.bundle.task.title.contains("чистка учебного узла") && entry.bundle.checklist().any(Check::photoRequired)
                        }
                    } == true
                }
            }
        } finally {
            config.edit().putString("origin", priorOrigin).commit()
            CookieManager.getInstance().removeAllCookies(null)
            app.useIdentity(previous)
        }
    }

    private fun script(window: ActivityScenario<WebWorkspaceActivity>, js: String): String? {
        val received = CountDownLatch(1)
        var result: String? = null
        window.onActivity {
            checkNotNull(findWebView(it.window.decorView)).evaluateJavascript(js) { value ->
                result = value
                received.countDown()
            }
        }
        assertTrue("WebView did not respond", received.await(8, TimeUnit.SECONDS))
        return result
    }

    private fun findWebView(view: View): WebView? {
        if (view is WebView) return view
        if (view is ViewGroup) for (i in 0 until view.childCount) findWebView(view.getChildAt(i))?.let { return it }
        return null
    }

    private fun waitFor(label: String, condition: () -> Boolean) {
        val deadline = System.nanoTime() + 30_000_000_000L
        while (System.nanoTime() < deadline) {
            if (condition()) return
            Thread.sleep(150)
        }
        fail("Timed out: $label")
    }
}
