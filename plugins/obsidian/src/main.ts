import { pageLinks, outputTitle, saveNote, outputFolder } from "./notes";
export { pageLinks, outputTitle, saveNote, noteMarkdown } from "./notes";
import {
  ItemView,
  Modal,
  Notice,
  Plugin,
  PluginSettingTab,
  Setting,
  WorkspaceLeaf,
  TFile,
} from "obsidian";
import { spawn, ChildProcess } from "node:child_process";

const TYPE = "seu-pulse";
const modes = ["重要通知", "所有通知", "最近通知"];
const TASK = "seu-pulse-tasks",
  CHAT = "seu-pulse-chat";
const folder = "SEU-Pulse/待办";
type SourceChoice = { id: string; name: string; url: string };
type SearchScope = {
  local: boolean;
  online: boolean;
  cache: boolean;
  selected: string[] | null;
  websites?: string[];
  discover?: boolean;
  custom: { name: string; url: string }[];
};
function defaultScope(): SearchScope {
  return {
    local: true,
    online: true,
    discover: true,
    cache: true,
    selected: null,
    custom: [],
  };
}
const defaults = {
  scope: defaultScope(),
  root: "",
  distro: "Ubuntu",
  minutes: 30,
  focus: "",
  blocked: "",
  registered: "",
  model: false,
  shareProfile: false,
  firstOpen: true,
};
const words = (s: string) =>
  s
    .split(/[,，\n]/)
    .map((x) => x.trim())
    .filter(Boolean);
type TimeNode = {
  name: string;
  time: { raw: string; value: string | null; state: string };
  urgent?: boolean;
};
type Matter = {
  matter_id: string;
  name: string;
  description: string;
  category: string | null;
  tags: string[];
  time_nodes: TimeNode[];
  matter_time: TimeNode | null;
  evidence_refs: string[];
};
type Row = {
  id: string;
  title: string;
  audience_evidence?: string[];
  url: string | null;
  source: string;
  source_name?: string;
  content: string | null;
  status: string;
  level?: string;
  decision?: string;
  importance?: string;
  urgency?: string;
  eligibility?: string;
  alerts?: string[];
  gaps?: string[];
  facts?: Record<string, string>;
  facets?: Record<string, string[]>;
  related?: { title: string; url: string | null }[];
  attachments?: string[];
  revision_count?: number;
  error: string | null;
  published: string;
  matters: Matter[];
  matches: string[];
  handling: string;
  important: boolean;
  sort: string;
  upcoming: string;
  past: boolean;
};

