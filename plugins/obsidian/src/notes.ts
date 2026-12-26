import type { Vault } from "obsidian";
export const outputFolder = "SEU-Pulse/输出";

export function pageLinks(q: string) {
  const found = new Set<string>();
  for (const match of q.matchAll(
    /https?:\/\/[^\s<>"，。！？；、（）【】]+/gi,
  )) {
    const url = new URL(match[0].replace(/[.,;!?)\]]+$/, ""));
    if (
      url.username ||
      url.password ||
      url.port ||
      /[?&](?:token|access_token|key|signature|password|auth|session|code)=/i.test(
        url.search,
      )
    )
      throw Error("请移除登录信息、访问令牌或非标准端口");
    url.hash = "";
    found.add(url.href);
  }
  return [...found];
}

export function outputTitle(input: string) {
  const name = input
    .replace(/[\x00-\x1f\\/:*?"<>|#^[\]\x60]/g, " ")
    .replace(/\s+/g, " ")
    .trim()
    .slice(0, 85)
    .replace(/^\.+|[. ]+$/g, "");
  if (!name || /^(con|prn|aux|nul|com\d|lpt\d)(\.|$)/i.test(name))
    return "校园资料";
  return name;
}

export function noteMarkdown(
  title: string,
  answer: string,
  sources: { url?: string; title: string }[],
) {
  // Keep normal Markdown headings, bullets, emphasis and tables. No embeds, HTML or executable fences.
  const content = answer
    .replace(/^# [^\n]*\n?/, "")
    .replace(/[\x60~]/g, "")
    .replace(/</g, "&lt;")
    .replace(/!\s*\[/g, "[")
    .replace(/\[\[/g, "［［")
    .replace(/\]\s*\(/g, "]（")
    .replace(/\]\s*:/g, "]：")
    .replace(/%%/g, "％％")
    .trim();
  const lines = ["# " + outputTitle(title), "", content];
  const links = sources.flatMap((s, i) => {
    if (!s.url || !/^https?:\/\//i.test(s.url)) return [];
    try {
      return [
        "- " +
          (i + 1) +
          ". [" +
          outputTitle(s.title) +
          "](<" +
          new URL(s.url).href +
          ">)",
      ];
    } catch {
      return [];
    }
  });
  if (links.length) lines.push("", "## 来源", "", ...links);
  return lines.join("\n") + "\n";
}

export async function saveNote(
  vault: Vault,
  title: string,
  answer: string,
  sources: { url?: string; title: string }[],
) {
  for (const dir of ["SEU-Pulse", outputFolder])
    if (!vault.getAbstractFileByPath(dir)) await vault.createFolder(dir);
  const base = outputFolder + "/" + outputTitle(title);
  let path = base + ".md";
  for (let i = 2; vault.getAbstractFileByPath(path); i++)
    path = base + " (" + i + ").md";
  return vault.create(path, noteMarkdown(title, answer, sources));
}
