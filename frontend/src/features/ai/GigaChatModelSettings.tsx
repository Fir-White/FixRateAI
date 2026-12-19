import { useCallback, useEffect, useState } from "react";
import { request } from "@/shared/api/request";
import { AuthPasswordInput } from "@/features/auth/AuthPasswordInput";
import { Button } from "@/shared/ui/Button";
import { FormField, Select } from "@/shared/ui/Form";
import { Modal } from "@/shared/ui/Modal";

type CatalogModel = { id: string; name: string; selectable?: boolean };
type GigaChatCatalog = {
  id: string;
  name: string;
  status: "ready" | "not_configured" | "auth_failed" | "unavailable";
  error_code: string | null;
  models: CatalogModel[];
};
type GigaChatSettings = {
  provider: "gigachat";
  model: string;
  revision: number;
  is_default: boolean;
  credentials_configured: boolean;
  credentials_source: "site" | "server" | null;
  catalog: GigaChatCatalog;
};

const BASE = "/api/v1/maintenance/ai/model-settings";

const CATALOG_ERRORS: Record<string, string> = {
  GIGACHAT_NOT_CONFIGURED: "На сервере не задан API-ключ GigaChat.",
  GIGACHAT_AUTH_FAILED: "GigaChat отклонил серверный API-ключ.",
  GIGACHAT_RATE_LIMITED: "GigaChat временно ограничил число запросов.",
  GIGACHAT_TIMEOUT: "GigaChat не ответил вовремя.",
  GIGACHAT_UNAVAILABLE: "Сервис GigaChat недоступен с сервера.",
  GIGACHAT_CONFIGURATION_INVALID: "Проверьте параметры GigaChat на сервере.",
  EXTERNAL_LLM_DISABLED: "Внешние ИИ-вызовы отключены настройкой FIXRATE_LLM_LOCAL_ONLY.",
};

