#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""warp_register.py — 注册免费 Cloudflare WARP 账号，生成 mihomo/FlClash 可用的
WireGuard 出站配置段（warp-chain 项目组件）。

用法:
    python3 scripts/warp_register.py                        # 生成 warp_keys.yaml + warp_keys.ini
    python3 scripts/warp_register.py -o my_warp.yaml       # 指定 YAML 输出文件
    python3 scripts/warp_register.py --proxy http://127.0.0.1:7890   # 经代理注册（直连失败时）
    python3 scripts/warp_register.py --ini wg0.conf         # 额外输出 wg-quick 配置

依赖: Python 3.6+（仅标准库）+ openssl 命令行（生成 X25519 密钥对）。

原理: 复刻 wgcf (https://github.com/ViRb3/wgcf) 的注册流程，调用 Cloudflare
客户端公开 API 创建一个免费 WARP 设备，取回 WireGuard 接入参数。全程本地运行，
密钥不出本机，无任何遥测。
"""

import argparse
import base64
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

API_BASE = "https://api.cloudflareclient.com"
# Cloudflare 官方客户端历史使用过的 API 版本路径（会随版本变动，按序尝试）
API_VERSIONS = ["v0a2158", "v0a2321", "v0a1183", "v0a400", "v0a869"]
TOS_DATE = "2016-11-04T01:40:54.065Z"
ENDPOINT_V4 = "engage.cloudflareclient.com:2408"
CLIENT_HEADERS = {
    "Content-Type": "application/json",
    "CF-Client-Version": "a15.1",
    "User-Agent": "okhttp/3.12.1",
    "Accept": "*/*",
    "Connection": "Keep-Alive",
}


def gen_x25519_keypair():
    """用 openssl CLI 生成 X25519 密钥对，返回 (private_key_b64, public_key_b64)。"""
    try:
        pem_priv = subprocess.run(
            ["openssl", "genpkey", "-algorithm", "X25519"],
            capture_output=True, check=True, timeout=15,
        ).stdout
        pem_pub = subprocess.run(
            ["openssl", "pkey", "-pubout"],
            input=pem_priv, capture_output=True, check=True, timeout=15,
        ).stdout
    except FileNotFoundError:
        sys.exit("[!] 未找到 openssl 命令，请安装 openssl 后重试")
    except subprocess.CalledProcessError as e:
        sys.exit("[!] openssl 生成 X25519 密钥失败: %s" % e.stderr)

    def pem_to_raw_b64(pem):
        body = b"".join(
            line for line in pem.splitlines()
            if not line.startswith(b"-----")
        )
        der = base64.b64decode(body)
        return base64.b64encode(der[-32:]).decode()  # X25519 原始密钥位于 DER 尾部 32 字节

    return pem_to_raw_b64(pem_priv), pem_to_raw_b64(pem_pub)


def http_json(method, url, body=None, token=None, proxy=None, timeout=20):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    for k, v in CLIENT_HEADERS.items():
        req.add_header(k, v)
    if token:
        req.add_header("Authorization", "Bearer " + token)
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    opener = urllib.request.build_opener(*handlers)
    with opener.open(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def register(pub_b64, proxy=None):
    """调用注册接口创建 WARP 设备，返回 (api_version, 响应 JSON)。"""
    body = {
        "install_id": "",
        "fcm_token": "",
        "tos": TOS_DATE,
        "key": pub_b64,
        "model": "PC",
        "serial_number": "",
        "locale": "en_US",
    }
    errors = []
    for ver in API_VERSIONS:
        url = "%s/%s/reg" % (API_BASE, ver)
        try:
            return ver, http_json("POST", url, body, proxy=proxy)
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="ignore")[:200]
            errors.append("POST %s -> HTTP %s %s" % (url, e.code, detail))
            if e.code == 404:  # 版本路径不对，换下一个
                continue
            raise RuntimeError("注册失败: " + errors[-1])
        except Exception as e:  # 网络问题，换下一个路径重试
            errors.append("POST %s -> %s" % (url, e))
    raise RuntimeError(
        "所有 API 版本路径均注册失败:\n  " + "\n  ".join(errors) +
        "\n[!] 请检查网络；若在国内直连失败，请加 --proxy http://127.0.0.1:7890"
    )


def activate(ver, reg_id, token, proxy=None):
    """激活账号（wgcf 同款流程），返回账号 JSON。"""
    url = "%s/%s/reg/%s/account" % (API_BASE, ver, reg_id)
    return http_json("POST", url, {"referrer": ""}, token=token, proxy=proxy)


def extract_params(data):
    """从注册响应中提取 WireGuard 接入参数（兼容 2026 新旧两种 schema）。"""
    cfg = data.get("config", data) or {}
    addrs = (cfg.get("interface") or {}).get("addresses") or {}
    if isinstance(addrs, list):  # 旧版: [{"v4": ...,"v6": ...}, ...]
        v4 = next((a.get("v4") for a in addrs if isinstance(a, dict) and a.get("v4")), None)
        v6 = next((a.get("v6") for a in addrs if isinstance(a, dict) and a.get("v6")), None)
    else:  # 2026 新版: {"v4": ..., "v6": ...}
        v4, v6 = addrs.get("v4"), addrs.get("v6")
    peers = cfg.get("peers") or []
    peer = peers[0] if peers else {}
    endpoint = ((peer.get("endpoint") or {}).get("host")
                or (peer.get("endpoint") or {}).get("v4")
                or ENDPOINT_V4)
    # 新版 v4 字段端口为 0（如 162.159.192.10:0），需要回退到 host 的端口
    if endpoint.endswith(":0"):
        endpoint = endpoint.rsplit(":", 1)[0] + ":2408"
    client_id = cfg.get("client_id") or data.get("client_id")
    return {
        "reg_id": data.get("id"),
        "token": data.get("token"),
        "v4": v4,
        "v6": v6,
        "peer_pub": peer.get("public_key"),
        "endpoint": endpoint,
        "client_id": client_id,
    }


MIHOMO_TEMPLATE = """\
# ========== mihomo / FlClash WireGuard 出站（warp-chain 生成）==========
# 粘贴到 overrides/flclash_override.js 顶部的 WARP 常量，或合并进配置的 proxies 段
- name: "{name}"
  type: wireguard
  server: {server_host}
  port: {server_port}
  ip: {v4}
  ipv6: {v6}
  private-key: "{private_key}"
  public-key: "{peer_pub}"
  reserved: "{client_id}"      # WARP client_id（mihomo 支持 base64 字符串）
  udp: true
  mtu: 1280
  dialer-proxy: "节点选择"       # ★ 改成你的机场主选择组名（前置出口）
"""

INI_TEMPLATE = """\
# wg-quick 配置（warp-chain 生成，供非 Clash 生态使用）
[Interface]
PrivateKey = {private_key}
Address = {v4}/32, {v6}/128
DNS = 1.1.1.1, 8.8.8.8
MTU = 1280

[Peer]
PublicKey = {peer_pub}
AllowedIPs = 0.0.0.0/0, ::/0
Endpoint = {endpoint}
"""


def main():
    ap = argparse.ArgumentParser(description="注册免费 Cloudflare WARP 账号并生成 mihomo 出站配置")
    ap.add_argument("-o", "--out", default="warp_keys.yaml", help="mihomo YAML 输出文件 (默认 warp_keys.yaml)")
    ap.add_argument("--ini", default="warp_keys.ini", help="wg-quick INI 输出文件 (默认 warp_keys.ini)")
    ap.add_argument("--proxy", help="注册时使用的 HTTP 代理，如 http://127.0.0.1:7890")
    ap.add_argument("--name", default="🪐 WARP-Chain", help="mihomo 中该出站的显示名")
    args = ap.parse_args()

    print("[*] 生成 X25519 密钥对 ...")
    priv_b64, pub_b64 = gen_x25519_keypair()

    print("[*] 注册 WARP 设备（Cloudflare 客户端公开 API）...")
    ver, data = register(pub_b64, proxy=args.proxy)
    p = extract_params(data)
    if not (p["v4"] and p["peer_pub"]):
        sys.exit("[!] 响应缺少关键字段，请把以下 JSON 提交 issue:\n" + json.dumps(data, ensure_ascii=False)[:2000])

    # 2026 版 API 注册响应已直接附带账号（account/license 字段），无需二次激活
    if data.get("account", {}).get("id"):
        print("[✓] 账号已附带创建 (account_type=%s)" % data["account"].get("account_type", "?"))
    else:
        print("[*] 激活账号 ...")
        try:
            activate(ver, p["reg_id"], p["token"], proxy=args.proxy)
        except Exception as e:
            print("[!] 激活步骤失败（不影响基本使用）: %s" % e)

    server_host, server_port = p["endpoint"].rsplit(":", 1)
    tpl_vars = dict(
        name=args.name, private_key=priv_b64, peer_pub=p["peer_pub"],
        v4=p["v4"], v6=p["v6"], client_id=p["client_id"] or "",
        server_host=server_host, server_port=server_port, endpoint=p["endpoint"],
    )

    with open(args.out, "w", encoding="utf-8") as f:
        f.write(MIHOMO_TEMPLATE.format(**tpl_vars))
    with open(args.ini, "w", encoding="utf-8") as f:
        f.write(INI_TEMPLATE.format(**tpl_vars))

    print()
    print("=" * 62)
    print("[✓] WARP 注册成功！已写入:")
    print("    - %s   (mihomo/FlClash 用，已自动 gitignore)" % args.out)
    print("    - %s          (wg-quick 用)" % args.ini)
    print("=" * 62)
    print("[i] 下一步:")
    print("    1. 打开 %s" % args.out)
    print("    2. 把 private-key / ipv4(ip) / ipv6 / public-key / reserved")
    print("       五个值填入 overrides/flclash_override.js 顶部的 WARP 常量")
    print("    3. dialer-proxy 改成你机场的主选择组名（或保持 auto 由覆写自动识别）")
    print("[!] 密钥等同账号凭证，只保存在本地，请勿提交到任何仓库")


if __name__ == "__main__":
    main()
