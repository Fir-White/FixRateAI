import { fireEvent, render, screen } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { afterEach, expect, test, vi } from "vitest";

import { InstructionWorkspace } from "@/features/instructions/InstructionWorkspace";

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
