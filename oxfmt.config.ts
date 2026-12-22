import { defineConfig } from "oxfmt";

export default defineConfig({
  sortPackageJson: true,
  ignorePatterns: [
    ".agents/skills/**",
    ".github/skills/**",
    ".github/workflows/actions.lock",
    "**/node_modules",
    "pnpm-lock.yaml",
  ],
});