export function day(d = new Date()) {
  return new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Shanghai" }).format(
    d,
  );
}
export function select(rows: Row[], mode: number, week = true, today = day()) {
  const monday = new Date(today + "T00:00:00Z");
  monday.setUTCDate(monday.getUTCDate() - ((monday.getUTCDay() + 6) % 7));
  const start = week ? monday.toISOString().slice(0, 10) : today;
  return rows
    .filter((r) =>
      mode === 0
        ? r.important
        : mode === 1 ||
          (!!r.published &&
            r.published.slice(0, 10) >= start &&
            r.published.slice(0, 10) <= today),
    )
    .sort(
      (a, b) =>
        b.published.localeCompare(a.published) || a.id.localeCompare(b.id),
    );
}
export default class Pulse extends Plugin {
  settings = { ...defaults };
  children = new Set<ChildProcess>();
  timer?: number;
  busy = false;
  alertTimer?: number;
  async remind() {
    if (this.closing || !this.settings.root) return;
    try {
      const alerts: string[] = await this.call("alerts");
      if (alerts.length) new Notice("校园提醒\n" + alerts.join("\n"), 15000);
    } catch {
      if (!this.closing) new Notice("提醒检查失败，请检查后端");
    }
  }
  closing = false;
  async onload() {
    const saved = await this.loadData();
    this.settings = {
      ...defaults,
      ...saved,
      scope: { ...defaultScope(), ...saved?.scope },
    };
    this.registerView(TYPE, (leaf) => new Inbox(leaf, this));
    this.registerView(TASK, (leaf) => new Tasks(leaf, this));
    this.registerView(CHAT, (leaf) => new Chat(leaf, this));
    for (const [type, icon, title] of [
      [TASK, "list-checks", "我的待办"],
      [CHAT, "messages-square", "校园助手"],
    ]) {
      this.addRibbonIcon(icon, title, () => this.show(type));
      this.addCommand({
        id: type,
        name: title,
        callback: () => this.show(type),
      });
    }
    this.addSettingTab(new Options(this));
    this.addRibbonIcon("graduation-cap", "校园通知", () => this.show());
    this.addCommand({
      id: "open",
      name: "查看校园通知",
      callback: () => this.show(),
    });
    this.addCommand({
      id: "sync",
      name: "立即采集",
      callback: () => this.sync(),
    });
    this.registerEvent(
      this.app.workspace.on("quit", (tasks) => tasks.addPromise(this.quit())),
    );
    this.app.workspace.onLayoutReady(() => {
      if (!this.closing) {
        this.schedule();
        const ws = this.app.workspace;
        const old =
          ws
            .getLeavesOfType?.(TYPE)
            ?.filter((l) => l.getRoot() !== ws.rootSplit) ?? [];
        if (old.length) {
          old.forEach((l) => l.detach());
          void this.show();
        }
        this.alertTimer = window.setInterval(() => void this.remind(), 60000);
        if (!old.length && this.settings.firstOpen && this.settings.root) {
          this.settings.firstOpen = false;
          void this.show().then(() => this.saveData(this.settings));
        }
        void this.sync();
      }
    });
  }
  schedule() {
    window.clearInterval(this.timer);
    this.timer = window.setInterval(
      () => void this.sync(),
      this.settings.minutes * 60000,
    );
  }
  async show(type = TYPE) {
    const ws = this.app.workspace;
    let leaf = ws
      .getLeavesOfType(type)
      .find((l) => l.getRoot() === ws.rootSplit);
    if (!leaf) {
      leaf = ws.getLeaf("tab");
      await leaf.setViewState({ type, active: true });
    }
    await ws.revealLeaf(leaf);
  }
  async createTask(r: Row) {
    const v = this.app.vault;
    const found = (await readTasks(this)).find((t) => t.source === source(r));
    if (!found) {
      for (const dir of ["SEU-Pulse", folder])
        if (!v.getAbstractFileByPath(dir)) await v.createFolder(dir);
      const name =
        r.title
          .replace(/[\\/:*?"<>|#^[\]\r\n]/g, " ")
          .trim()
          .slice(0, 85) || "校园待办";
      let path = folder + "/" + name + ".md";
      for (let i = 2; v.getAbstractFileByPath(path); i++)
        path = folder + "/" + name + " (" + i + ").md";
      await v.create(path, taskMarkdown(r));
    }
    await this.call("converted_to_todo", { id: r.id });
    new Notice("已保存到我的待办");
    await this.repaint();
    for (const l of this.app.workspace.getLeavesOfType(TASK))
      if (l.view instanceof Tasks) await l.view.refresh();
  }
  async call(op: string, extra: Record<string, unknown> = {}): Promise<any> {
    const s = this.settings;
    if (!s.root.startsWith("/") || (this.closing && !extra.closing))
      throw Error("请检查 SEU Pulse 项目绝对路径");
    const apiKey =
      op === "chat" || op === "next" || op === "review"
        ? this.app?.secretStorage?.getSecret("seu-pulse-deepseek") || undefined
        : undefined;
    const py = s.root + "/.venv/bin/python";
    const win = process.platform === "win32";
    const args = ["-m", "seu_pulse.desktop"];
    const proc = spawn(
      win ? "wsl.exe" : py,
      win ? ["-d", s.distro, "--cd", s.root, "--exec", py, ...args] : args,
      {
        cwd: win ? undefined : s.root,
        windowsHide: true,
        stdio: ["pipe", "pipe", "ignore"],
      },
    );
    this.children.add(proc);
    return new Promise((resolve, reject) => {
      let out = "";
      const timeout = window.setTimeout(
        () => {
          proc.stdin?.destroy();
          proc.kill();
        },
        extra.closing ? 31000 : op === "collect" ? 545000 : 200000,
      );
      proc.stdout?.setEncoding("utf8").on("data", (chunk) => (out += chunk));
      proc.on("error", () => reject(Error("无法启动 Python 或 WSL")));
      proc.on("close", (code) => {
        window.clearTimeout(timeout);
        this.children.delete(proc);
        try {
          if (code !== 0) throw Error();
          resolve(JSON.parse(out));
        } catch {
          reject(Error("后端失败或超时，请检查项目路径、环境和运行记录"));
        }
      });
      proc.stdin?.on("error", () => {});
      proc.stdin?.write(
        JSON.stringify({
          op,
          watch: true,
          focus: words(s.focus),
          blocked: words(s.blocked),
          registered: words(s.registered),
          ...extra,
          ...(["chat", "feed", "alerts", "review"].includes(op)
            ? {
                scope:
                  op === "chat" && extra.discoverOnce === true
                    ? { ...s.scope, discover: true }
                    : s.scope,
              }
            : {}),
          apiKey,
        }) + "\n",
      );
    });
  }
  async repaint() {
    for (const leaf of this.app.workspace.getLeavesOfType(TYPE))
      if (leaf.view instanceof Inbox) await leaf.view.refresh();
  }
  async sync() {
    if (this.busy || this.closing || !this.settings.root) return;
    this.busy = true;
    try {
      const totals = await this.call("collect");
      if (totals.failed_sources)
        new Notice("采集失败来源数 " + totals.failed_sources);
      await this.repaint();
      if (totals.successful_sources) await this.remind();
      while (!this.closing && this.settings.model) {
        const r = await this.call("next");
        if (!r.processed) break;
        await this.repaint();
        if (r.status === "valid") await this.remind();
        if (r.error) {
          new Notice("分析暂停 " + r.error);
          break;
        }
      }
    } catch (e) {
      if (!this.closing) new Notice(String(e));
    } finally {
      this.busy = false;
    }
  }
  stop() {
    this.closing = true;
    window.clearInterval(this.alertTimer);
    window.clearInterval(this.timer);
    for (const p of this.children) {
      p.stdin?.destroy();
      p.kill();
    }
  }
  async quit() {
    if (this.closing) return;
    this.stop();
    if (this.settings.root)
      await this.call("collect", { closing: true }).catch(() => {});
  }
  onunload() {
    this.stop();
  }
}

class ScopeModal extends Modal {
  draft: SearchScope;
  catalog: SourceChoice[] = [];
  constructor(private pulse: Pulse) {
    super(pulse.app);
    this.draft = JSON.parse(JSON.stringify(pulse.settings.scope));
  }
  async refresh(scope = this.draft) {
    const result = await this.pulse.call("scope", { scope });
    if (result.error) throw Error(result.error);
    this.catalog = result.sources;
  }
  async onOpen() {
    this.titleEl.setText("校园助手 · 检索范围");
    this.contentEl.setText("正在读取栏目…");
    try {
      await this.refresh();
      this.draw();
    } catch (e) {
      this.contentEl.setText(String(e));
    }
  }
  draw() {
    const el = this.contentEl,
      s = this.draft;
    el.empty();
    el.createEl("p", {
      text: "只影响校园助手。日常采集照常运行。全部关闭可停用材料检索，保留聊天和画像访谈。关闭官网访问后仍会调用 DeepSeek，发送问题与获准读取的材料。",
    });
    for (const [key, label] of [
      ["local", "本地通知库"],
      ["online", "联网读取授权网页和学校官网"],
      ["discover", "自动找网址 · 东大全校公开网站（所有专业、本科及研究生）"],
      ["cache", "读取已保存的官网快照"],
    ] as const) {
      new Setting(el).setName(label).addToggle((t) =>
        t.setValue(!!s[key]).onChange((v) => {
          s[key] = v;
        }),
      );
    }
    const bar = el.createDiv({ cls: "sp-scope-bar" });
    const selected = new Set(s.selected ?? this.catalog.map((x) => x.id));
    button(bar, "全选", () => {
      s.selected = null;
      this.draw();
    });
    button(bar, "清空", () => {
      s.selected = [];
      this.draw();
    });
    const status = bar.createEl("small");
    const update = () => {
      status.setText(
        "已选 " +
          this.catalog.filter((x) => selected.has(x.id)).length +
          " / " +
          this.catalog.length,
      );
    };
    update();
    const list = el.createDiv({ cls: "sp-scope-list" });
    for (const item of this.catalog) {
      const row = new Setting(list).setName(item.name).setDesc(item.url);
      row.addToggle((t) =>
        t.setValue(selected.has(item.id)).onChange((v) => {
          if (v) selected.add(item.id);
          else selected.delete(item.id);
          s.selected = [...selected];
          update();
        }),
      );
      if (item.id.startsWith("custom-"))
        row.addExtraButton((b) =>
          b
            .setIcon("trash")
            .setTooltip("移除自定义栏目")
            .onClick(() => {
              s.custom = s.custom.filter((c) => c.url !== item.url);
              if (s.selected)
                s.selected = s.selected.filter((id) => id !== item.id);
              this.catalog = this.catalog.filter((x) => x.id !== item.id);
              this.draw();
            }),
        );
    }
    const general = section(el, "授权任意公开网页或导师主页");
    general.createEl("p", {
      text: "允许读取下列入口及其同站同协议链接。支持网页、文本、PDF、DOCX、XLSX、PPTX，不发送登录凭据。每行一个网址。临时查询可直接把链接发给助手，无需永久授权。",
    });
    const urls = general.createEl("textarea", {
      placeholder: "https://example.edu/people/",
    });
    urls.value = (s.websites ?? []).join("\n");
    urls.oninput = () => {
      s.websites = urls.value
        .split("\n")
        .map((x) => x.trim())
        .filter(Boolean);
    };
    const add = section(el, "添加东南大学公开栏目");
    add.createEl("p", {
      text: "仅支持 HTTPS WebPlus 列表页，如 https://xsc.seu.edu.cn/64945/list.htm。添加后仅用于问答，实际可读性取决于学校网站。",
    });
    const name = add.createEl("input", { placeholder: "栏目名称" });
    const url = add.createEl("input", { placeholder: "https://…/list.htm" });
    url.type = "url";
    button(add, "添加到列表", async () => {
      const item = { name: name.value.trim(), url: url.value.trim() };
      if (!item.name || !item.url) throw Error("请输入名称和列表地址");
      await this.refresh({ ...s, custom: [...s.custom, item] });
      if (this.draft !== s) return;
      s.custom.push(item);
      const added = this.catalog.find((c) => c.url === item.url);
      if (added && s.selected) s.selected.push(added.id);
      this.draw();
    });
    el.createEl("small", {
      text: "保存后，新问题不再发送之前的对话与来源。已显示的消息保留。",
    });
    const footer = el.createDiv({ cls: "sp-scope-bar" });
    button(footer, "恢复默认", () => {
      this.draft = defaultScope();
      this.catalog = this.catalog.filter((x) => !x.id.startsWith("custom-"));
      this.draw();
    });
    button(footer, "取消", () => this.close());
    button(
      footer,
      "保存范围",
      async () => {
        if (s.websites) {
          s.websites = s.websites.map((u) => {
            const pages = pageLinks(u);
            if (pages.length !== 1 || !/^https?:\/\//i.test(u))
              throw Error("请检查网页入口，每行填写一个 HTTP 或 HTTPS 地址");
            return pages[0];
          });
        }
        await this.refresh(s);
        await this.pulse.saveData({ ...this.pulse.settings, scope: s });
        this.pulse.settings.scope = s;
        for (const l of this.pulse.app.workspace.getLeavesOfType(CHAT))
          if (l.view instanceof Chat) l.view.resetScope();
        this.close();
        new Notice("检索范围已保存");
      },
      true,
    );
  }
}

class Options extends PluginSettingTab {
  constructor(private pulse: Pulse) {
    super(pulse.app, pulse);
  }
  display() {
    const el = this.containerEl,
      p = this.pulse,
      s = p.settings;
    el.empty();
    new Setting(el)
      .setName("校园助手检索范围")
      .setDesc("选择本地通知、官网、历史快照及允许查阅的栏目")
      .addButton((b) =>
        b.setButtonText("管理范围").onClick(() => new ScopeModal(p).open()),
      );
    const store = p.app.secretStorage;
    const id = "seu-pulse-deepseek";
    let key: HTMLInputElement;
    const api = new Setting(el)
      .setName("DeepSeek API Key")
      .setDesc(
        "保存到 Obsidian 密钥库，聊天与自动分析共用。留空并保存可恢复使用后端密钥。",
      );
    api
      .addText((t) => {
        key = t.inputEl;
        key.type = "password";
        key.autocomplete = "off";
        key.placeholder = store?.getSecret(id)
          ? "已保存 · 输入可替换"
          : "使用后端环境或 .env";
      })
      .addButton((b) =>
        b.setButtonText("保存").onClick(() => {
          if (!store) {
            new Notice("请升级 Obsidian 至 1.11.4 或更高版本");
            return;
          }
          const v = key.value.trim();
          if (v && !/^[!-~]+$/.test(v)) {
            new Notice("请检查密钥格式");
            return;
          }
          store.setSecret(id, v);
          key.value = "";
          this.display();
          new Notice(v ? "密钥已保存" : "已切换至后端密钥");
        }),
      );
    new Setting(el)
      .setName("测试已保存的密钥")
      .setDesc("向 DeepSeek 发送一条简短测试消息，不含画像或通知。")
      .addButton((b) =>
        b.setButtonText("测试连接").onClick(async () => {
          b.setDisabled(true);
          try {
            if (key.value) {
              new Notice("请先保存新密钥");
              return;
            }
            const r = await p.call("chat", {
              question: "连接测试，请简短回复正常",
              ids: [],
            });
            new Notice(r.error || "DeepSeek 连接正常");
          } catch {
            new Notice("无法连接 Python 后端");
          } finally {
            b.setDisabled(false);
          }
        }),
      );
    new Setting(el)
      .setName("聊天时附上个人画像")
      .setDesc(
        "允许发送学籍、兴趣、目标、屏蔽词和已报名项目。默认关闭，关闭后仍可用自然语言提出修改。",
      )
      .addToggle((t) =>
        t.setValue(s.shareProfile).onChange(async (v) => {
          s.shareProfile = v;
          await p.saveData(s);
        }),
      );
    new Setting(el)
      .setName("兴趣方向与重要通知")
      .setDesc(
        "极高、高兴趣通常进入重要通知；一般兴趣保留在所有通知。可在助手中调整。",
      )
      .addButton((b) =>
        b.setButtonText("查看画像").onClick(async () => {
          await p.show(CHAT);
          for (const l of p.app.workspace.getLeavesOfType(CHAT))
            if (l.view instanceof Chat) await l.view.reply("查看画像");
        }),
      );
    for (const [key, title] of [
      ["root", "本机后端绝对路径（Windows 填 WSL 路径）"],
      ["distro", "Windows 的 WSL 发行版"],
      ["focus", "关注词（逗号分隔）"],
      ["registered", "已报名项目关键词（仅本地，逗号分隔）"],
      ["blocked", "屏蔽词（仅在本地过滤）"],
    ] as const) {
      new Setting(el).setName(title).addText((t) =>
        t.setValue(s[key]).onChange(async (v) => {
          s[key] = v.trim();
          await p.saveData(s);
        }),
      );
    }
    new Setting(el).setName("采集间隔（分钟）").addText((t) =>
      t.setValue(String(s.minutes)).onChange(async (v) => {
        if (Number.isInteger(+v) && +v > 0 && +v <= 35791) {
          s.minutes = +v;
          p.schedule();
          await p.saveData(s);
        }
      }),
    );
    new Setting(el)
      .setName("启用新通知分析")
      .setDesc(
        "向 DeepSeek 发送新增官网通知，产生 API 费用。自动分析不会发送用户画像。",
      )
      .addToggle((t) =>
        t.setValue(s.model).onChange(async (v) => {
          s.model = v;
          await p.saveData(s);
        }),
      );
    new Setting(el).addButton((b) =>
      b.setButtonText("应用并同步").onClick(async () => {
        await p.repaint();
        await p.sync();
      }),
    );
  }
}

function button(
  el: HTMLElement,
  name: string,
  run: () => unknown,
  active = false,
) {
  const b = el.createEl("button", { text: name, cls: active ? "mod-cta" : "" });
  b.onclick = async () => {
    b.disabled = true;
    try {
      await run();
    } catch (e) {
      new Notice(String(e));
    } finally {
      b.disabled = false;
    }
  };
  return b;
}
function link(el: HTMLElement, title: string, url?: string | null) {
  if (url && /^https?:\/\//i.test(url))
    el.createEl("a", { text: title, href: url, cls: "external-link" });
}
function section(el: HTMLElement, title: string) {
  const box = el.createEl("details");
  box.createEl("summary", { text: title });
  return box;
}
export function paragraphs(text: string) {
  return text
    .replace(
      /\s+(?=(?:[一二三四五六七八九十]+、|\d{1,2}、|[（(]\d+[）)]|[-•] ))/g,
      "\n",
    )
    .replace(/([。！？])\s*/g, "$1\n")
    .split(/\n+/)
    .map((v) => v.trim())
    .filter(Boolean);
}
function prose(el: HTMLElement, text: string) {
  for (const s of paragraphs(text)) {
    const p = el.createEl("p");
    for (const part of s.split(/(https?:\/\/[^\s，。；<>]+)/g))
      if (/^https?:\/\//.test(part)) link(p, part, part);
      else p.appendText(part);
  }
}
function nodes(r: Row) {
  return r.matters
    .flatMap((m) => m.time_nodes)
    .filter(
      (n) =>
        /^\d{4}-\d\d-\d\d/.test(n.time.value ?? "") &&
        n.time.state !== "conflict" &&
        (!n.name.endsWith("（流程表述）") ||
          !r.matters.some((m) =>
            m.time_nodes.some(
              (other) =>
                other.time.value === n.time.value &&
                !other.name.endsWith("（流程表述）"),
            ),
          )),
    )
    .sort((a, b) => a.time.value!.localeCompare(b.time.value!));
}
export function taskDate(r: Row) {
  const all = nodes(r);
  return (
    (
      all.find((n) => n.name.endsWith("截止")) ??
      all.find(
        (n) =>
          /活动|开讲|开始|举行|讲座|比赛时间|会议时间|宣讲会|发生|举办|起始|报告时间/.test(
            n.name,
          ) && !/结束|公布/.test(n.name),
      )
    )?.time.value?.slice(0, 10) ?? ""
  );
}
const source = (r: Row) => r.url || "通知：" + r.title;
function plain(v: string) {
  return v.replace(/[\r\n<>\[\]`*_!#]/g, " ").trim();
}
export function taskMarkdown(r: Row) {
  const date = taskDate(r),
    lines = [
      ...new Set(
        nodes(r).map((n) => "- " + n.time.value + " · " + plain(n.name)),
      ),
    ];
  return [
    "---",
    "type: seu-task",
    "date: " + (date || "null"),
    "source: " + JSON.stringify(source(r)),
    "---",
    "",
    "- [ ] " + plain(r.title),
    "",
    ...(lines.length ? ["## 时间安排", "", ...lines, ""] : []),
    "## 我的记录",
    "",
    "",
    ...(r.url ? ["[查看学校原文](<" + r.url + ">)"] : []),
    "",
  ].join("\n");
}
export function parseTask(text: string) {
  const header = text.match(/^---\r?\n([\s\S]*?)\r?\n---/i)?.[1] ?? "";
  const check = text.match(/^- \[([ xX])\] (.+)$/m);
  if (!check || !/^type: ['"]?seu-task['"]?\s*$/m.test(header)) return null;
  const raw = header.match(/^source: (.+)$/m)?.[1]?.trim() ?? "";
  return {
    title: check[2].trim(),
    done: check[1] !== " ",
    source: raw.startsWith('"') ? JSON.parse(raw) : raw.replace(/^'|'$/g, ""),
    date: header.match(/^date: ['"]?(\d{4}-\d\d-\d\d)/m)?.[1] ?? "",
  };
}
async function readTasks(p: Pulse) {
  const v = p.app.vault;
  const tasks = [];
  for (const file of v
    .getMarkdownFiles()
    .filter((f) => f.path.startsWith(folder + "/"))) {
    const text = await v.read(file);
    let task;
    try {
      task = parseTask(text);
    } catch {
      continue;
    }
    if (task) tasks.push({ ...task, file, text });
  }
  return tasks.sort(
    (a, b) =>
      (a.date || "9999").localeCompare(b.date || "9999") ||
      a.title.localeCompare(b.title),
  );
}
type Task = Awaited<ReturnType<typeof readTasks>>[number];
abstract class Page extends ItemView {
  constructor(
    leaf: WorkspaceLeaf,
    public p: Pulse,
  ) {
    super(leaf);
  }
  frame(title: string) {
    this.contentEl.empty();
    this.contentEl.addClass("seup");
    const el = this.contentEl.createDiv({ cls: "sp-body" });
    const nav = el.createDiv({ cls: "sp-bar sp-top" });
    nav.createEl("small", { text: "SEU  /  PULSE", cls: "sp-brand" });
    for (const [name, type] of [
      ["校园通知", TYPE],
      ["我的待办", TASK],
      ["校园助手", CHAT],
    ]) {
      if (name !== title) button(nav, name, () => this.p.show(type));
    }
    el.createEl("h1", { text: title });
    return el;
  }
}
class Inbox extends Page {
  mode = 0;
  week = true;
  gen = 0;
  getViewType() {
    return TYPE;
  }
  getDisplayText() {
    return "校园通知";
  }
  getIcon() {
    return "graduation-cap";
  }
  async onOpen() {
    await this.refresh();
    this.registerInterval(
      window.setInterval(() => {
        if (
          this.containerEl.isShown() &&
          (this.mode === 0 || !this.contentEl.querySelector("details[open]"))
        )
          void this.refresh();
      }, 60000),
    );
  }
  async refresh() {
    const id = ++this.gen;
    try {
      const rows: Row[] = await this.p.call("feed");
      if (id !== this.gen) return;
      const expanded = new Set(
        Array.from(
          this.contentEl.querySelectorAll<HTMLDetailsElement>(
            "details.sp-card[open]",
          ),
          (x) => x.dataset.notice,
        ),
      );
      const scroll = this.contentEl.scrollTop;
      const el = this.frame("校园通知"),
        bar = el.createDiv({ cls: "sp-bar" });
      modes.forEach((name, i) =>
        button(
          bar,
          name,
          () => {
            this.mode = i;
            return this.refresh();
          },
          i === this.mode,
        ),
      );
      button(bar, "同步", () => this.p.sync()).addClass("sp-right");
      if (this.mode === 2) {
        const range = el.createDiv({ cls: "sp-bar" });
        ["本周", "本日"].forEach((s, i) =>
          button(
            range,
            s,
            () => {
              this.week = !i;
              return this.refresh();
            },
            this.week === !i,
          ),
        );
      }
      const list = select(rows, this.mode, this.week);
      el.createEl("small", {
        text: list.length
          ? list.length + " 条 · 按发布时间排列"
          : "暂无符合条件的通知",
      });
      list.forEach((r) => this.card(el, r, expanded.has(r.id)));
      this.contentEl.scrollTop = scroll;
    } catch (e) {
      this.contentEl.setText(String(e));
    }
  }
  card(el: HTMLElement, r: Row, open = false) {
    const box = section(el, r.title);
    box.addClass("sp-card");
    box.dataset.notice = r.id;
    box.open = open;
    const summary = box.querySelector("summary")!;
    summary.createEl("small", {
      text:
        "发布于 " +
        (r.published?.slice(0, 10) || "日期未知") +
        "  ·  " +
        (r.source_name || r.source) +
        (r.gaps?.length ? "  ·  待核实" : ""),
    });
    const actions = box.createDiv({ cls: "sp-bar" });
    if (r.handling === "pending") {
      button(actions, "转为待办", () => this.p.createTask(r), true);
      button(actions, "忽略", async () => {
        await this.p.call("ignored", { id: r.id });
        await this.refresh();
      });
    } else if (r.handling === "ignored")
      button(actions, "转为待办", () => this.p.createTask(r));
    else
      button(actions, "查看待办", async () => {
        const task = (await readTasks(this.p)).find(
          (t) => t.source === source(r),
        );
        if (task) await this.app.workspace.getLeaf("tab").openFile(task.file);
        else new Notice("找不到关联笔记，请检查 SEU-Pulse/待办 目录");
      });
    link(actions, "学校原文", r.url);
    if (r.alerts?.length && r.level === "L0")
      box.createEl("strong", { text: r.alerts.join(" · ") });
    if (r.gaps?.length)
      box.createDiv({ cls: "sp-gap", text: r.gaps.join(" · ") });
    const timeline = nodes(r);
    if (timeline.length) {
      box.createEl("h3", { text: "时间安排" });
      for (const line of new Set(
        timeline.map((n) => n.time.value + "  ·  " + n.name),
      ))
        box.createDiv({ cls: "sp-time", text: line });
    }
    if (r.status === "valid" && !timeline.length) {
      box.createEl("p", {
        text: r.matters.some((m) => m.time_nodes.length)
          ? "时间待核实，请查看原文"
          : "时间安排 · 未提及",
      });
    }
    const fields = Object.entries(r.facts ?? {});
    if (fields.length || r.status === "valid") {
      const facts = section(box, "参与条件与原文依据");
      for (const [k, v] of fields) {
        facts.createEl("strong", { text: k });
        prose(facts, v);
      }
      if (r.status === "valid") {
        const missing = ["申请条件", "地点", "费用", "资助"].filter(
          (k) => !r.facts?.[k],
        );
        if (missing.length)
          facts.createEl("small", {
            text: "提取结果未提及 · " + missing.join("、"),
          });
      }
    }
    for (const m of r.matters.filter((m) => m.matter_id)) {
      const d = section(box, m.name);
      prose(d, m.description);
      for (const n of m.time_nodes.filter((n) => !n.time.value))
        d.createEl("p", { text: n.name + " · " + n.time.raw });
      const refs = section(d, "查看依据");
      for (const q of m.evidence_refs) refs.createEl("blockquote", { text: q });
    }
    if (r.content)
      prose(
        section(
          box,
          r.status === "missing_content" ? "官网摘要" : "官网原文与摘录",
        ),
        r.content,
      );
    else box.createEl("p", { text: "暂无可读正文，请查看学校原文。" });
    for (const u of r.attachments ?? []) link(box.createEl("p"), "官网附件", u);
    for (const t of r.related ?? []) link(box.createEl("p"), t.title, t.url);
    const meta = section(box, "分类与关注原因");
    for (const [k, v] of Object.entries(r.facets ?? {}))
      if (v.length) meta.createEl("p", { text: k + " · " + v.join("、") });
    meta.createEl("p", { text: r.matches.join("、") });
  }
}
export function monthDays(month: string) {
  const first = new Date(month + "-01T00:00:00Z"),
    offset = (first.getUTCDay() + 6) % 7;
  return Array.from({ length: 42 }, (_, i) =>
    new Date(first.getTime() + (i - offset) * 86400000)
      .toISOString()
      .slice(0, 10),
  );
}
class Tasks extends Page {
  month = day().slice(0, 7);
  calendar = false;
  gen = 0;
  getViewType() {
    return TASK;
  }
  getDisplayText() {
    return "我的待办";
  }
  getIcon() {
    return "list-checks";
  }
  async onOpen() {
    await this.refresh();
    const update = (f: { path: string }) => {
      if (f.path.startsWith(folder + "/")) void this.refresh();
    };
    this.registerEvent(this.app.vault.on("modify", update));
    this.registerEvent(this.app.vault.on("delete", update));
    this.registerEvent(this.app.vault.on("rename", update));
  }
  openTaskNote(t: Task) {
    return this.app.workspace.getLeaf("tab").openFile(t.file);
  }
  async refresh() {
    const id = ++this.gen,
      list = await readTasks(this.p);
    if (id !== this.gen) return;
    const el = this.frame("我的待办"),
      bar = el.createDiv({ cls: "sp-bar" });
    button(
      bar,
      "列表",
      () => {
        this.calendar = false;
        return this.refresh();
      },
      !this.calendar,
    );
    button(
      bar,
      "月历",
      () => {
        this.calendar = true;
        return this.refresh();
      },
      this.calendar,
    );
    if (!list.length)
      el.createEl("p", { text: "在校园通知标题下点击“转为待办”即可添加。" });
    if (this.calendar) {
      const nav = el.createDiv({ cls: "sp-bar" });
      const move = (n: number) => {
        const dt = new Date(this.month + "-01T00:00:00Z");
        dt.setUTCMonth(dt.getUTCMonth() + n);
        this.month = dt.toISOString().slice(0, 7);
        return this.refresh();
      };
      button(nav, "‹ 上月", () => move(-1));
      nav.createEl("strong", { text: this.month });
      button(nav, "下月 ›", () => move(1));
      button(nav, "本月", () => {
        this.month = day().slice(0, 7);
        return this.refresh();
      });
      const grid = el.createDiv({ cls: "sp-grid" });
      for (const d of "一二三四五六日") grid.createEl("strong", { text: d });
      for (const d of monthDays(this.month)) {
        const cell = grid.createDiv({ cls: "sp-day" });
        if (!d.startsWith(this.month)) cell.addClass("sp-muted");
        if (d === day()) cell.addClass("sp-today");
        cell.createEl("small", { text: String(Number(d.slice(-2))) });
        for (const t of list.filter((x) => x.date === d))
          button(cell, (t.done ? "✓ " : "") + t.title, () =>
            this.openTaskNote(t),
          );
      }
      el.createEl("h3", { text: "未定日期" });
    }
    for (const t of list.filter((t) => !this.calendar || !t.date)) {
      const line = el.createDiv({ cls: "sp-task" });
      const save = async (fn: (s: string) => string) => {
        try {
          await this.app.vault.process(t.file, (s) => {
            if (s !== t.text) throw Error("笔记已变化，请重新编辑");
            return fn(s);
          });
          await this.refresh();
        } catch (e) {
          new Notice(String(e));
          await this.refresh();
        }
      };
      const check = line.createEl("input", { type: "checkbox" });
      check.checked = t.done;
      check.onchange = () =>
        save((s) =>
          s.replace(/^- \[[ xX]\]/m, check.checked ? "- [x]" : "- [ ]"),
        );
      const name = button(line, t.title, () => this.openTaskNote(t));
      if (t.done) name.addClass("sp-done");
      const dt = line.createEl("input", { type: "date" });
      dt.value = t.date;
      dt.setAttribute("aria-label", "修改待办日期");
      dt.onchange = () =>
        save((s) =>
          /^date:.*$/m.test(s)
            ? s.replace(/^date:.*$/m, "date: " + (dt.value || "null"))
            : s.replace(/^---/, "---\ndate: " + (dt.value || "null")),
        );
    }
  }
}

const education: Record<string, string> = {
  专业: "major",
  学院: "college",
  年级: "grade",
  学历: "degree",
  入学年份: "enrollment_year",
};
function displayAnswer(el: HTMLElement, text: string) {
  el.empty();
  for (const line of text.split("\n")) {
    const row = el.createEl(/^#+ /.test(line) ? "h3" : "div");
    line
      .replace(/^#+ /, "")
      .split(/(\*\*[^*]+\*\*)/g)
      .forEach((part) => {
        if (part.startsWith("**"))
          row.createEl("strong", { text: part.slice(2, -2) });
        else row.appendText(part);
      });
  }
}
const toolLabels: Record<string, string> = {
  search_web: "自动查找网址",
  search_cache: "搜索历史资料",
  search_notices: "检索本地通知",
  search_official: "检索学校官网",
  read_document: "阅读原文",
  read_webpage: "读取授权网页",
  read_profile: "读取授权画像",
  prepare_todo: "准备待办",
  propose_profile: "准备画像更新",
};
class Chat extends Page {
  getViewType() {
    return CHAT;
  }
  getDisplayText() {
    return "校园助手";
  }
  getIcon() {
    return "messages-square";
  }
  history!: HTMLElement;
  results: string[] = [];
  previous: string[] = [];
  guidance = false;
  scopeEpoch = 0;
  resetScope() {
    this.scopeEpoch++;
    this.turns = [];
    this.results = [];
    this.previous = [];
    if (this.history) {
      this.history
        .querySelectorAll("button")
        .forEach((b) => (b.disabled = true));
      this.guidance = false;
      this.bubble("检索范围已更新，后续提问从新上下文开始。");
    }
  }
  requestReview() {
    const b = this.bubble(
      "用已确认的画像重选重要通知？将向 DeepSeek 发送学籍、目标、兴趣、长期要求、已报名与屏蔽词，以及允许检索的候选通知标题和正文节选。每批最多 16 条，会消耗 API 额度。不会重新提取事项。",
    );
    button(
      b,
      "确认并重选",
      async () => {
        b.setText("正在匹配个人目标和通知…");
        try {
          const r = await this.p.call("review", { confirmed: true });
          if (r.error) {
            b.setText(r.error);
            return;
          }
          b.setText(
            "已评估 " +
              r.count +
              " 条候选，其中 " +
              (r.important || 0) +
              " 条匹配重要兴趣。即时提醒另行保留。",
          );
          if (r.remaining)
            button(b, "继续评估其余 " + r.remaining + " 条", () =>
              this.requestReview(),
            );
          await this.p.repaint();
          button(b, "查看重要通知", async () => {
            await this.p.show(TYPE);
            for (const l of this.p.app.workspace.getLeavesOfType(TYPE))
              if (l.view instanceof Inbox) {
                l.view.mode = 0;
                await l.view.refresh();
              }
          });
        } catch {
          b.setText("重选未完成，已完成批次会保留。");
        }
      },
      true,
    );
    button(b, "取消", () => b.setText("已取消，本地匹配继续生效。"));
  }
  offerNote(reply: any, q: string) {
    const card = this.bubble("保存到 " + outputFolder + "，已有笔记会保留。");
    const input = card.createEl("input", {
      type: "text",
      placeholder: "笔记标题",
    });
    input.value = outputTitle(
      reply.answer.match(/^# (.+)$/m)?.[1] ||
        reply.sources?.[0]?.title ||
        q.slice(0, 36),
    );
    button(
      card,
      "确认保存笔记",
      async () => {
        const file = await saveNote(
          this.app.vault,
          input.value,
          reply.answer,
          reply.sources || [],
        );
        card.setText("已保存 · " + file.path);
        button(card, "打开笔记", () =>
          this.app.workspace.getLeaf("tab").openFile(file),
        );
      },
      true,
    );
    button(card, "取消", () => card.setText("已取消保存"));
    this.history.scrollTop = this.history.scrollHeight;
  }
  turns: { question: string; answer: string }[] = [];
  shared = false;
  bubble(msg: string, user = false) {
    const b = this.history.createDiv({ cls: user ? "sp-msg sp-me" : "sp-msg" });
    b.createDiv({ text: msg });
    this.history.scrollTop = this.history.scrollHeight;
    return b;
  }
  async onOpen() {
    const el = this.frame("校园助手");
    el.addClass("sp-chat");
    this.history = el.createDiv({ cls: "sp-history" });
    this.bubble(
      this.p.settings.root
        ? "想查哪个学院的通知、导师或规定？也可以告诉我最近最怕错过哪种机会。"
        : "欢迎使用 SEU Pulse。请先按插件说明安装 Python 后端，在设置 → SEU Pulse 填写后端路径。聊天需要你自己的 DeepSeek 密钥。无需先填写个人画像。",
    );
    const tools = el.createDiv({ cls: "sp-bar" });
    button(tools, "检索范围", () => new ScopeModal(this.p).open());
    button(tools, "聊聊偏好", () => {
      this.guidance = true;
      this.bubble(
        "最近有没有一条你希望更早看到的通知？也可以说说哪些消息经常打扰你。",
      );
    });
    button(tools, "整理对话偏好", () =>
      this.reply(
        "请只从我最近的表述中提炼明确的长期偏好，排除临时查询。",
        [],
        true,
      ),
    );
    button(tools, "AI 重选重要通知", () => this.requestReview());
    button(tools, "查看画像", () => this.reply("查看画像"));
    button(tools, "重要通知规则", () => this.reply("重要通知规则"));
    button(tools, "清空对话", () => {
      this.scopeEpoch++;
      this.turns = [];
      this.results = [];
      this.previous = [];
      this.guidance = false;
      this.history.empty();
    });
    el.createEl("small", {
      text: "问题和所查材料将发给 DeepSeek。完整画像默认不共享，修改偏好、创建待办与笔记均需确认。",
    });
    const bar = el.createDiv({ cls: "sp-compose" }),
      input = bar.createEl("textarea", {
        placeholder: "输入问题，Shift + Enter 换行",
      });
    const send = button(
      bar,
      "发送",
      async () => {
        const q = input.value.trim();
        if (!q) return;
        input.value = "";
        this.bubble(q, true);
        try {
          await this.reply(q);
        } catch {
          this.bubble("未能完成请求，请检查本地后端和画像配置。");
        } finally {
          this.history.scrollTop = this.history.scrollHeight;
          input.focus();
        }
      },
      true,
    );
    input.onkeydown = (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        send.click();
      }
    };
  }
  async reply(
    q: string,
    approvedPages: string[] = [],
    summarizePreferences = false,
    discoverOnce?: boolean,
  ) {
    const s = this.p.settings;
    if (q.length > 2000) {
      this.bubble("请将问题缩短至 2000 字以内");
      return;
    }
    if (q === "重要通知规则") {
      this.bubble(
        "重要通知显示尚未处理或发生重要变更的 L0、L1。\n\nL1 · 你确认的高优先级兴趣、关注词、已报名项目及需跟进的结果。\nL2 · 一般兴趣及普通活动。\nL0 · 重要变更或有价值通知临近截止。\nL3 · 静默存档。资格限制、过期、缺正文、重复与屏蔽也会影响结果。\n\n展开通知的“分类与关注原因”可以查看具体依据。确认偏好后可按目标和具体要求重选。最后的截止或活动日期过后会自动退出重要通知。",
      );
      return;
    }
    if (q === "查看画像") {
      const profile = await this.p.call("profile"),
        edu = profile.education;
      const lines = [
        edu.university || "学校未设置",
        ...Object.entries(education).map(
          ([k, v]) => k + " · " + (edu[v] || "未设置"),
        ),
        "目标 · " + profile.goals.join("、"),
        "长期偏好 · " + (profile.preferences?.join("；") || "未设置"),
      ];
      for (const [key, label] of [
        ["highest", "极高"],
        ["high", "高"],
        ["medium", "一般"],
      ]) {
        lines.push("\n" + label + "兴趣");
        for (const [group, terms] of Object.entries(
          profile[key] as Record<string, string[]>,
        ))
          lines.push(group + " · " + terms.join("、"));
      }
      lines.push(
        "\n额外关注 · " + (s.focus || "无"),
        "屏蔽 · " + [...profile.exclusions, ...words(s.blocked)].join("、"),
        "已报名 · " +
          ([...profile.registered_projects, ...words(s.registered)].join(
            "、",
          ) || "无"),
        "聊天附带画像 · " + (s.shareProfile ? "开启" : "关闭"),
      );
      this.bubble(lines.join("\n"));
      return;
    }
    if (this.shared !== s.shareProfile) {
      this.turns = [];
      this.shared = s.shareProfile;
    }
    const epoch = this.scopeEpoch;
    let links: string[];
    try {
      links = pageLinks(q);
    } catch (e) {
      this.bubble(String(e));
      return;
    }
    if (
      !links.length &&
      discoverOnce === undefined &&
      !summarizePreferences &&
      s.scope.online &&
      !s.scope.discover &&
      /查|找|搜|了解|介绍|总结/.test(q) &&
      /导师|教授|老师|主页|教师|网址|官网|计软智/.test(q)
    ) {
      const card = this.bubble(
        "允许本次自动查找网址？可访问学校和全校院系的公开网站。也可在检索范围中长期开启。",
      );
      const proceed = async (allow: boolean) => {
        if (epoch !== this.scopeEpoch) return;
        card.setText(allow ? "已允许本次自动查找" : "仅使用原检索范围");
        await this.reply(q, [], false, allow);
      };
      button(card, "本次允许", () => proceed(true), true);
      button(card, "仅用原范围", () => proceed(false));
      return;
    }
    if (approvedPages.length && !s.scope.online) {
      this.bubble("联网已关闭，未发送请求。");
      return;
    }
    if (links.length && !approvedPages.length) {
      if (!s.scope.online) {
        this.bubble("联网已关闭，可在检索范围中开启。");
        return;
      }
      if (links.length > 8) {
        this.bubble("一次最多阅读 8 个入口。");
        return;
      }
      if (
        !links.every(
          (u) =>
            s.scope.websites?.includes(u) ||
            (s.scope.discover &&
              new URL(u).protocol === "https:" &&
              new URL(u).hostname.endsWith(".seu.edu.cn")),
        )
      ) {
        const b = this.bubble(
          "本次允许读取以下入口及同站同协议链接，并将公开内容发给 DeepSeek？不会加入定时采集。\n" +
            links.join("\n"),
        );
        button(
          b,
          "仅本次允许",
          async () => {
            b.setText("已授权本次查询");
            await this.reply(q, links);
            this.history.scrollTop = this.history.scrollHeight;
          },
          true,
        );
        button(b, "取消", () => b.setText("已取消，未发送请求。"));
        return;
      }
      approvedPages = links;
    }
    const pending = this.bubble("正在处理…");
    try {
      const reply = await this.p.call("chat", {
        question: q,
        ids: this.results,
        previous: this.previous,
        approvedPages,
        discoverOnce,
        summarizePreferences,
        guidance: this.guidance,
        history: this.turns,
        shareProfile: this.shared,
      });
      if (epoch !== this.scopeEpoch) {
        pending.setText("检索范围已变更，旧回复已丢弃。");
        return;
      }
      if (reply.error) {
        pending.setText(reply.error);
        return;
      }
      displayAnswer(pending, reply.answer);
      button(pending, "复制回答", async () => {
        try {
          await navigator.clipboard.writeText(reply.answer);
          new Notice("已复制回答");
        } catch {
          new Notice("剪贴板不可用，请选中文字后按 Ctrl+C");
        }
      });
      if (reply.trace?.length) {
        const steps = section(
          pending,
          "执行记录 · " +
            reply.trace.length +
            " 步 · 联网请求 " +
            reply.fetches +
            " · 缓存 " +
            reply.cacheHits,
        );
        for (const t of reply.trace)
          steps.createDiv({
            text:
              (toolLabels[t.tool] || "未知操作") +
              " · " +
              (t.ok
                ? t.hits !== undefined
                  ? t.hits + " 条"
                  : t.pages !== undefined
                    ? t.pages + " 页"
                    : "完成"
                : "未完成 " + (t.error || "")) +
              " · " +
              t.ms +
              " ms",
          });
      }
      const sources = reply.sources || [];
      if (sources.length) {
        this.previous = sources
          .map((source: any) => source.handle)
          .filter(Boolean)
          .slice(0, 16);
        this.results = sources
          .map((x: any) => x.notice)
          .filter(Boolean)
          .slice(0, 4);
        sources.forEach((source: any, i: number) => {
          const row = pending.createDiv({ cls: "sp-result" });
          link(row, "[" + (i + 1) + "] " + source.title, source.url);
          if (source.fetched)
            row.createEl("small", {
              text: "获取于 " + day(new Date(source.fetched * 1000)),
            });
          if (source.kind === "历史官网快照")
            row.createEl("small", { text: "历史快照" });
          if (source.kind === "仅标题或摘要")
            row.createEl("small", { text: "仅标题或摘要" });
          if (source.pdf) link(row, "PDF", source.pdf);
          if (source.ocr) row.createEl("small", { text: "OCR，需核对" });
          if (!source.pages?.length)
            row.createEl("small", { text: "未取得正文" });
          if (source.truncated) row.createEl("small", { text: "仅前十页" });
          if (source.excerpts?.length) {
            const proof = section(
              pending,
              "查看来源 " + (i + 1) + " 的相关摘录",
            );
            for (const part of source.excerpts) {
              if (part.page && source.pdf)
                link(
                  proof,
                  part.method + " · PDF 第 " + part.page + " 页",
                  source.pdf + "#page=" + part.page,
                );
              else proof.createEl("small", { text: part.method });
              proof.createEl("blockquote", { text: part.quote });
            }
          }
        });
      }
      if (reply.todo) {
        const card = this.bubble("待办草稿 · " + reply.todo.title);
        const getRow = async () =>
          ((await this.p.call("feed")) as Row[]).find(
            (r) => r.id === reply.todo.id,
          );
        const row = await getRow();
        if (row && row.title === reply.todo.title) {
          const previewDate = taskDate(row);
          card.createDiv({
            text: "日期 · " + (previewDate || "未定，可在待办页修改"),
          });
          button(
            card,
            "确认创建待办",
            async () => {
              const current = await getRow();
              if (
                !current ||
                current.title !== reply.todo.title ||
                taskDate(current) !== previewDate
              ) {
                card.setText("通知已更新，请重新确认。");
                return;
              }
              await this.p.createTask(current);
              card.setText("已保存 · " + current.title);
            },
            true,
          );
          button(card, "取消", () => card.setText("已取消"));
        } else card.setText("该通知当前不可用，请重新检索。");
      }
      this.guidance = false;
      if (!reply.proposal && !reply.todo && reply.answer && this.history) {
        if (
          /笔记|存到输出|写入输出/.test(q) &&
          !reply.answer.includes("未能读取") &&
          !reply.answer.includes("没有取得足够")
        )
          this.offerNote(reply, q);
        else button(pending, "存为笔记", () => this.offerNote(reply, q));
      }
      if (!summarizePreferences)
        this.turns = [
          ...this.turns,
          { question: q, answer: reply.answer.slice(0, 1800) },
        ].slice(-3);
      if (reply.proposal) {
        const { labels, changes, revision } = reply.proposal;
        const preview = this.bubble("待确认 · 个人画像\n" + labels.join("\n"));
        const confirm = button(
          preview,
          "确认修改",
          async () => {
            cancel.disabled = true;
            const saved = await this.p.call("profile", {
              change: changes,
              revision,
            });
            preview.setText(
              saved.error || "已更新个人画像，已按新偏好重新匹配通知",
            );
            if (!saved.error) {
              await this.p.repaint();
              button(preview, "按新偏好 AI 重选", () => this.requestReview());
            }
          },
          true,
        );
        const cancel = button(preview, "取消", () => {
          confirm.disabled = true;
          preview.setText("已取消修改");
        });
      }
    } catch {
      pending.setText("请求未完成，请检查后端路径或在设置中测试密钥。");
    }
  }
}
