import { displayAnswer } from "./answer";
export { displayAnswer };
import { backendCommand, portableRoot, suggestedRoot } from "./backend";
export { backendCommand, portableRoot, suggestedRoot };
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

import { createHash, randomBytes } from "node:crypto";
import { existsSync } from "node:fs";
import { win32 } from "node:path";

const TYPE = "seu-pulse";
const modes = ["重要通知", "所有通知", "最近通知"];
const TASK = "seu-pulse-tasks",
  CHAT = "seu-pulse-chat";
const folder = "SEU-Pulse/待办";
type SourceChoice = { id: string; name: string; url: string };
type SearchScope = {
  local: boolean;
  online: boolean;
  internet?: boolean;
  search_url?: string;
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
  storageKey: "",
  modelUrl: "https://api.deepseek.com",
  modelName: "deepseek-flash",
  analysisModel: "",
  reviewModel: "",
  distro: "Ubuntu",
  minutes: 30,
  focus: "",
  blocked: "",
  registered: "",
  model: false,
  allowProfileChanges: false,
  firstOpen: true,
};
export function modelTarget(raw: string, name: string) {
  const url = raw.trim().replace(/\/+$/, "");
  if (!/^https:\/\/[a-z0-9.-]+(?::443)?(?:\/[\w./-]*)?$/.test(url)
      || url.includes("..") || !new URL(url).hostname)
    throw Error("请填写不含凭据和查询参数的 HTTPS API 根地址");
  if (!/^[\w./:+-]{1,128}$/.test(name)) throw Error("请填写有效的模型 ID");
  const id = url === defaults.modelUrl ? "seu-pulse-deepseek"
    : "seu-pulse-model-" + createHash("sha256").update(url).digest("hex").slice(0, 32);
  return { url, model: name, id };
}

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
  body_source?: string;
  detail_warning?: string;
  partial?: boolean;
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
        if (!old.length && this.settings.firstOpen && (this.settings.root || process.platform === "win32")) {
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
  async setChatAccess(patch: Partial<Pick<typeof defaults, "allowProfileChanges" | "scope">>) {
    await this.saveData({ ...this.settings, ...patch });
    Object.assign(this.settings, patch);
    for (const leaf of this.app.workspace.getLeavesOfType(CHAT))
      if (leaf.view instanceof Chat) leaf.view.resetScope();
  }
  async call(op: string, extra: Record<string, unknown> = {}): Promise<any> {
    if (op === "profile" && extra.change && !this.settings.allowProfileChanges)
      throw Error("请先开启允许修改画像");
    return this.request(this.settings, op, extra);
  }
  connecting = false;
  async connect(root: string, distro: string, previous = "") {
    if (this.connecting || this.busy || this.children.size || this.closing)
      throw Error("请等待当前任务结束后再连接");
    this.connecting = true;
    try {
      root = portableRoot(root);
      let storageKey = this.settings.storageKey;
      previous = portableRoot(previous);
      if (previous && (!root || !backendCommand(root, distro).storage || storageKey))
        throw Error("仅首次连接支持迁移的便携版时可导入旧数据。");
      if (root) {
        const target = backendCommand(root, distro);
        if (target.edition) {
          const status = await this.checkBackend(root, distro);
          new Notice(status, 8000);
          if (target.storage) {
            if (!storageKey) {
              const old = this.settings.root;
              if (!previous && [old, root].some(path => /^[A-Za-z]:[\\/]/.test(path) &&
                  existsSync(win32.join(path, "data", "runtime", "seu-pulse.db"))))
                throw Error("检测到旧数据库，请在设置中填写旧版目录后再应用，避免误用空库。");
              storageKey = randomBytes(16).toString("hex");
              const result = await this.request({ ...this.settings, root, distro, storageKey },
                "prepareStorage", { previous });
              if (!result?.prepared) throw Error("数据目录初始化失败，请保留旧目录并检查版本。");
              if (previous) new Notice("已复制 " + result.notices + " 条通知，旧目录保留。");
            }
            await this.request({ ...this.settings, root, distro, storageKey }, "feed", {});
          }
        }
      }
      if (this.closing || this.busy || this.children.size) throw Error("任务状态已变化，请重试");
      await this.saveData({ ...this.settings, root, distro, storageKey });
      this.settings.storageKey = storageKey;
      this.settings.root = root;
      this.settings.distro = distro;
      await this.repaint();
      if (root) {
        new Notice("后端已连接，正在同步校园通知");
        await this.sync();
      }
    } finally {
      this.connecting = false;
    }
  }
  async checkBackend(root: string, distro: string) {
    const { edition } = backendCommand(root, distro);
    const result = await this.request({ ...this.settings, root, distro }, "health", {});
    if (!["ready", "absent", "broken"].includes(result?.ocr))
      throw Error("无法确认 OCR 组件状态，请核对后端版本及文件完整性");
    if (result?.protocol !== 1 || !/^\d+\.\d+\.\d+$/.test(result.python))
      throw Error("后端不支持环境检查，请核对插件和后端版本");
    const missing = [
      !result.ai && "AI",
      !result.pdf && "PDF",
      !result.office && "Office",
      (result.ocr === "broken" || (edition === "full" && result.ocr !== "ready")) && "OCR",
    ].filter(Boolean);
    if (missing.length) throw Error("组件加载失败，请检查 " + missing.join("、"));
    return "Python " + result.python + " · AI、PDF、Office 可加载 · " +
      (result.ocr === "ready" ? "OCR 可加载" : "未安装扫描件 OCR");
  }
  private async request(s: typeof defaults, op: string, extra: Record<string, unknown>): Promise<any> {
    if (this.closing && !extra.closing) throw Error("插件正在关闭");
    const { command, args, cwd, storage } = backendCommand(s.root, s.distro);
    if (storage && op !== "health" && !s.storageKey)
      throw Error("请在设置中重新应用后端目录，完成数据初始化。");
    const target = ["chat", "next", "review"].includes(op)
      ? modelTarget(s.modelUrl, (op === "next" ? s.analysisModel : op === "review" ? s.reviewModel : "") || s.modelName)
      : undefined;
    const apiKey = target ? this.app?.secretStorage?.getSecret(target.id) || undefined : undefined;
    const custom = target && (target.url !== defaults.modelUrl || target.model !== defaults.modelName);
    if (target && target.url !== defaults.modelUrl && !apiKey)
      throw Error("当前模型服务尚未配置密钥，请到设置中保存");
    // 仅调用模型的请求需要后端环境密钥。显式密钥仍仅通过 stdin 传递。
    const env = { ...process.env };
    if (apiKey || !["chat", "next", "review"].includes(op)) {
      for (const key of Object.keys(env))
        if (key.toUpperCase() === "DEEPSEEK_API_KEY") delete env[key];
    }
    const proc = spawn(command, args, {
      env,
      cwd,
      windowsHide: true,
      shell: false,
      stdio: ["pipe", "pipe", "ignore"],
    });
    this.children.add(proc);
    return new Promise((resolve, reject) => {
      let out = "";
      const timeout = window.setTimeout(
        () => {
          proc.stdin?.destroy();
          proc.kill();
        },
        op === "health" ? 30000 : extra.closing ? 7500 : op === "collect" ? 545000 : 200000,
      );
      proc.stdout?.setEncoding("utf8").on("data", (chunk) => (out += chunk));
      proc.on("error", () =>
        reject(
          Error("无法启动后端。便携版请选择含 seu-pulse.json 的文件夹，源码版请检查 .venv 或 WSL 配置"),
        ),
      );
      proc.on("close", (code) => {
        window.clearTimeout(timeout);
        this.children.delete(proc);
        try {
          if (code === 124)
            return reject(Error("后端运行超时，请检查网站或模型连接"));
          if (code !== 0) throw Error();
          resolve(JSON.parse(out));
        } catch {
          reject(Error("后端失败或超时，请检查项目路径、环境和运行记录"));
        }
      });
      proc.stdin?.on("error", () => {});
      proc.stdin?.write(
        JSON.stringify(op === "health" ? { op, watch: true } : {
          op,
          watch: true,
          focus: words(s.focus),
          blocked: words(s.blocked),
          registered: words(s.registered),
          ...extra,
          ...(storage ? { storageKey: s.storageKey } : {}),
          ...(["chat", "feed", "alerts", "review"].includes(op)
            ? {
                scope:
                  op === "chat" && extra.discoverOnce === true
                    ? { ...s.scope, discover: true }
                    : s.scope,
              }
            : {}),
          ...(custom ? { modelConfig: { url: target.url, model: target.model }, modelKey: apiKey } : { apiKey }),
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
      text: "仅影响校园助手。校园模式下校外链接需单次授权或加入下方入口。开放模式允许自动跟进跨站 HTTPS 页面和附件，所读内容会发给模型服务。日常通知采集不变。",
    });
    if (!s.online) {
      el.createEl("p", { text: "已保留旧版禁止联网的设置。请选择模式并保存后恢复联网。" });
    }
    new Setting(el).setName("联网模式").addDropdown(t => {
      if (!s.online) t.addOption("legacy", "请选择模式");
      t.addOption("campus", "校园模式").addOption("internet", "开放互联网模式")
        .setValue(!s.online ? "legacy" : s.internet ? "internet" : "campus")
        .onChange(v => {
          s.online = v !== "legacy";
          if (v === "internet") s.internet = true;
          else delete s.internet;
          this.draw();
        });
    });
    if (s.internet && s.online)
      new Setting(el).setName("通用搜索 · SearXNG（可选）")
        .setDesc("使用可信的 HTTPS 服务，需支持 JSON。搜索词会发给该服务或学术索引 Crossref。留空仍可阅读网址、跟进跨站链接和检索论文。")
        .addText(t => t.setPlaceholder("https://…/search").setValue(s.search_url || "")
          .onChange(v => { s.search_url = v.trim(); }));
    for (const [key, label] of [
      ["local", "本地通知库"],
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
      text: s.internet
        ? "以下网址作为常用入口。开放模式还会跟进公开 HTTPS 跨站链接。每行一个网址。"
        : "允许读取下列入口及其同站同协议链接。支持网页、文本、PDF、DOCX、XLSX、PPTX，不发送登录凭据。每行一个网址。临时查询可直接把链接发给助手，无需永久授权。",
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
        if (!s.search_url) delete s.search_url;
        else if (!/^https:\/\/[a-z0-9.-]+(?:\/[\w./-]*)?$/i.test(s.search_url))
          throw Error("搜索地址需为无参数的 HTTPS 地址");
        await this.refresh(s);
        await this.pulse.setChatAccess({ scope: s });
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
    let root = s.root, distro = s.distro, previous = "";
    if (process.platform === "win32" && !s.storageKey)
      new Setting(el).setName("从旧版导入（首次可选）")
        .setDesc("新用户留空。升级前先停止旧版采集并备份，填写含 data 的旧后端文件夹。应用时复制通知、画像和推荐，不复制密钥、日志和附件缓存。")
        .addText(t => t.setPlaceholder("旧版文件夹路径").onChange(v => { previous = v.trim(); }));
    new Setting(el)
      .setName("后端目录")
      .setDesc("请选择可信目录。Windows 请粘贴含 seu-pulse.json 的文件夹路径，点击下方“应用并同步”。插件不会安装或更新依赖。")
      .addText((t) => t.setPlaceholder("选择含 seu-pulse.json 的解压目录或源码目录").setValue(root)
        .onChange((v) => { root = v.trim().replace(/^"([^"]+)"$/, "$1"); }));
    if (process.platform === "win32")
      new Setting(el).setName("WSL 发行版（仅 Linux 路径使用）")
        .addText((t) => t.setValue(distro).onChange((v) => { distro = v.trim(); }));
    new Setting(el)
      .setName("本地环境检查")
      .setDesc("会运行指定目录的后端并检查组件导入。不会采集、调用模型或保存路径。请点击下方“应用并同步”保存。旧版后端可能不支持检查。")
      .addButton((b) => b.setButtonText("检查环境").onClick(async () => {
        b.setDisabled(true);
        try {
          new Notice(await p.checkBackend(root, distro), 10000);
        } catch (e) {
          new Notice(String(e), 10000);
        } finally {
          b.setDisabled(false);
        }
      }));
    new Setting(el)
      .setName("校园助手检索范围")
      .setDesc("选择本地通知、官网、历史快照及允许查阅的栏目")
      .addButton((b) =>
        b.setButtonText("管理范围").onClick(() => new ScopeModal(p).open()),
      );
    const store = p.app.secretStorage;
    let address = s.modelUrl, model = s.modelName, analysis = s.analysisModel, review = s.reviewModel;
    new Setting(el).setName("模型服务").setDesc("默认 DeepSeek。也可使用支持 Chat Completions 和工具调用的兼容服务。切换后，问题、获准材料及已开启的分析任务将发往新地址。")
      .addDropdown(t => t.addOption("deepseek", "DeepSeek").addOption("custom", "自定义兼容接口")
        .setValue(address === defaults.modelUrl ? "deepseek" : "custom")
        .onChange(v => {
          address = v === "deepseek" ? defaults.modelUrl : "";
          model = v === "deepseek" ? defaults.modelName : "";
          urlField.value = address;
          modelField.value = model;
          key.value = "";
          key.placeholder = "请核对服务地址并保存";
        }));
    let urlField: HTMLInputElement, modelField: HTMLInputElement;
    new Setting(el).setName("API 根地址").setDesc("填写可信的 HTTPS 地址，不含 /chat/completions。不同地址分别保存密钥。")
      .addText(t => { urlField = t.inputEl; t.setValue(address).onChange(v => {
        address = v.trim(); key.value = ""; key.placeholder = "已更换地址，请核对密钥";
      }); });
    new Setting(el).setName("默认模型 ID").addText(t => {
      modelField = t.inputEl; t.setValue(model).onChange(v => { model = v.trim(); });
    });
    new Setting(el).setName("通知分析模型").setDesc("同一服务下的模型 ID，留空使用默认模型。")
      .addText(t => t.setValue(analysis).onChange(v => { analysis = v.trim(); }));
    new Setting(el).setName("推荐模型").setDesc("同一服务下的模型 ID，留空使用默认模型。")
      .addText(t => t.setValue(review).onChange(v => { review = v.trim(); }));
    const id = modelTarget(s.modelUrl, s.modelName).id;
    let key: HTMLInputElement;
    const api = new Setting(el)
      .setName("API Key")
      .setDesc(
        "保存到 Obsidian 密钥库，留空保留对应地址已有密钥。仅默认服务可回退到后端环境变量。",
      );
    api
      .addText((t) => {
        key = t.inputEl;
        key.type = "password";
        key.autocomplete = "off";
        key.placeholder = store?.getSecret(id)
          ? "已保存 · 输入可替换"
          : "请输入当前服务密钥";
      })
      .addButton((b) =>
        b.setButtonText("保存模型配置").onClick(async () => {
          if (!store) {
            new Notice("请升级 Obsidian 至 1.11.4 或更高版本");
            return;
          }
          const v = key.value.trim();
          if (v && !/^[!-~]+$/.test(v)) {
            new Notice("请检查密钥格式");
            return;
          }
          try {
            const target = modelTarget(address, model);
            if (analysis) modelTarget(address, analysis);
            if (review) modelTarget(address, review);
            if (target.url !== defaults.modelUrl && !v && !store.getSecret(target.id))
              throw Error("新服务需要单独的 API Key");
            if (v) store.setSecret(target.id, v);
            const patch = { modelUrl: target.url, modelName: model, analysisModel: analysis, reviewModel: review };
            await p.saveData({ ...s, ...patch });
            Object.assign(s, patch);
            for (const leaf of p.app.workspace.getLeavesOfType(CHAT))
              if (leaf.view instanceof Chat) leaf.view.resetScope();
            this.display();
            new Notice("已保存模型配置");
          } catch (e) { new Notice(String(e)); }
        }),
      )
      .addButton(b => b.setButtonText("清除已保存密钥").onClick(() => {
        store?.setSecret(id, "");
        key.value = "";
        key.placeholder = "未保存";
        new Notice("已清除当前已保存服务的密钥");
      }));
    new Setting(el)
      .setName("测试已保存的密钥")
      .setDesc("发送一次模拟工具调用请求，可能计费。不发送画像、历史或通知。")
      .addButton((b) =>
        b.setButtonText("测试连接").onClick(async () => {
          b.setDisabled(true);
          try {
            if (key.value || address !== s.modelUrl || model !== s.modelName) {
              new Notice("请先保存模型配置");
              return;
            }
            const r = await p.call("chat", {
              question: "连接测试",
              connectionTest: true,
              ids: [],
            });
            new Notice(r.error || (r.tools ? "连接和工具调用测试通过" : "未验证工具调用，请检查模型和后端版本"));
          } catch {
            new Notice("无法连接后端，请检查服务地址、密钥和后端目录");
          } finally {
            b.setDisabled(false);
          }
        }),
      );
    new Setting(el)
      .setName("允许修改画像")
      .setDesc("模型可按需读取画像。开启后可以提出修改建议，仍需你确认才会保存。")
      .addToggle((t) =>
        t.setValue(s.allowProfileChanges).onChange((allowProfileChanges) =>
          p.setChatAccess({ allowProfileChanges })),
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
        "向模型服务发送新增官网通知，产生 API 费用。自动分析不会发送用户画像。",
      )
      .addToggle((t) =>
        t.setValue(s.model).onChange(async (v) => {
          s.model = v;
          await p.saveData(s);
        }),
      );
    new Setting(el).addButton((b) =>
      b.setButtonText("应用并同步").onClick(async () => {
        try {
          await p.connect(root, distro, previous);
          this.display();
        } catch (e) {
          new Notice(String(e));
        }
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
    if (!this.p.settings.root && process.platform === "win32") {
      if (this.contentEl.querySelector(".sp-connect")) return;
      const el = this.frame("连接 Windows 后端").createDiv({ cls: "sp-connect" });
      el.createEl("p", { text: "解压一个后端包即可，无需安装 Python。基础版适合日常使用，完整版还支持扫描件识别。" });
      el.createEl("p", { text: "请选择“全部解压”，保留整个文件夹。新版数据保存在本机。旧用户请先到设置填写旧版目录，再连接新版。" });
      el.createEl("p", { text: "在资源管理器中打开含 seu-pulse.json 的文件夹，按 Ctrl+L、Ctrl+C 复制地址，粘贴到下方。" });
      const input = el.createEl("input", { type: "text", placeholder: "粘贴解压后的文件夹路径" });
      input.setAttribute("aria-label", "Windows 后端目录");
      input.value = suggestedRoot();
      el.createEl("p", { text: "请核对目录。连接会运行此目录的程序并访问学校公开网站。只使用自己信任的后端。" });
      const feedback = el.createEl("p", { attr: { role: "status" } });
      button(el, "连接并同步", async () => {
        try {
          const root = portableRoot(input.value);
          if (!/^[A-Za-z]:[\\/]/.test(root)) throw Error("请粘贴本机 Windows 文件夹的完整路径");
          if (!backendCommand(root, "").edition)
            throw Error("未找到 seu-pulse.json。请检查是否还需打开下一层文件夹。源码用户请在设置中配置。");
          feedback.setText("正在检查本地组件…");
          await this.p.connect(root, this.p.settings.distro);
        } catch (e) {
          feedback.setText(e instanceof Error ? e.message : String(e));
        }
      }, true);
      el.createEl("p", { text: "采集和待办可直接使用。需要 AI 时，在设置 → SEU Pulse 保存自己的 模型密钥。" });
      return;
    }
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
          : !rows.length && (this.p.busy || this.p.connecting)
            ? "正在首次同步，请稍候。完成后请查看“所有通知”。"
            : this.mode === 0 && rows.length
              ? "已收录 " + rows.length + " 条通知。先看“所有通知”，也可以在校园助手里告诉我你长期关注什么。"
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
    if (r.detail_warning)
      box.createEl("p", { text: "本次未能更新正文。" + r.detail_warning +
        (r.content ? "。下方为本地已有内容，请以学校原文为准。" : "") });
    if (r.partial)
      box.createEl("p", { text: "仅提取了部分 PDF 文字，请打开附件核对完整内容。" });
    if (r.content)
      prose(
        section(
          box,
          r.status === "missing_content" ? "官网摘要" :
            r.body_source === "pdf" ? "官网内嵌 PDF 摘录" : "官网原文与摘录",
        ),
        r.content,
      );
    else if (!r.detail_warning) box.createEl("p", { text: "暂无可读正文，请查看学校原文。" });
    (r.attachments ?? []).forEach((u, i) => link(box.createEl("p"), "官网附件 " + (i + 1), u));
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
const toolLabels: Record<string, string> = {
  search_internet: "互联网搜索",
  search_academic: "学术检索",
  extract_links: "提取链接",
  read_attachment: "读取附件",
  verify_evidence: "核对原文引句",
  search_web: "自动查找网址",
  search_cache: "搜索历史资料",
  search_notices: "检索本地通知",
  search_official: "检索学校官网",
  read_document: "阅读原文",
  read_webpage: "读取授权网页",
  archive_scan: "历史栏目翻页",
  archive_read: "核对项目原文",
  read_profile: "读取授权画像",
  prepare_todo: "准备待办",
  propose_profile: "准备画像更新",
};
function copyMessage(el: HTMLElement, text: string, question = false) {
  const name = question ? "复制问题" : "复制回答";
  const copy = button(el, name, async () => {
    try {
      await navigator.clipboard.writeText(text);
      new Notice(question ? "已复制问题" : "已复制回答");
    } catch {
      new Notice("剪贴板不可用，请选中文字后按 Ctrl+C");
    }
  });
  copy.className = "sp-copy";
  copy.title = name;
}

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
  editButton?: HTMLButtonElement;
  internetButton?: HTMLButtonElement;
  scopeEpoch = 0;
  get internetEnabled() {
    const { online, internet } = this.p.settings.scope;
    return online && !!internet;
  }
  syncAccess() {
    const edit = this.p.settings.allowProfileChanges;
    this.editButton?.setText("允许修改画像 · " + (edit ? "开" : "关"));
    this.editButton?.setAttribute("aria-pressed", String(edit));
    this.internetButton?.setText("允许访问外网 · " + (this.internetEnabled ? "开" : "关"));
    this.internetButton?.setAttribute("aria-pressed", String(this.internetEnabled));
  }
  resetScope() {
    this.syncAccess();
    this.clearContext("权限、范围或模型已更新，后续提问从新上下文开始。");
  }
  canEdit() {
    if (this.p.settings.allowProfileChanges) return true;
    new Notice("请先在输入框上方开启“允许修改画像”");
    return false;
  }
  clearContext(message?: string) {
    this.scopeEpoch++;
    this.turns = [];
    this.results = [];
    this.previous = [];
    if (this.history) {
      this.history
        .querySelectorAll<HTMLButtonElement>("button:not(.sp-copy)")
        .forEach((b) => (b.disabled = true));
      if (message) this.bubble(message);
    }
  }
  editProfile() {
    const card = this.bubble("写下长期偏好或学籍变更。生成建议会调用模型，确认后才会保存。");
    const field = card.createEl("textarea", {
      placeholder: "例如，以后优先推荐欧洲暑期项目",
      attr: { rows: "3", "aria-label": "画像修改要求" },
    });
    const epoch = this.scopeEpoch;
    button(card, "生成修改建议", async () => {
      const text = field.value.trim();
      if (!text || text.length > 2000) {
        new Notice("请填写 1 至 2000 字的修改要求");
        return;
      }
      if (epoch !== this.scopeEpoch) return;
      card.setText("修改要求 · " + text);
      await this.reply(text, [], "edit");
    }, true);
    button(card, "取消", () => card.setText("已取消编辑"));
    field.focus();
  }
  requestReview() {
    const b = this.bubble(
      "用已确认的画像重选重要通知？将向模型服务发送学籍、目标、兴趣、长期要求、已报名与屏蔽词，以及允许检索的候选通知标题和正文节选。每批最多 16 条，会消耗 API 额度。不会重新提取事项。",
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
  bubble(msg: string, user = false) {
    this.history.querySelector(".sp-welcome")?.remove();
    const b = this.history.createDiv({ cls: user ? "sp-msg sp-me" : "sp-msg" });
    b.createDiv({ text: msg, cls: "sp-message-text" });
    if (user) copyMessage(b, msg, true);
    this.history.scrollTop = this.history.scrollHeight;
    return b;
  }
  actionMenu(actions: HTMLElement, title: string) {
    const menu = section(actions, title);
    const tools = menu.createDiv({ cls: "sp-menu" });
    tools.onclick = () => { menu.open = false; };
    menu.onkeydown = (event) => {
      if (event.key === "Escape") {
        menu.open = false;
        menu.querySelector("summary")?.focus();
      }
    };
    menu.addEventListener("focusout", (event) => {
      if (!menu.contains(event.relatedTarget as Node | null)) menu.open = false;
    });
    return tools;
  }
  async onOpen() {
    const el = this.frame("校园助手");
    const management = el.createDiv({ cls: "sp-actions sp-management" });
    el.addClass("sp-chat");
    this.history = el.createDiv({ cls: "sp-history" });
    this.history.setAttribute("role", "log");
    this.history.setAttribute("aria-label", "校园助手对话");
    const footer = el.createDiv({ cls: "sp-footer" });
    const actions = footer.createDiv({ cls: "sp-actions" });
    button(actions, "检索范围", () => new ScopeModal(this.p).open());
    this.editButton = button(actions, "", () =>
      this.p.setChatAccess({ allowProfileChanges: !this.p.settings.allowProfileChanges }));
    this.editButton.title = "允许生成画像修改建议，确认后才会保存。关闭不影响按需读取。";
    this.internetButton = button(actions, "", () => {
      const scope = { ...this.p.settings.scope, online: true, internet: !this.internetEnabled };
      return this.p.setChatAccess({ scope });
    });
    this.internetButton.title = "开启后允许跨站读取公开 HTTPS 网页和查询论文。关闭后回到校园模式，保留单独授权的网站。";
    this.syncAccess();
    const profile = this.actionMenu(management, "个人画像");
    button(profile, "查看画像", () => this.reply("查看画像"));
    button(profile, "编辑画像", () => this.canEdit() && this.editProfile());
    button(profile, "从最近 3 轮提取偏好", () => {
      if (!this.canEdit()) return;
      if (!this.turns.length) return new Notice("暂无可整理的对话");
      return this.reply("请只从我最近的表述中提炼明确的长期偏好，排除临时查询。", [], "summary");
    });
    const notices = this.actionMenu(management, "通知管理");
    button(notices, "AI 重选重要通知", () => this.requestReview());
    button(notices, "重要通知规则", () => this.reply("重要通知规则"));
    const conversation = this.actionMenu(management, "对话管理");
    button(conversation, "新对话", () => {
      this.clearContext();
      this.history.empty();
      input.value = "";
      welcome();
      input.focus();
    });
    button(conversation, "清空上下文", () => {
      this.clearContext("已清空上下文。上方消息仅供查看，不再用于回答。");
      input.focus();
    });
    const bar = footer.createDiv({ cls: "sp-compose" });
    footer.createEl("small", {
      text: "模型可按需读取画像。问题和所查材料会发送给模型服务。",
    });
    const input = bar.createEl("textarea", {
      placeholder: "问问校园助手…",
      attr: { rows: "2", "aria-label": "输入问题，Enter 发送，Shift + Enter 换行" },
    });
    const welcome = () => {
      const intro = this.history.createDiv({ cls: "sp-welcome" });
      intro.createEl("h2", { text: "今天想了解什么？" });
      if (!this.p.settings.root) {
        intro.createEl("p", { text: "请先在校园通知页连接后端，再到设置 → SEU Pulse 填写 模型密钥。" });
        button(intro, "打开校园通知", () => this.p.show(TYPE));
        return;
      }
      intro.createEl("p", { text: "选一个问题开始，发送前可以修改。" });
      for (const q of ["本周有哪些报名即将截止？", "帮我找数学学院的导师主页", "重要通知规则"]) {
        button(intro, q, () => {
          input.value = q;
          input.focus();
        });
      }
    };
    welcome();
    const send = button(
      bar,
      "发送",
      async () => {
        const q = input.value.trim();
        if (!q) return;
        if (q.length > 2000) {
          new Notice("请将问题缩短至 2000 字以内");
          return;
        }
        input.value = "";
        this.bubble(q, true);
        input.focus();
        send.setText("处理中…");
        try {
          await this.reply(q);
        } catch {
          this.bubble("未能完成请求，请检查本地后端和画像配置。");
        } finally {
          send.setText("发送");
        }
      },
      true,
    );
    send.title = "Enter 发送，Shift + Enter 换行";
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
    profileAction?: "edit" | "summary",
    discoverOnce?: boolean,
  ) {
    const s = this.p.settings;
    if (q.length > 2000) {
      this.bubble("请将问题缩短至 2000 字以内");
      return;
    }
    const epoch = this.scopeEpoch;
    if (!profileAction && q === "重要通知规则") {
      const rules = "重要通知显示尚未处理或发生重要变更的 L0、L1。\n\nL1 · 你确认的高优先级兴趣、关注词、已报名项目及需跟进的结果。\nL2 · 一般兴趣及普通活动。\nL0 · 重要变更或有价值通知临近截止。\nL3 · 静默存档。资格限制、过期、缺正文、重复与屏蔽也会影响结果。\n\n展开通知的“分类与关注原因”可以查看具体依据。确认偏好后可按目标和具体要求重选。最后的截止或活动日期过后会自动退出重要通知。";
      copyMessage(this.bubble(rules), rules);
      return;
    }
    if (!profileAction && q === "查看画像") {
      const profile = await this.p.call("profile"),
        edu = profile.education;
      if (epoch !== this.scopeEpoch) return;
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
        "允许修改画像 · " + (s.allowProfileChanges ? "开启" : "关闭"),
      );
      const profileText = lines.join("\n");
      copyMessage(this.bubble(profileText), profileText);
      return;
    }
    let links: string[];
    try {
      links = profileAction ? [] : pageLinks(q);
    } catch (e) {
      this.bubble(String(e));
      return;
    }
    if (
      !links.length &&
      discoverOnce === undefined &&
      !profileAction &&
      s.scope.online &&
      !s.scope.internet && !s.scope.discover &&
      /查|找|搜|了解|介绍|总结/.test(q) &&
      /导师|教授|老师|主页|教师|网址|官网|计软智/.test(q)
    ) {
      const card = this.bubble(
        "允许本次自动查找网址？可访问学校和全校院系的公开网站。也可在检索范围中长期开启。",
      );
      const proceed = async (allow: boolean) => {
        if (epoch !== this.scopeEpoch) return;
        card.setText(allow ? "已允许本次自动查找" : "仅使用原检索范围");
        await this.reply(q, [], undefined, allow);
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
            (s.scope.internet && new URL(u).protocol === "https:") ||
            s.scope.websites?.includes(u) ||
            (s.scope.discover &&
              new URL(u).protocol === "https:" &&
              new URL(u).hostname.endsWith(".seu.edu.cn")),
        )
      ) {
        const b = this.bubble(
          "本次允许读取以下入口及同站同协议链接，并将公开内容发给模型服务？不会加入定时采集。\n" +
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
        ids: profileAction ? [] : this.results,
        previous: profileAction ? [] : this.previous,
        approvedPages,
        discoverOnce,
        summarizePreferences: profileAction === "summary",
        interview: profileAction === "edit",
        history: profileAction === "summary"
          ? this.turns.map(({ question }) => ({ question }))
          : profileAction ? [] : this.turns,
        shareProfile: !profileAction,
        allowProfileChanges: s.allowProfileChanges,
      });
      if (epoch !== this.scopeEpoch) {
        pending.setText("上下文已变更，旧回复已丢弃。");
        return;
      }
      if (reply.error) {
        pending.setText(reply.error);
        return;
      }
      displayAnswer(pending, reply.answer);
      copyMessage(pending, reply.answer);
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
      if (!profileAction && sources.length) {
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
          for (const entry of source.external_homepages ?? []) {
            const url = entry.url;
            if (typeof url !== "string" || !url.startsWith("https://")) continue;
            const site = pending.createDiv({ cls: "sp-result" });
            link(site, "个人主页 · " + url, url);
            site.createEl("small", { text: "校外链接，来自来源 [" + (i + 1) + "]" });
            button(site, "请助手读取", async () => {
              if (epoch !== this.scopeEpoch) return;
              await this.reply("请读取并介绍这个个人主页 " + url);
            });
          }
          if (source.warning) row.createEl("small", { text: source.warning });
          if (source.ocr) row.createEl("small", { text: "OCR，需核对" });
          if (!source.pages?.length)
            row.createEl("small", { text: "未取得正文" });
          if (source.truncated) row.createEl("small", { text: "仅前十页" });
          if (source.excerpts?.some((part: any) => part.quote?.trim())) {
            const proof = section(
              pending,
              "查看来源 " + (i + 1) + " 的相关摘录",
            );
            for (const part of source.excerpts) {
              if (!part.quote?.trim()) continue;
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
      if (!reply.proposal && !reply.todo && reply.answer && this.history) {
        if (
          /笔记|存到输出|写入输出/.test(q) &&
          !reply.answer.includes("未能读取") &&
          !reply.answer.includes("没有取得足够")
        )
          this.offerNote(reply, q);
        else button(pending, "存为笔记", () => this.offerNote(reply, q));
      }
      if (!profileAction && !reply.proposal && !reply.profileAction)
        this.turns = [
          ...this.turns,
          { question: q, answer: reply.answer.slice(0, 1800) },
        ].slice(-3);
      if (reply.proposal && s.allowProfileChanges) {
        const { labels, changes, revision } = reply.proposal;
        const preview = this.bubble("待确认 · 个人画像\n" + labels.join("\n"));
        const confirm = button(
          preview,
          "确认修改",
          async () => {
            if (epoch !== this.scopeEpoch || !this.canEdit()) return;
            cancel.disabled = true;
            const saved = await this.p.call("profile", {
              allowProfileChanges: true,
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
