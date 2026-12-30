function inline(row: HTMLElement, text: string) {
  for (const part of text.split(/(\*\*[^*]+\*\*|<br\s*\/?>)/gi)) {
    if (/^<br\s*\/?>$/i.test(part)) row.createEl("br");
    else if (part.startsWith("**") && part.endsWith("**") && part.length > 4)
      row.createEl("strong", { text: part.slice(2, -2) });
    else if (part) row.appendText(part);
  }
}

function cells(line: string): string[] {
  const value = line.trim();
  if (!value.includes("|")) return [];
  const parts: string[] = [];
  let cell = "";
  for (let i = 0; i < value.length; i++) {
    if (value[i] === "\\" && value[i + 1] === "|") cell += value[++i];
    else if (value[i] === "|") {
      if (i !== 0) parts.push(cell.trim());
      cell = "";
    } else cell += value[i];
  }
  if (cell || !value.endsWith("|")) parts.push(cell.trim());
  return parts;
}

// 只创建固定的 DOM 元素，不执行回答里的 HTML、嵌入或链接。
export function displayAnswer(el: HTMLElement, text: string) {
  el.empty();
  const lines = text.split(/\r?\n/);
  let fence = "";
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const marker = line.match(/^\s*(\x60{3,}|~{3,})/)?.[1];
    if (fence || marker) {
      if (!fence) fence = marker!;
      else if (marker?.startsWith(fence)) fence = "";
      el.createEl("div", { text: line });
      continue;
    }
    const divider = cells(lines[i + 1] ?? "");
    if (divider.length && divider.every(v => /^:?-+:?$/.test(v))) {
      const headers = cells(line);
      if (headers.length === divider.length && headers.some(Boolean)) {
        const box = el.createDiv({ cls: "sp-table-wrap" });
        box.setAttribute("role", "region");
        box.setAttribute("aria-label", "回答表格，可横向滚动");
        box.tabIndex = 0;
        const table = box.createEl("table", { cls: "sp-answer-table" });
        const head = table.createEl("thead").createEl("tr");
        const body = table.createEl("tbody");
        const align = divider.map(v => v.endsWith(":")
          ? v.startsWith(":") ? "sp-center" : "sp-end" : "sp-start");
        headers.forEach((h, j) => inline(head.createEl("th",
          { cls: align[j], attr: { scope: "col" } }), h));
        i++;
        while (i + 1 < lines.length) {
          const values = cells(lines[i + 1]);
          if (values.length !== headers.length) break;
          const row = body.createEl("tr");
          values.forEach((v, j) => inline(row.createEl("td", { cls: align[j] }), v));
          i++;
        }
        continue;
      }
    }
    const row = el.createEl(/^#+ /.test(line) ? "h3" : "div");
    inline(row, line.replace(/^#+ /, ""));
  }
}
