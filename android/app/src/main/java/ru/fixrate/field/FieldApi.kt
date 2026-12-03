package ru.fixrate.field

import java.io.File
import java.io.IOException
import java.io.InputStream
import java.util.concurrent.TimeUnit
import kotlinx.serialization.Serializable
import kotlinx.serialization.SerializationException
import kotlinx.serialization.json.*
import okhttp3.Cookie
import okhttp3.HttpUrl.Companion.toHttpUrlOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.asRequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response

private const val AUTH = "api/v1/auth"
private const val MAINTENANCE = "api/v1/maintenance"
internal const val MAX_PHOTO_BYTES = 10_485_760L
private val jsonType = "application/json".toMediaType()
private val jpegType = "image/jpeg".toMediaType()
private val client = OkHttpClient.Builder().followRedirects(false).followSslRedirects(false)
    .retryOnConnectionFailure(false).callTimeout(45, TimeUnit.SECONDS).build()
// A read may retry a stale TCP connection after the device changes networks.
// Mutations leave any uncertain outcome to SyncEngine's persisted intent.
private val readClient = client.newBuilder().retryOnConnectionFailure(true).build()

class ApiFailure(val status: Int, override val message: String) : IOException(message)

fun serverOrigin(value: String, allowLocalHttp: Boolean): String {
    val url = requireNotNull(value.trim().toHttpUrlOrNull()) { "Введите адрес сервера, например https://fixrate.example." }
    require(url.isHttps || allowLocalHttp && url.host in setOf("127.0.0.1", "localhost", "10.0.2.2", "::1")) {
        "Для подключения нужен HTTPS."
    }
    require(url.username.isEmpty() && url.password.isEmpty() && url.encodedPath == "/" &&
        url.query == null && url.fragment == null) { "Укажите только адрес сервера без пути и параметров." }
    return url.toString().trimEnd('/')
}

