"""每个请求的模型配置，空队列不导入 SDK。"""
from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field
import re
from urllib.parse import urlsplit


@dataclass(frozen=True)
class ModelSettings:
    url: str = "https://api.deepseek.com"
    model: str = "deepseek-flash"
    key: str | None = field(default=None, repr=False)

    @property
    def native(self):
        return self.url == "https://api.deepseek.com"

    @property
    def options(self):
        return {"extra_body": {"thinking": {"type": "disabled"}}} if self.native else {}

    def transport_options(self):
        # 只为 HTTPS 模型请求选择已配置的 HTTPS 代理，不初始化无关 SOCKS 传输。
        from urllib.request import getproxies, proxy_bypass
        proxies = getproxies()
        if (proxies.get("all", "").startswith("socks") and
                proxies.get("https", "").startswith(("http://", "https://"))):
            if proxy_bypass(urlsplit(self.url).hostname):
                return {"trust_env": False}
            return {"proxy": proxies["https"]}
        return {}

    @classmethod
    def parse(cls, raw, key):
        if raw is None:
            return cls(key=key)
        url = raw["url"].rstrip("/")
        name = raw["model"]
        parts = urlsplit(url)
        if (not url.startswith("https://") or "?" in url or "#" in url
                or not parts.hostname or parts.username is not None or parts.port not in (None,443)
                or not re.fullmatch(r"https://[a-z0-9.-]+(?::443)?(?:/[\w./-]*)?", url)
                or ".." in url
                or not re.fullmatch(r"[\w./:+-]{1,128}", name)):
            raise ValueError("模型地址或名称格式错误")
        return cls(url, name, key)


settings = ContextVar("model_settings", default=ModelSettings())
