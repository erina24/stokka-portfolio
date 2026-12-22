const { execFileSync } = require("node:child_process");
const { mkdtempSync, rmSync } = require("node:fs");
const { tmpdir } = require("node:os");
const path = require("node:path");

const output = mkdtempSync(path.join(tmpdir(), "stock-templates-"));
try {
  execFileSync(
    process.execPath,
    [
      require.resolve("typescript/bin/tsc"),
      "--module",
      "commonjs",
      "--target",
      "ES2020",
      "--strict",
      "--skipLibCheck",
      "--esModuleInterop",
      "--outDir",
      output,
      "tests/stock-templates.test.ts",
    ],
    { stdio: "inherit" },
  );
  execFileSync(process.execPath, ["--test", path.join(output, "tests/stock-templates.test.js")], {
    stdio: "inherit",
  });
} finally {
  rmSync(output, { recursive: true, force: true });
}