class FieldApi(
    private val origin: String,
    private val session: Session? = null,
    private val fileFor: (Pair<String, String>) -> File = { error("Нет локального хранилища") },
) : ReportRemote {
    init { require(session == null || session.account.origin == origin) }

    fun login(email: String, password: String, siteId: String? = null): Session =
        loginResponse("$AUTH/login", buildJsonObject {
            put("email", email); put("password", password)
            siteId?.let { put("site_id", it) }
        })

    fun sites(): List<Site> = read("$AUTH/sites")
    internal fun currentProfile(): Profile = read<ProfilePayload>("$AUTH/session").profile
    fun switchSite(id: String): Session = loginResponse("$AUTH/site", buildJsonObject { put("site_id", id) })
    fun logout() { call("$AUTH/logout", "POST", "".toRequestBody()).close() }
    fun list(quality: Boolean): List<Task> = read("$MAINTENANCE/ui/${if (quality) "quality" else "tasks"}")
    override fun task(id: String): Bundle = read("$MAINTENANCE/ui/tasks/${segment(id)}")

    fun review(task: Task, reportId: String, verdict: String, reason: String, late: String): Bundle =
        write("$MAINTENANCE/tasks/${segment(task.id)}/review", "POST", buildJsonObject {
            put("expected_revision", task.revision); put("execution_id", reportId)
            put("verdict", verdict); put("reason", reason)
            if (late.isNotBlank()) put("late_reason", late)
        })

    fun verifyAct(task: Task, act: Act, reason: String): Bundle = write(
        "$MAINTENANCE/tasks/${segment(task.id)}/acts/${segment(act.id)}/verify", "POST",
        buildJsonObject { put("expected_revision", task.revision); put("reason", reason) },
    )

    fun photoBytes(id: String): ByteArray = photoBody(id) { stream ->
        val output = java.io.ByteArrayOutputStream()
        val buffer = ByteArray(32 * 1024)
        while (true) {
            val count = stream.read(buffer)
            if (count < 0) break
            if (output.size() + count > MAX_PHOTO_BYTES) throw IOException("Файл превышает лимит")
            output.write(buffer, 0, count)
        }
        output.toByteArray()
    }

    override fun photoHash(id: String): String = photoBody(id) { stream ->
        // The same size cap applies to both preview and reconciliation.
        val data = stream.readNBytesCompat(MAX_PHOTO_BYTES.toInt() + 1)
        if (data.size > MAX_PHOTO_BYTES) throw IOException("Файл превышает лимит")
        data.sha256()
    }

    private fun <T> photoBody(id: String, read: (InputStream) -> T): T =
        call("$MAINTENANCE/photos/${segment(id)}/content").use { response ->
            val body = response.body ?: throw IOException("Пустой файл")
            if (body.contentLength() > MAX_PHOTO_BYTES) throw IOException("Файл превышает лимит")
            body.byteStream().use(read)
        }

    override fun apply(id: String, intent: IntentRecord, draft: Draft): Bundle {
        val path = "$MAINTENANCE/tasks/${segment(id)}"
        val payload = buildJsonObject { put("expected_revision", intent.revision) }
        return when (intent.step) {
            Step.START -> write("$path/start", "POST", payload)
            Step.SUBMIT -> write("$path/submit", "POST", payload)
            Step.SAVE -> write("$path/report", "PUT", buildJsonObject {
                put("expected_revision", intent.revision)
                put("narrative", draft.narrative.orEmpty())
                put("answers", wireJson.encodeToJsonElement(draft.answers))
                put("actual", wireJson.encodeToJsonElement(draft.actual))
                put("readings", wireJson.encodeToJsonElement(draft.readings.orEmpty()))
            })
            Step.PHOTO -> {
                val photo = draft.photos.single { it.id == intent.photoId }
                val file = fileFor(id to photo.id)
                if (file.length() !in 1..MAX_PHOTO_BYTES || !file.isFile || file.sha256() != photo.sha256) {
                    throw ApiFailure(422, "Локальный снимок отсутствует или повреждён. Прикрепите новый.")
                }
                val body = MultipartBody.Builder().setType(MultipartBody.FORM)
                    .addFormDataPart("expected_revision", intent.revision.toString())
                    .apply {
                        if (photo.actKind != null) addFormDataPart("kind", photo.actKind)
                        else {
                            addFormDataPart("checklist_item_id", photo.itemId)
                            addFormDataPart("phase", photo.phase)
                            addFormDataPart("view_key", photo.viewKey)
                        }
                    }
                    .addFormDataPart("file", "evidence.jpg", file.asRequestBody(jpegType)).build()
                call("$path/${if (photo.actKind == null) "photos" else "acts"}", "POST", body).decode()
            }
        }
    }

    private fun loginResponse(path: String, body: JsonObject): Session {
        val requestUrl = "$origin/$path".toHttpUrlOrNull() ?: throw IOException()
        return call(path, "POST", body.toString().toRequestBody(jsonType)).use { response ->
            val cookie = Cookie.parseAll(requestUrl, response.headers).lastOrNull { it.name == "fixrate_session" }
                ?: throw IOException("Сервер не вернул сессию.")
            val auth = response.decode<AuthPayload>()
            Session(Account(origin, auth.profile), cookie.value, auth.csrfToken, cookie.expiresAt)
        }
    }

    private inline fun <reified T> read(path: String): T = call(path).decode()
    private inline fun <reified T> write(path: String, method: String, body: JsonObject): T =
        call(path, method, body.toString().toRequestBody(jsonType)).decode()

    private fun call(path: String, method: String = "GET", body: RequestBody? = null): Response {
        val request = Request.Builder().url("$origin/$path").method(method, body).apply {
            header("Accept", "application/json, image/*")
            session?.let {
                if (it.expiresAt <= System.currentTimeMillis()) throw ApiFailure(401, "Сессия истекла. Войдите снова.")
                header("Cookie", "fixrate_session=${it.cookie}")
                if (method != "GET") header("X-CSRF-Token", it.csrf)
            }
        }.build()
        val response = (if (method == "GET") readClient else client).newCall(request).execute()
        if (!response.isSuccessful) response.use {
            val problem = runCatching {
                val data = wireJson.parseToJsonElement(it.peekBody(32_768).string()).jsonObject
                (data["error"] as? JsonObject)?.get("message")?.jsonPrimitive?.contentOrNull
                    ?: (data["detail"] as? JsonPrimitive)?.contentOrNull
            }.getOrNull()
            val requestId = response.header("X-Request-ID")?.takeIf { id -> id.matches(Regex("[A-Za-z0-9-]{1,64}")) }
            val message = (problem?.take(500) ?: "Сервер вернул ошибку ${response.code}.") +
                (requestId?.let { id -> "\nЗапрос: $id" } ?: "")
            throw ApiFailure(response.code, message)
        }
        return response
    }
}

@Serializable
private data class AuthPayload(val profile: Profile, val csrfToken: String)

@Serializable
private data class ProfilePayload(val profile: Profile)

private fun segment(id: String): String = id.also {
    require(it.matches(Regex("[a-zA-Z0-9_-]{1,128}"))) { "Неверный идентификатор." }
}

private inline fun <reified T> Response.decode(): T = use {
    try {
        wireJson.decodeFromString<T>(it.body?.string() ?: throw IOException("Пустой ответ сервера"))
    } catch (error: SerializationException) {
        throw IOException("Ответ не соответствует API FixRate.", error)
    }
}

private fun InputStream.readNBytesCompat(limit: Int): ByteArray {
    val output = java.io.ByteArrayOutputStream()
    val buffer = ByteArray(32 * 1024)
    while (output.size() < limit) {
        val count = read(buffer, 0, minOf(buffer.size, limit - output.size()))
        if (count < 0) break
        output.write(buffer, 0, count)
    }
    return output.toByteArray()
}
