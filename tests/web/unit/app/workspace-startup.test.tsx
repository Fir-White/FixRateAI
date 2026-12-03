import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { RequireSession } from "@/app/guards";

vi.mock("@/shared/session/SessionContext", () => ({ useSession: () => ({ loading: true, profile: null }) }));

describe("workspace startup", () => {
  it("announces startup without displaying a loading sentence", () => {
    render(<MemoryRouter><RequireSession /></MemoryRouter>);
    const startup = screen.getByRole("status", { name: "Запуск FixRate AI" });
    expect(startup).not.toHaveTextContent(/загруз|загружаем/i);
    expect(screen.getByAltText("FixRate AI")).toBeInTheDocument();
  });
});
