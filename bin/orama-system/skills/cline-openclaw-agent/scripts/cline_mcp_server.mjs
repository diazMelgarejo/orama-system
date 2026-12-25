#!/usr/bin/env node
/**
 * Cline MCP Server — exposes Cline CLI one-shot execution as MCP tools.
 * Tools: cline_exec, cline_plan, cline_history, cline_version
 * Transport: stdio (JSON-RPC 2.0 over MCP protocol)
 */
import { execFile, spawnSync } from "node:child_process";
import { existsSync } from "node:fs";
import { delimiter, dirname, extname, join } from "node:path";

const CLINE_BIN = process.env.CLINE_BIN || "cline";
const DEFAULT_TIMEOUT_S = "600";

// The argv prefix that starts Cline, or null when it cannot be started safely.
// npm installs Cline on Windows as a .cmd/.ps1 shim. Running one needs a shell that would
// re-parse the prompt, so start the node entry script beside it instead
// (the same rule as _cline_launcher in scripts/cline_autoresearcher.py).
function clineCommand() {
  if (process.platform !== "win32") return [CLINE_BIN];
  const suffixes = extname(CLINE_BIN) ? [""] : [".exe", ".cmd", ".bat", ".ps1"];
  const dirs = /[\\/]/.test(CLINE_BIN) ? [""] : (process.env.PATH || "").split(delimiter).filter(Boolean);
  const candidates = dirs.flatMap((dir) => suffixes.map((suffix) => join(dir, CLINE_BIN + suffix)));
  // The Cline desktop app is not on PATH. A configured CLINE_BIN is never replaced by it.
  if (!process.env.CLINE_BIN && process.env.LOCALAPPDATA) {
    candidates.push(join(process.env.LOCALAPPDATA, "Cline", "cline-cli.exe"));
  }
  const found = candidates.find((candidate) => existsSync(candidate));
  if (!found || ![".cmd", ".bat", ".ps1"].includes(extname(found).toLowerCase())) return [found || CLINE_BIN];
  const entry = join(dirname(found), "node_modules", "cline", "bin", "cline");
  if (!existsSync(entry)) return null;
  const node = join(dirname(found), "node.exe");
  return [existsSync(node) ? node : process.execPath, entry];
}

function runCline(args, timeoutS) {
  return new Promise((resolve) => {
    const command = clineCommand();
    if (!command) {
      const error = "cline is a cmd/ps1 shim whose node entry script was not found";
      resolve({ ok: false, exitCode: "ENOENT", stdout: "", stderr: "", error });
      return;
    }
    const [file, ...prefix] = command;
    const timeout = parseInt(timeoutS || DEFAULT_TIMEOUT_S, 10) * 1000;
    execFile(file, [...prefix, ...args], {
      encoding: "utf8", timeout, maxBuffer: 10 * 1024 * 1024,
      env: { ...process.env, FORCE_COLOR: "0", NO_COLOR: "1" },
    }, (err, stdout, stderr) => {
      resolve({
        ok: !err || err.code === 0,
        exitCode: err ? err.code : 0,
        stdout: stdout || "", stderr: stderr || "",
        error: err && err.killed ? `timed out after ${timeoutS}s` : (err ? err.message : ""),
      });
    });
  });
}

const TOOLS = [
  {
    name: "cline_exec",
    description: "Run a non-interactive Cline one-shot coding task. Returns JSON output. Uses cline-pass/glm-5.3-flash by default. Auto-approve enabled for non-interactive use.",
    inputSchema: {
      type: "object",
      properties: {
        prompt: { type: "string", description: "The task prompt" },
        cwd: { type: "string", description: "Working directory" },
        thinking: { type: "string", enum: ["none","low","medium","high","xhigh"], description: "Reasoning effort (default: medium)" },
        provider: { type: "string", description: "Cline provider id (default: cline-pass)" },
        model: { type: "string", description: "Cline model id (default for cline-pass: cline-pass/glm-5.3-flash; otherwise provider default)" },
        timeout: { type: "string", description: "Timeout in seconds (default: 600)" },
        retries: { type: "string", description: "Max mistakes before exit (default: 3)" },
      },
      required: ["prompt"],
    },
  },
  {
    name: "cline_plan",
    description: "Run Cline in plan mode (read-only, no mutations). Returns JSON output.",
    inputSchema: {
      type: "object",
      properties: {
        prompt: { type: "string", description: "The analysis/planning prompt" },
        cwd: { type: "string", description: "Working directory" },
        thinking: { type: "string", enum: ["none","low","medium","high","xhigh"], description: "Reasoning effort (default: medium)" },
        timeout: { type: "string", description: "Timeout in seconds (default: 600)" },
      },
      required: ["prompt"],
    },
  },
  {
    name: "cline_history",
    description: "List recent Cline sessions (no API cost). Returns JSON.",
    inputSchema: { type: "object", properties: { limit: { type: "string", description: "Max sessions (default: 20)" } } },
  },
  {
    name: "cline_version",
    description: "Get Cline CLI version and binary path. No API cost.",
    inputSchema: { type: "object", properties: {} },
  },
];

