"""
配置加载：金蝶云星辰 jdy 开放网关 · 沙箱/生产
所有敏感值从环境变量 / .env 读取，勿硬编码提交。

凭据分两层（见 signer.py 注释）：
  ISV 层：JDY_CLIENT_ID / JDY_CLIENT_SECRET   （开放平台「应用ID / 应用Secret」）
  租户层：JDY_APP_KEY   / JDY_APP_SECRET      （由 push_app_authorize 按第三方实例ID换取）
"""
from __future__ import annotations
import os
from dataclasses import dataclass

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:  # dotenv 可选
    pass


def _env_bool(name: str, default: str) -> bool:
    """解析布尔环境变量，容忍 .env 里 `KEY=true   # 注释` 这类写法。"""
    raw = os.getenv(name, default).split("#")[0].strip().strip('"').strip("'")
    return raw.lower() in ("1", "true", "yes", "on")


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default).split("#")[0].strip().strip('"').strip("'")


@dataclass
class StarConfig:
    # 环境：sandbox / prod
    # 注意：金蝶云星辰沙箱与生产**同一个网关域名**，靠凭据区分账套，
    # 所以两者 base_url 相同是正常的，env 只作为审计标记。
    env: str = _env("JDY_ENV", "sandbox")
    base_url_prod: str = _env("JDY_BASE_PROD", "https://api.kingdee.com")
    base_url_sandbox: str = _env("JDY_BASE_SANDBOX", "https://api.kingdee.com")

    # jdy 业务接口前缀，真实路径形如 /jdy/v2/{module}/{object}
    api_prefix: str = _env("JDY_API_PREFIX", "/jdy/v2")

    # IDC 路由域名 → X-GW-Router-Addr 头。官方文档 370 个接口全部标注必填，
    # 取值为换 appKey 时返回报文里的 domain 字段（如 https://tf.jdy.com）。
    # 少了这个头，部分模块（实测 ebx 报销）会直接 404。
    router_addr: str = _env("JDY_ROUTER_ADDR", "https://tf.jdy.com")

    # ---- ISV 应用凭据（开放平台「应用ID / 应用Secret」）----
    # 用于 X-Api-ClientID 头与 X-Api-Signature 的 HMAC 密钥
    client_id: str = _env("JDY_CLIENT_ID")
    client_secret: str = _env("JDY_CLIENT_SECRET")

    # ---- 租户（账套）授权 ----
    # 第三方实例ID：调 push_app_authorize 换 app_key/app_secret 用
    outer_instance_id: str = _env("JDY_OUTER_INSTANCE_ID")
    # 若已在开放平台直接拿到，可跳过 push_app_authorize 直接注入
    app_key: str = _env("JDY_APP_KEY")
    app_secret: str = _env("JDY_APP_SECRET")

    # 已换到的 app-token（可选预置，省一次换取；有效期约 2 小时）
    app_token: str = _env("JDY_APP_TOKEN")

    # ---- 安全开关 ----
    # 一期只读 + 报销单受控写入；置 True 时禁止一切写操作
    readonly: bool = _env_bool("JDY_READONLY", "false")
    # 允许受控写入的报销单端点
    allow_fill_reimbursement: bool = _env_bool("JDY_ALLOW_FILL", "true")

    @property
    def base_url(self) -> str:
        return self.base_url_sandbox if self.env == "sandbox" else self.base_url_prod

    def missing(self) -> list[str]:
        """返回缺失的必填凭据名，供连通性测试提前报错。"""
        need = {
            "JDY_CLIENT_ID": self.client_id,
            "JDY_CLIENT_SECRET": self.client_secret,
        }
        miss = [k for k, v in need.items() if not v]
        if not self.app_token and not (self.app_key and self.app_secret):
            if not self.outer_instance_id:
                miss.append("JDY_OUTER_INSTANCE_ID（或直接给 JDY_APP_KEY/JDY_APP_SECRET）")
        return miss


CONFIG = StarConfig()
