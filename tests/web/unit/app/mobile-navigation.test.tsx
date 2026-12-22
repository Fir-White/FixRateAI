import { fireEvent, render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppRouter } from "@/app/router";
import { SessionProvider } from "@/shared/session/SessionContext";
import type { Role } from "@/shared/types/domain";

vi.mock("@/shared/api/assistant", () => ({ assistantApi: {
  capabilities: async () => ({ available: false, agents: [], tools: { assistant: [], planner: [], photo: [] } }),
  list: async () => ({ items: [], total: 0 }),
} }));

function workspace(role: Role, path: string, width = 390) {
  vi.stubGlobal("matchMedia", (media: string) => ({
    matches: width <= Number(media.match(/max-width:\s*(\d+)px/)?.[1] ?? 0),
    media,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
  }));
  window.localStorage.setItem("fixrate.demo.role", role);
  return render(<SessionProvider><MemoryRouter initialEntries={[path]}><AppRouter /></MemoryRouter></SessionProvider>);
}

afterEach(() => vi.unstubAllGlobals());
const moduleLoad = { timeout: 8000 };

describe("phone workspace navigation", () => {
  it.each([
    ["executor", "/executor", ["/executor", "/executor/tasks", "/calendar"], ["/executor/reports", "/my-shifts", "/equipment", "/assistant", "/profile"]],
    ["chief_engineer", "/chief-engineer", ["/chief-engineer", "/tasks", "/quality", "/planning"], ["/calendar", "/comparisons", "/equipment", "/procurement", "/settings/equipment", "/settings/workforce", "/reports", "/assistant", "/profile"]],
  ] as const)("%s has its own shortcuts and reaches the rest from More", async (role, path, shortcuts, overflow) => {
    const { container } = workspace(role, path);
    const nav = await screen.findByRole("navigation", { name: "Быстрые разделы" }, moduleLoad);
    expect(within(nav).getAllByRole("link").map(a => a.getAttribute("href"))).toEqual([...shortcuts, "/more"]);
    expect(within(nav).getAllByRole("link").filter(a => a.getAttribute("aria-current") === "page")).toHaveLength(1);
    fireEvent.click(within(nav).getByRole("link", { name: "Ещё" }));
    await screen.findByRole("heading", { name: "Ещё" }, moduleLoad);
    const menu = screen.getByRole("navigation", { name: "Разделы FixRate" });
    expect(within(menu).getAllByRole("link").map(a => a.getAttribute("href")).sort()).toEqual([...overflow].sort());
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(container.querySelector("main")?.closest(".ops-stage")).not.toHaveAttribute("inert");
    expect(within(screen.getByRole("navigation", { name: "Быстрые разделы" })).getByRole("link", { name: "Ещё" })).toHaveAttribute("aria-current","page");
  });

  it("opens More directly and keeps that group selected on a secondary screen", async () => {
    workspace("executor", "/more");
    const menu = await screen.findByRole("navigation", { name: "Разделы FixRate" }, moduleLoad);
    fireEvent.click(within(menu).getByRole("link", { name: /^Профиль/ }));
    expect(await screen.findByRole("heading", { name: "Мой профиль" }, moduleLoad)).toBeInTheDocument();
    const more = within(screen.getByRole("navigation", { name: "Быстрые разделы" })).getByRole("link", { name: "Ещё" });
    expect(more).toHaveAttribute("data-current", "true");
    expect(more).not.toHaveAttribute("aria-current");
  });

  it("navigates to a main tab and selects only that tab", async () => {
    workspace("executor", "/executor");
    fireEvent.click(within(await screen.findByRole("navigation", { name: "Быстрые разделы" }, moduleLoad)).getByRole("link", { name: "Задания" }));
    await screen.findByRole("heading", { name: "Мои задания" }, moduleLoad);
    const nav = screen.getByRole("navigation", { name: "Быстрые разделы" });
    expect(within(nav).getByRole("link", { name: "Задания" })).toHaveAttribute("aria-current", "page");
    expect(within(nav).getByRole("link", { name: "День" })).not.toHaveAttribute("aria-current");
  });

  it.each([
    ["executor", "/executor/tasks/b1000000-0000-4000-8000-000000000004", "Очистка учебного узла"],
    ["chief_engineer", "/quality/b1000000-0000-4000-8000-000000000004", "Очистка учебного узла"],
    ["executor", "/assistant", "ИИ-помощник"],
  ] as const)("keeps controls unobstructed in %s / %s", async (role, path, heading) => {
    workspace(role, path);
    await screen.findByRole("heading", { name: heading }, { timeout: 5000 });
    expect(screen.queryByRole("navigation", { name: "Быстрые разделы" })).not.toBeInTheDocument();
    if (role === "chief_engineer") expect(screen.getByRole("button", { name: "Открыть меню" })).toBeInTheDocument();
    else expect(screen.queryByRole("button", { name: "Открыть меню" })).not.toBeInTheDocument();
  });

  it("keeps desktop navigation on a wide display", async () => {
    workspace("chief_engineer", "/chief-engineer", 1440);
    const nav = await screen.findByRole("navigation", { name: "Основная навигация" });
    expect(within(nav).getByRole("link", { name: "Приёмка работ" })).toHaveAttribute("href", "/quality");
    expect(screen.queryByRole("navigation", { name: "Быстрые разделы" })).not.toBeInTheDocument();
  });
});
