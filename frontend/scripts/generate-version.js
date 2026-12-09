const fs = require("fs");
const path = require("path");
const { execFileSync } = require("child_process");

const repoRoot = path.resolve(__dirname, "../..");
const versionFile = path.resolve(repoRoot, "VERSION");
const pkgFile = path.resolve(__dirname, "../package.json");

let semver = "2.0.0";
try {
  if (fs.existsSync(versionFile)) {
    const text = fs.readFileSync(versionFile, "utf8").trim();
    if (text) semver = text;
  } else if (fs.existsSync(pkgFile)) {
    semver = JSON.parse(fs.readFileSync(pkgFile, "utf8")).version || semver;
  }
} catch (_) {
  // fallback to default semver
}

let commit = (process.env.RENDER_GIT_COMMIT || process.env.GIT_COMMIT || "").trim().slice(0, 7) || "local";
if (commit === "local") {
  try {
    commit = execFileSync("git", ["-C", repoRoot, "rev-parse", "--short=7", "HEAD"], { encoding: "utf8" }).trim() || "local";
  } catch (_) {
    // Local builds outside a Git checkout fall back to "local"
  }
}

const now = new Date();
const pad = (value) => String(value).padStart(2, "0");
// Türkiye saati (+03:00) ile derleme tarihi
const trNow = new Date(now.getTime() + 3 * 60 * 60 * 1000);
const buildDate = `${pad(trNow.getUTCDate())}.${pad(trNow.getUTCMonth() + 1)}.${trNow.getUTCFullYear()}`;
const buildTime = `${trNow.getUTCFullYear()}-${pad(trNow.getUTCMonth() + 1)}-${pad(trNow.getUTCDate())} ${pad(trNow.getUTCHours())}:${pad(trNow.getUTCMinutes())}`;
const display = `v${semver} | Derleme: ${buildDate} | Commit: ${commit}`;
const output = path.resolve(__dirname, "../src/generatedVersion.js");

const content = [
  `export const APP_SEMVER = ${JSON.stringify(semver)};`,
  `export const APP_BUILD_DATE = ${JSON.stringify(buildDate)};`,
  `export const APP_COMMIT = ${JSON.stringify(commit)};`,
  `export const APP_BUILD_TIME = ${JSON.stringify(buildTime)};`,
  `export const APP_VERSION = ${JSON.stringify(display)};`,
  "",
].join("\n");

fs.writeFileSync(output, content, "utf8");
console.log(`Built frontend version: ${display}`);
