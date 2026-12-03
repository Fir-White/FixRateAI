import playwright from "@playwright/test";

const { defineConfig } = playwright;
const webkit = process.env.FIXRATE_TEST_WEBKIT === "1";

export default defineConfig({
  testDir: "../tests/web/e2e",
  tsconfig: "../tests/web/tsconfig.json",
  fullyParallel: false,
  workers: 1,
  timeout: 60_000,
  reporter: "list",
  use: { baseURL: process.env.FIXRATE_BASE_URL, browserName: webkit ? "webkit" : "chromium", channel: webkit ? undefined : "chrome", headless: true },
});