// CHUNK2_MARKER
async function handleToolCall(name, args) {
  const a = args || {};
  switch (name) {
    case "cline_exec": {
      const provider = a.provider || "cline-pass";
      const model = a.model || (provider === "cline-pass" ? "cline-pass/glm-5.3-flash" : null);
      const cliArgs = [a.prompt, "--json", "--auto-approve", "true", "--thinking", a.thinking || "medium",
        "-P", provider];
      if (model) cliArgs.push("-m", model);
      cliArgs.push("--timeout", a.timeout || DEFAULT_TIMEOUT_S, "--retries", a.retries || "3");
      if (a.cwd) cliArgs.push("-c", a.cwd);
      const r = await runCline(cliArgs, a.timeout || DEFAULT_TIMEOUT_S);
      return { content: [{ type: "text", text: JSON.stringify(r, null, 2) }], isError: !r.ok };
    }
    case "cline_plan": {
      const cliArgs = [a.prompt, "--plan", "--json", "--auto-approve", "false",
        "--thinking", a.thinking || "medium", "--timeout", a.timeout || DEFAULT_TIMEOUT_S];
      if (a.cwd) cliArgs.push("-c", a.cwd);
      const r = await runCline(cliArgs, a.timeout || DEFAULT_TIMEOUT_S);
      return { content: [{ type: "text", text: JSON.stringify(r, null, 2) }], isError: !r.ok };
    }
    case "cline_history": {
      const r = await runCline(["history", "--json", "--limit", a.limit || "20"], "30");
      return { content: [{ type: "text", text: r.stdout || r.stderr || "[]" }], isError: !r.ok };
    }
    case "cline_version": {
      const r = await runCline(["version"], "10");
      const p = process.platform === "win32"
        ? { stdout: (clineCommand() || [CLINE_BIN]).at(-1) }
        : spawnSync("command", ["-v", "cline"], { shell: true, encoding: "utf8" });
      return { content: [{ type: "text", text: JSON.stringify({ version: r.stdout.trim(), bin: process.env.CLINE_BIN || p.stdout.trim() || CLINE_BIN }, null, 2) }], isError: false };
    }
    default:
      return { content: [{ type: "text", text: `Unknown tool: ${name}` }], isError: true };
  }
}

// stdio JSON-RPC loop
let buffer = "";
process.stdin.setEncoding("utf8");
process.stdin.on("data", async (chunk) => {
  buffer += chunk;
  const lines = buffer.split("\n");
  buffer = lines.pop() || "";
  for (const line of lines) {
    if (!line.trim()) continue;
    let msg; try { msg = JSON.parse(line); } catch { continue; }
    if (msg.jsonrpc !== "2.0") continue;
    const { id, method, params } = msg;
    try {
      let result;
      switch (method) {
        case "initialize": result = { protocolVersion: "2024-11-05", capabilities: { tools: {} }, serverInfo: { name: "cline-mcp", version: "1.0.0" } }; break;
        case "initialized": continue;
        case "tools/list": result = { tools: TOOLS }; break;
        case "tools/call": result = await handleToolCall(params.name, params.arguments); break;
        default:
          process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id, error: { code: -32601, message: `Method not found: ${method}` } }) + "\n");
          continue;
      }
      process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id, result }) + "\n");
    } catch (err) {
      process.stdout.write(JSON.stringify({ jsonrpc: "2.0", id, error: { code: -32603, message: err.message } }) + "\n");
    }
  }
});
process.stdin.on("end", () => process.exit(0));
