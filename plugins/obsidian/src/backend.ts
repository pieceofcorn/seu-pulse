import { existsSync, readFileSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { win32, posix } from "node:path";

export function portableRoot(value: string) {
  return value.trim().replace(/^"([^"]+)"$/, "$1")
    .replace(/[\\/]seu-pulse\.json$/i, "");
}

// 仅建议默认解压位置。用户明确点击连接前不执行程序或保存路径。
export function suggestedRoot(home = homedir()) {
  if (process.platform !== "win32") return "";
  const downloads = win32.join(home, "Downloads");
  const choices = ["lite", "full"].flatMap((edition) => {
    const name = "SEU-Pulse-" + edition;
    return [
      win32.join(downloads, name),
      win32.join(downloads, name + "-win-x64-preview", name),
      win32.join(downloads, name + "-win-x64", name),
    ];
  }).filter((dir) => existsSync(win32.join(dir, "seu-pulse.json")));
  return choices.length === 1 ? choices[0] : "";
}

// Keep each argument separate: no command shell, interpolation, or PATH lookup for Python.
export function backendCommand(
  root: string,
  distro: string,
  platform = process.platform,
) {
  root = root.trim();
  const options = ["-X", "utf8", "-m", "seu_pulse.desktop"];
  if (!root || /[\0\r\n"]/.test(root)) throw Error("请填写后端项目的绝对路径");
  if (platform === "win32" && /^[A-Za-z]:[\\/]/.test(root)) {
    const cwd = win32.normalize(root);
    const marker = win32.join(cwd, "seu-pulse.json");
    if (existsSync(marker)) {
      let info;
      try {
        if (statSync(marker).size > 2048) throw Error();
        info = JSON.parse(readFileSync(marker, "utf8"));
      } catch {
        throw Error("后端标识文件损坏，请重新完整解压");
      }
      if (info?.protocol !== 1 || !["lite", "full"].includes(info.edition))
        throw Error("后端版本不兼容，请使用与插件配套的压缩包");
      const command = win32.join(cwd, "runtime", "python.exe");
      for (const part of [command, win32.join(cwd, "runtime", "python311._pth"),
          win32.join(cwd, "runtime", "app", "seu_pulse", "desktop.py"),
          win32.join(cwd, "config.toml")]) {
        if (!existsSync(part)) throw Error("后端文件不完整，请完整解压后重试");
      }
      return { command, args: ["-I", "-B", ...options], cwd, edition: info.edition as "lite" | "full", storage: info.storage === 1 };
    }
    return {
      command: win32.join(cwd, ".venv", "Scripts", "python.exe"),
      args: options,
      cwd,
    };
  }
  if (!root.startsWith("/") || root.startsWith("//"))
    throw Error("请填写本机盘符路径或 Linux 绝对路径");
  const cwd = posix.normalize(root);
  const python = posix.join(cwd, ".venv", "bin", "python");
  if (platform === "win32") {
    if (!distro.trim() || /^-|[\0\r\n"]/.test(distro.trim()))
      throw Error("请检查 WSL 发行版名称");
    return {
      command: "wsl.exe",
      args: ["-d", distro.trim(), "--cd", cwd, "--exec", python, ...options],
      cwd: undefined,
    };
  }
  return { command: python, args: options, cwd };
}
