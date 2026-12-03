import { describe, expect, it, vi } from "vitest";
import { streamAndroidDownload } from "@/shared/lib/workspaceDownload";

const origin = "https://fixrate.example";
const blob = `blob:${origin}/12345678-1234-4321-8321-123456789012`;

describe("Android file handoff", () => {
  it("sends the size and exact bytes before the completion marker", async () => {
    const messages: string[] = [];
    const port = { postMessage: (value: string) => messages.push(value), close: vi.fn() };
    await streamAndroidDownload(`fixrate-download:${blob}`, origin, port, async () => new Response("abc"));
    expect(messages).toEqual(["size:3", "chunk:YWJj", "end"]);
    expect(port.close).toHaveBeenCalledOnce();
  });

  it("does not fetch a foreign origin or accept an arbitrary same-site API path", async () => {
    const fetchFile = vi.fn();
    for (const url of ["blob:https://other.example/12345678-1234-4321-8321-123456789012", `${origin}/api/v1/auth/session`]) {
      const port = { postMessage: vi.fn(), close: vi.fn() };
      await streamAndroidDownload(`fixrate-download:${url}`, origin, port, fetchFile);
      expect(port.postMessage).toHaveBeenCalledExactlyOnceWith("error");
      expect(port.close).toHaveBeenCalledOnce();
    }
    expect(fetchFile).not.toHaveBeenCalled();
  });
});
