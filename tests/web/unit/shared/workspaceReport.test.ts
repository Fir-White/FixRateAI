import { describe, expect, it } from "vitest";
import { workspaceReportBundle, workspaceReportTarget } from "@/shared/lib/workspaceReport";

const task = { id: "task", revision: 7, state: "in_progress", title: "ТО", equipmentName: "Насос" };
const execution = { id: "attempt", attemptNumber: 1, state: "draft", narrative: "Сервер", checklist: [
  { id: "check", text: "Осмотр", required: true, photoRequired: true, answerKind: "boolean", answer: null },
], photos: [] };

describe("Android offline report", () => {
  it("rebuilds the same form while keeping pending photos distinct from uploaded evidence", () => {
    const result = workspaceReportBundle({ task, execution, allowedActions: ["edit_report"], draft: {
      baseRevision: 7, executionId: "attempt", narrative: "Устройство", answers: { check: "done" }, photos: [
        { id: "pending", itemId: "check", phase: "after", viewKey: "front" },
      ],
    } }, "worker");
    expect(result.task.assignees[0]?.executorId).toBe("worker");
    expect(result.execution?.checklist[0]?.answer).toBe("done");
    expect(result.execution?.narrative).toBe("Устройство");
    expect(result.execution?.photos).toEqual([]);
  });

  it("does not bind local changes to a newer server revision or another attempt", () => {
    const online = workspaceReportBundle({ task: { ...task, revision: 8 }, execution }, "worker");
    expect(workspaceReportTarget(online, { execution, task })).toBeNull();
    expect(workspaceReportTarget(online, { task: online.task, execution: { ...execution, id: "different" } })).toBeNull();
    expect(workspaceReportTarget(online, { task: online.task, execution })).toEqual({
      taskId: "task", revision: 8, executionId: "attempt",
    });
  });
});
