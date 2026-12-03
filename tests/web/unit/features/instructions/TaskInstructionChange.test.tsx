import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { TaskInstructionChange } from "@/features/instructions/TaskInstructionChange";

afterEach(() => vi.unstubAllGlobals());

it("reads only on request and sends the reviewed revision on explicit confirmation", async () => {
  const saved = vi.fn();
  const calls: { method: string; path: string; body: unknown }[] = [];
  const items = [{ document_id: "doc", title: "Порядок осмотра", revision: 2 }];
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    const method = options?.method ?? "GET";
    calls.push({ method, path: url, body: options?.body ? JSON.parse(String(options.body)) : null });
    if (method === "GET") return Response.json({
      task_id: "task", expected_revision: 6, before: [{ ...items[0], revision: 1 }], after: items,
      can_apply: true, preview_digest: "b".repeat(64),
    });
    return Response.json({ task_id: "task", revision: 7, items });
  }));
  render(<TaskInstructionChange taskId="task" onSaved={saved}/>);
  expect(calls).toEqual([]);
  fireEvent.click(screen.getByRole("button", { name: "Сверить редакции инструкций" }));
  expect(await screen.findByText("Порядок осмотра · ред. 1")).toBeVisible();
  expect(screen.getByText("Порядок осмотра · ред. 2")).toBeVisible();
  const confirm = screen.getByRole("button", { name: "Подтвердить замену инструкций" });
  expect(confirm).toBeDisabled();
  fireEvent.change(screen.getByLabelText("Основание замены"), { target: { value: "Принята новая редакция" } });
  expect(calls.map(item => item.method)).toEqual(["GET"]);
  fireEvent.click(confirm);
  await waitFor(() => expect(saved).toHaveBeenCalledWith(7));
  expect(calls[1]).toMatchObject({
    method: "POST", path: "/api/v1/maintenance/tasks/task/instruction-change/confirm",
    body: { expected_revision: 6, preview_digest: "b".repeat(64), reason: "Принята новая редакция" },
  });
});

it("sends a started-order proposal and repeats the same command after a lost response", async () => {
  const paths: string[] = [];
  const commands: Record<string, unknown>[] = [];
  const endpoint = "/api/v1/maintenance/tasks/task/instruction-change/proposals";
  const plan = {
    task_id: "task", execution_id: "attempt", expected_revision: 9, before: [],
    after: [{ document_id: "doc", title: "Порядок осмотра", revision: 2 }],
    can_apply: true, preview_digest: "d".repeat(64),
  };
  vi.stubGlobal("fetch", vi.fn(async (url: string, options?: RequestInit) => {
    paths.push(url);
    if (options?.method !== "POST") return Response.json(plan);
    commands.push(JSON.parse(String(options.body)));
    if (commands.length === 1) throw new Error("Ответ сервера не получен");
    return Response.json({ ...plan, proposal_id: "proposal", status: "pending" }, { status: 201 });
  }));
  render(<TaskInstructionChange taskId="task" mode="started"/>);
  expect(paths).toEqual([]);
  fireEvent.click(screen.getByRole("button", { name: "Сверить редакции инструкций" }));
  expect(await screen.findByText("Порядок осмотра · ред. 2")).toBeVisible();
  expect(paths).toEqual([`${endpoint}/preview`]);
  const send = screen.getByRole("button", { name: "Отправить предложение" });
  expect(send).toBeDisabled();
  const reason = screen.getByLabelText("Основание изменения");
  fireEvent.change(reason, { target: { value: "  Уточнён порядок осмотра  " } });
  expect(commands).toEqual([]);
  fireEvent.click(send);
  expect(await screen.findByRole("alert")).toHaveTextContent("Ответ сервера не получен");
  expect(reason).toBeDisabled();
  fireEvent.click(screen.getByRole("button", { name: "Повторить отправку" }));
  await waitFor(() => expect(screen.getByRole("status")).toHaveTextContent("Предложение отправлено"));
  expect(paths).toEqual([`${endpoint}/preview`, endpoint, endpoint]);
  expect(commands[0]).toEqual({
    expected_revision: 9, execution_id: "attempt", preview_digest: "d".repeat(64),
    reason: "Уточнён порядок осмотра", request_id: expect.stringMatching(/^[a-f0-9-]{36}$/),
  });
  expect(commands[1]).toEqual(commands[0]);
  expect(screen.queryByRole("button", { name: "Отправить предложение" })).not.toBeInTheDocument();
});
