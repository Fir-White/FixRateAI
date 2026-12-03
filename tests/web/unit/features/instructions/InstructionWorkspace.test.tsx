import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";

import { InstructionWorkspace } from "@/features/instructions/InstructionWorkspace";
import { OperationXlsxEdit } from "@/features/instructions/InstructionXlsxEdit";

afterEach(() => vi.unstubAllGlobals());

test("uploads an instruction draft, exposes the original and opens its exact revision", async () => {
  const row = {
    document_id: "doc-1", revision: 1, title: "Контроль корпуса",
    operation_ids: ["operation-1"], equipment_id: "asset-1",
    document_type: "procedure", status: "draft", original_name: "check.txt",
    parts: [{ section: "Осмотр", text: "Записать результат.", page: null }], warnings: [],
  };
  const fetcher = vi.fn(async (url: string, options?: RequestInit) => {
    if (options?.method === "POST") {
      const body = options.body as FormData;
      expect(url).toMatch(/\/technical-instructions\/upload$/);
      expect(JSON.parse(String(body.get("metadata")))).toMatchObject({
        operation_ids: ["operation-1"], equipment_id: "asset-1",
      });
      expect(body.get("file")).toBeInstanceOf(File);
      return Response.json(row, { status: 201 });
    }
    return Response.json(url.endsWith("/revisions/1") ? row : { items: options ? [row] : [], has_more: false });
  });
  vi.stubGlobal("fetch", fetcher);
  const router = createMemoryRouter([{ path: "/settings", element: <InstructionWorkspace
    operationId="operation-1" operationTitle="Осмотр" equipmentId="asset-1"
    operations={[{ id: "operation-1", label: "Осмотр" }]} mayEdit/> }], { initialEntries: ["/settings?equipment=asset-1"] });
  render(<RouterProvider router={router}/>);
  fireEvent.click(screen.getByRole("button", { name: "Загрузить документ" }));
  fireEvent.change(screen.getByLabelText("Файл инструкции"), {
    target: { files: [new File(["# Контроль корпуса\nЗаписать результат."], "check.txt", { type: "text/plain" })] },
  });
  fireEvent.submit(screen.getByRole("button", { name: "Сохранить черновик" }).closest("form")!);
  expect(await screen.findByText("Записать результат.")).toBeVisible();
  expect(router.state.location.search).toContain("instruction=doc-1");
  expect(router.state.location.search).toContain("instruction_revision=1");
  expect(screen.getByRole("link", { name: "Скачать оригинал" })).toHaveAttribute(
    "href", "/api/v1/maintenance/technical-instructions/doc-1/revisions/1/original",
  );
  expect(screen.getByRole("button", { name: "Утвердить редакцию" })).toBeVisible();
});

test("retries a lost generation response with the same key and opens the saved draft", async () => {
  const row = {
    document_id: "doc-ai", revision: 1, title: "Проект осмотра", equipment_id: "asset-1",
    operation_ids: ["operation-1"], document_type: "procedure", status: "draft", original_name: null,
    parts: [{ section: "Контроль", text: "Уточнить у инженера.", page: null }], warnings: ["Проект подготовлен ИИ."],
  };
  const submissions: unknown[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    if (url.includes("/model-preference")) return Response.json({
      selection: { provider: "ollama", model: "fixture:local" }, selection_token: "f".repeat(64), available: true,
    });
    if (options?.method === "POST") {
      expect(url).toMatch(/\/technical-instructions\/generate$/);
      submissions.push(JSON.parse(String(options.body)));
      if (submissions.length === 1) throw new TypeError("Ответ потерян");
      return Response.json(row, { status: 200 });
    }
    return Response.json(url.endsWith("/revisions/1") ? row : { items: [row], has_more: false });
  }));
  const router = createMemoryRouter([{ path: "/settings", element: <InstructionWorkspace
    operationId="operation-1" operationTitle="Осмотр" equipmentId="asset-1"
    operations={[{ id: "operation-1", label: "Осмотр" }]} mayEdit/> }], { initialEntries: ["/settings?equipment=asset-1"] });
  render(<RouterProvider router={router}/>);
  fireEvent.click(screen.getByRole("button", { name: "Подготовить проект с ИИ" }));
  expect(submissions).toHaveLength(0);
  expect(await screen.findByText(/локальная Ollama: fixture:local/)).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Сгенерировать черновик" }));
  expect(await screen.findByRole("alert")).toBeVisible();
  fireEvent.click(screen.getByRole("button", { name: "Сгенерировать черновик" }));
  expect(await screen.findByText("Уточнить у инженера.")).toBeVisible();
  expect(submissions[0]).toMatchObject({
    operation_id: "operation-1", equipment_id: "asset-1", request_id: expect.any(String), expected_model: "f".repeat(64),
  });
  expect(submissions[1]).toEqual(submissions[0]);
  expect(router.state.location.search).toContain("instruction=doc-ai&instruction_revision=1");
  expect(screen.getByText("Проект подготовлен ИИ.")).toBeVisible();
});