export function GigaChatModelSettings() {
  const [settings, setSettings] = useState<GigaChatSettings | null>(null);
  const [selected, setSelected] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const data = await request<GigaChatSettings>(BASE);
      setSettings(data);
      const available = data.catalog.status === "ready" ? data.catalog.models : [];
      const ids = new Set(available.map((item) => item.id));
      setSelected(ids.has(data.model) ? data.model : "");
      if (data.catalog.status !== "ready") {
        setError(CATALOG_ERRORS[data.catalog.error_code ?? ""] ?? "Не удалось получить список моделей GigaChat.");
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Не удалось загрузить настройки модели");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const changeOpen = (next: boolean) => {
    if (saving) return;
    setOpen(next);
    if (next) {
      setNotice("");
      setApiKey("");
      void load();
    }
  };

  const removeSiteKey = async () => {
    if (saving || !settings) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const saved = await request<GigaChatSettings>(BASE, {
        method: "PUT",
        body: JSON.stringify({ reset_api_key: true, expected_revision: settings.revision }),
      });
      setSettings(saved);
      setApiKey("");
      const ids = new Set(saved.catalog.models.map((item) => item.id));
      setSelected(ids.has(saved.model) ? saved.model : "");
      if (saved.catalog.status === "ready") {
        setNotice("Ключ объекта удалён. Используется ключ сервера.");
      } else {
        setError(CATALOG_ERRORS[saved.catalog.error_code ?? ""] ?? "Серверный ключ GigaChat недоступен.");
      }
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Не удалось удалить ключ объекта");
    } finally {
      setSaving(false);
    }
  };

  const submitKey = async () => {
    if (saving || !settings) return;
    const key = apiKey.trim();
    if (!key) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const checked = await request<GigaChatSettings>(BASE, {
        method: "PUT",
        body: JSON.stringify({ api_key: key, expected_revision: settings.revision }),
      });
      setSettings(checked);
      setApiKey("");
      const ids = new Set(checked.catalog.models.map((item) => item.id));
      setSelected(ids.has(checked.model) ? checked.model : "");
      setNotice(checked.catalog.status === "ready"
        ? `Ключ проверен и сохранён. Текущая модель: ${checked.model}. При необходимости выберите другую и нажмите «Применить модель».`
        : "Ключ сохранён, но список моделей недоступен.");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Не удалось проверить API-ключ");
    } finally {
      setSaving(false);
    }
  };

  const save = async () => {
    if (saving || !settings || !selected) return;
    setSaving(true);
    setError("");
    setNotice("");
    try {
      const body: Record<string, unknown> = { model: selected, expected_revision: settings.revision };
      const key = apiKey.trim();
      if (key) body.api_key = key;
      const saved = await request<GigaChatSettings>(BASE, {
        method: "PUT",
        body: JSON.stringify(body),
      });
      setSettings(saved);
      setSelected(saved.model);
      setApiKey("");
      setNotice("Модель применена к ассистенту и анализу Excel.");
      setOpen(false);
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Не удалось сохранить модель");
      if (typeof failure === "object" && failure && "status" in failure && (failure as { status?: number }).status === 409) {
        await load();
      }
    } finally {
      setSaving(false);
    }
  };

  const ready = settings?.catalog.status === "ready";
  const models = ready ? settings.catalog.models : [];
  const hasNewKey = Boolean(apiKey.trim());

  return (
    <>
      <div className="profile-setting">
        <div>
          <span>Модель GigaChat</span>
          <strong>{settings ? settings.model : loading ? "Загрузка…" : "GigaChat"}</strong>
        </div>
        <Button variant="secondary" aria-expanded={open} aria-controls="profile-gigachat-form" onClick={() => changeOpen(!open)}>
          {open ? "Закрыть" : "Настроить"}
        </Button>
      </div>
      <p className="mt-2 text-xs leading-5 text-muted">
        Одна модель используется ассистентом и анализатором Excel. Ключ API хранится только на сервере.
      </p>
      {loading && !settings && <p role="status" className="mt-2 text-xs text-muted">Проверяем доступные модели GigaChat…</p>}
      {notice && !open && <p className="profile-notice" role="status">{notice}</p>}
      {error && !open && <p className="profile-error" role="alert">{error}</p>}
      <Modal open={open} onClose={() => changeOpen(false)} title="Модель GigaChat">
        <div id="profile-gigachat-form" className="space-y-4">
          {loading ? (
            <p role="status" className="text-sm text-muted">Проверяем серверный API-ключ и список моделей…</p>
          ) : (
            <>
              <p className="text-xs leading-5 text-muted" role="status">
                {settings?.credentials_source === "site"
                  ? "Сохранён отдельный API-ключ для этого объекта. Модель будет общей для ассистента и анализа Excel."
                  : settings?.credentials_source === "server"
                    ? "Используется API-ключ GigaChat из окружения сервера. Его можно заменить своим ключом ниже."
                    : "API-ключ GigaChat не задан. Введите ключ, чтобы получить список моделей."}
              </p>
              {settings?.credentials_source === "site" && (
                <div>
                  <Button variant="ghost" size="sm" onClick={() => void removeSiteKey()} disabled={saving}>
                    Использовать ключ сервера
                  </Button>
                </div>
              )}
              <FormField
                label={settings?.credentials_configured ? "Новый API-ключ GigaChat (необязательно)" : "API-ключ GigaChat"}
                htmlFor="gigachat-api-key"
                hint="Ключ авторизации GigaChat. Хранится только на сервере, не показывается повторно и не попадает в историю."
              >
                <AuthPasswordInput
                  id="gigachat-api-key"
                  visibilityLabel="API-ключ GigaChat"
                  placeholder={settings?.credentials_source === "site" ? "Оставьте пустым, чтобы не менять" : "Вставьте ключ авторизации"}
                  value={apiKey}
                  onChange={(event) => setApiKey(event.target.value)}
                  autoComplete="off"
                  disabled={saving}
                />
              </FormField>
              {hasNewKey && (
                <div>
                  <Button variant="secondary" onClick={() => void submitKey()} disabled={saving}>
                    {saving ? "Проверяем…" : ready ? "Проверить и сохранить ключ" : "Проверить ключ"}
                  </Button>
                </div>
              )}
              {ready ? (
                <FormField
                  label="Модель"
                  htmlFor="gigachat-model-select"
                  hint={selected && settings?.model && selected !== settings.model ? `Сейчас используется ${settings.model}` : "Список получен по серверному API-ключу GigaChat."}
                >
                  <Select
                    id="gigachat-model-select"
                    value={selected}
                    onChange={(event) => setSelected(event.target.value)}
                    disabled={saving || !models.length}
                  >
                    <option value="">Выберите модель</option>
                    {models.map((item) => (
                      <option key={item.id} value={item.id}>{item.name}</option>
                    ))}
                  </Select>
                </FormField>
              ) : (
                <div className="space-y-2">
                  <p className="text-sm text-rose-300" role="alert">
                    {CATALOG_ERRORS[settings?.catalog.error_code ?? ""] ?? "Список моделей GigaChat недоступен."}
                  </p>
                  <Button variant="secondary" size="sm" onClick={() => void load()} disabled={loading}>Повторить</Button>
                </div>
              )}
              {settings && ready && settings.model && !models.some((item) => item.id === settings.model) && (
                <p className="text-xs leading-5 text-amber-300/90">
                  Текущая модель {settings.model} отсутствует в доступном списке. Выберите другую модель.
                </p>
              )}
              {error && <p className="text-sm text-rose-300" role="alert">{error}</p>}
              <div className="flex flex-wrap justify-end gap-2">
                <Button variant="ghost" onClick={() => changeOpen(false)} disabled={saving}>Отмена</Button>
                <Button
                  onClick={() => void save()}
                  disabled={saving || !ready || !selected || (selected === settings?.model && !hasNewKey)}
                >
                  {saving ? "Сохраняем…" : "Применить модель"}
                </Button>
              </div>
            </>
          )}
        </div>
      </Modal>
    </>
  );
}
