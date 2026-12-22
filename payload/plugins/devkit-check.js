// Автопроверка: после каждой правки .py дописывает найденные ошибки в ответ инструмента.
// Без зависимостей: OpenCode 2.x читает из экспорта только id и setup(), пакет @opencode/plugin не нужен.
import { execFile } from "node:child_process"
import { readFileSync } from "node:fs"

const KIT = "{{CACHE}}/devkit"

function quickCheck(path) {
  return new Promise((resolve) => {
    const { python } = JSON.parse(readFileSync(`${KIT}/config.json`, "utf8"))
    const args = [`${KIT}/kit.py`, "check", `path=${path}`, "quick=true"]
    const env = { ...process.env, PYTHONIOENCODING: "utf-8" }
    // при сбое самой проверки молчим: она не должна мешать работе
    execFile(python, args, { timeout: 15000, windowsHide: true, env }, (error, out) => resolve(error ? "" : out.trim()))
  })
}

function editedFiles(input) {
  const found = [input?.path, input?.filePath]
  for (const value of Object.values(input ?? {})) {
    if (typeof value !== "string") continue
    for (const m of value.matchAll(/^\*\*\* (?:Add|Update) File: (.+)$/gm)) found.push(m[1].trim())
  }
  return [...new Set(found.filter((p) => typeof p === "string" && /\.pyw?$/i.test(p)))].slice(0, 5)
}

export default {
  id: "devkit-check",
  async setup(ctx) {
    await ctx.tool.hook("execute.after", async (event) => {
      try {
        if (event.status !== "completed" || !["edit", "write", "patch"].includes(event.tool)) return
        const reports = (await Promise.all(editedFiles(event.input).map(quickCheck))).filter(Boolean)
        if (!reports.length) return
        const text = `\n\nАвтопроверка devkit, исправь сразу:\n${reports.join("\n")}`
        const content = event.result?.content
        event.result = {
          ...event.result,
          content: typeof content === "string" ? content + text : [...(content ?? []), { type: "text", text }],
        }
      } catch (error) {
        console.error("devkit-check:", error)
      }
    })
  },
}