test("previews Excel edits before applying them as a new draft", async () => {
  const row = { document_id: "doc-xlsx", revision: 1, title: "Осмотр", equipment_id: "asset-1",
    operation_ids: ["operation-1"], document_type: "procedure", status: "approved", original_name: null,
    parts: [{ section: null, text: "Старый текст.", page: null }], warnings: [] };
  const edited = { ...row, revision: 2, status: "draft", parts: [{ section: null, text: "Новый текст.", page: null }] };
  const writes: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    if (options?.method === "POST") {
      writes.push(url);
      if (url.endsWith("/workbooks")) return Response.json({ book_id: "book", version: 1 }, { status: 201 });
      if (url.endsWith("/preview")) return Response.json({
        document_id: row.document_id, operation_id: "operation-1", expected_revision: 1, preview_digest: "a".repeat(64),
        changes: { content: { before: "Старый текст.", after: "Новый текст." } },
      });
      expect(url).toMatch(/\/book\/versions\/1\/instruction-changes\/apply$/);
      expect(JSON.parse(String(options.body))).toMatchObject({
        reason: "Уточнить описание", preview_digest: "a".repeat(64), request_id: expect.any(String),
      });
      return Response.json(edited);
    }
    if (url.endsWith("/revisions/1")) return Response.json(row);
    if (url.endsWith("/revisions/2")) return Response.json(edited);
    return Response.json({ items: [writes.some(path => path.endsWith("/apply")) ? edited : row], has_more: false });
  }));
  const router = createMemoryRouter([{ path: "/settings", element: <InstructionWorkspace
    operationId="operation-1" operationTitle="Осмотр" equipmentId="asset-1"
    operations={[{ id: "operation-1", label: "Осмотр" }]} mayEdit mayEditWorkbook/> }], {
    initialEntries: ["/settings?equipment=asset-1&instruction=doc-xlsx&instruction_revision=1"],
  });
  render(<RouterProvider router={router}/>);
  expect(await screen.findByRole("link", { name: "Скачать XLSX для правки" })).toHaveAttribute("href",
    "/api/v1/maintenance/technical-instructions/doc-xlsx/revisions/1/xlsx?operation_id=operation-1");
  fireEvent.click(screen.getByRole("button", { name: "Загрузить правки XLSX" }));
  fireEvent.change(screen.getByLabelText("Книга с правками"), { target: { files: [new File(["xlsx"], "instruction.xlsx")] } });
  fireEvent.change(screen.getByLabelText("Причина правки"), { target: { value: "Уточнить описание" } });
  fireEvent.submit(screen.getByRole("button", { name: "Показать изменения" }).closest("form")!);
  expect(await screen.findByText("Новый текст.")).toBeVisible();
  expect(writes.map(url => url.split("/").at(-1))).toEqual(["workbooks", "preview"]);
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить и сохранить черновик" }));
  expect(await screen.findByText(/Черновик · редакция 2/)).toBeVisible();
  expect(router.state.location.search).toContain("instruction=doc-xlsx&instruction_revision=2");
});

test("requires an effective date and previews the operation description before confirming", async () => {
  const posts: { path: string; body: unknown }[] = [];
  const onSaved = vi.fn();
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    if (url.endsWith("/workbooks")) return Response.json({ book_id: "book", version: 1 }, { status: 201 });
    posts.push({ path: url, body: JSON.parse(String(options?.body)) });
    if (url.endsWith("/preview")) return Response.json({
      operation_id: "op", equipment_id: "asset", binding_id: "binding", enabled: true,
      preview_digest: "a".repeat(64), effective_from: "2026-12-02",
      instructions: { before: "Прежнее описание.", after: "Новое описание." },
    });
    return Response.json({ operation_id: "op", binding_id: "replacement", rule_version: 2, title: "Осмотр" });
  }));
  render(<OperationXlsxEdit equipmentId="asset" bindingId="binding" onSaved={onSaved} onClose={() => {}}/>);
  expect(screen.getByRole("link", { name: "Скачать XLSX операции" })).toHaveAttribute("href",
    "/api/v1/maintenance/equipment/asset/service-configurations/binding/xlsx");
  fireEvent.change(screen.getByLabelText("Книга с правками"), { target: { files: [new File(["xlsx"], "operation.xlsx")] } });
  fireEvent.change(screen.getByLabelText("Причина правки"), { target: { value: "Уточнить описание" } });
  const preview = screen.getByRole("button", { name: "Показать изменения" });
  expect(preview).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Дата вступления в силу" }));
  fireEvent.change(screen.getByLabelText("Дата", { exact: true }), { target: { value: "02122026" } });
  fireEvent.click(screen.getByRole("button", { name: "Применить" }));
  expect(preview).toBeEnabled();
  fireEvent.submit(preview.closest("form")!);
  expect(await screen.findByText("Новое описание.")).toBeVisible();
  expect(posts).toHaveLength(1);
  expect(posts[0]).toEqual({ path: "/api/v1/maintenance/workbooks/book/versions/1/operation-changes/preview",
    body: { reason: "Уточнить описание", effective_from: "2026-12-02" } });
  fireEvent.click(screen.getByRole("button", { name: "Подтвердить новую версию" }));
  await waitFor(() => expect(onSaved).toHaveBeenCalledWith(expect.objectContaining({ binding_id: "replacement", rule_version: 2 })));
  expect(posts[1].body).toMatchObject({ effective_from: "2026-12-02", preview_digest: "a".repeat(64) });
});
