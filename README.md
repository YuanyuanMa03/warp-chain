# warp-chain 🪐 → 🌐

**用免费的 Cloudflare WARP 作为 Google AI 的干净出口，根治 "IP 送中"。**

修复以下报错（Gemini CLI / Google Antigravity / AI Studio 等）：

```
FAILED_PRECONDITION (code 400): User location is not supported for the API use.
PERMISSION_DENIED (code 403): Your location is not eligible for this service at this time. Detected location: CN.
```

---

## 问题是什么？

Google 判定用户地区用的不是 IP 的公开注册地，而是它**内部动态维护的 GeoIP 库**。
共享机场的热门节点上只要挂着大量国内用户的手机（开 GPS / Wi-Fi 定位 + Google 位置服务），
Google 的算法就会学习到"这个美国 IP 的设备实际都在中国大陆"，然后把它**整段标记成 CN**。

实测同一个出口 IP 的判定对比（来自真实案例，用 `scripts/google_geo_check.py` 复现）：

| 视角 | 判定 |
|---|---|
| Cloudflare / ip-api（公开 GeoIP 库） | 🇺🇸 US（美国加州） |
| **Google（内部 GeoIP 库）** | 🇨🇳 **CN（已送中）** |

因为判定发生在 Google 服务端，**任何本地手段都无效**：改时区、改语言、关定位、
伪造 `X-Forwarded-For`、修改客户端二进制……统统没用。唯一出路是**换一个
Google 眼里干净的出口 IP**。这正是 warp-chain 做的事。

## 方案架构

```
Google AI 域名 (googleapis.com / gemini / antigravity ...)
        │
        ▼
┌──────────────────────┐   分流规则（仅 Google AI 域名走这条链）
│  🌐 Google-AI-出口    │ ← select 组，默认 🪐 WARP-Chain，可手动切换
└──────────────────────┘
        │
        ▼
┌──────────────────────┐   WireGuard 隧道，dialer-proxy 指向你的机场
│  🪐 WARP-Chain       │   （握手 UDP 经机场节点转发，WARP 被墙也不影响）
└──────────────────────┘
        │
        ▼
   你的机场节点（任选，负责高速线路，Google 看不到它）
        │
        ▼
   Cloudflare WARP 干净出口 → Google ✅

其余流量（网页 / YouTube / 下载）照常走原机场，完全不受影响。
```

WARP 出口是 Cloudflare 的边缘节点，**不与"开定位的手机"共享**，因此不会像
机场共享节点那样被送中。WARP 账号免费，本项目附带一键注册脚本。

## 快速开始（FlClash 为例）

**第 1 步：注册免费 WARP 账号**（无需邮箱，全自动，密钥只存本地）

```bash
python3 scripts/warp_register.py -o warp_keys.local.yaml
# 直连注册失败时走代理：加 --proxy http://127.0.0.1:7890
```

**第 2 步：配置 FlClash 覆写**

1. 把 `warp_keys.local.yaml` 里的 5 个值（`private-key` / `ip` / `ipv6` /
   `public-key` / `reserved`）填进 `overrides/flclash_override.js` 顶部的 `WARP` 常量
2. FlClash → **工具** → **覆写** → 新建（JavaScript）→ 粘贴该文件 → 启用
3. 重新载入配置

**第 3 步：验证**

```bash
python3 scripts/google_geo_check.py            # 应显示 Google 判定不再是 CN
```

然后彻底重启 Antigravity / Gemini CLI（清空旧的地区判定缓存），即可正常使用。

> 非 FlClash 用户（Clash Verge / mihomo 直配）：参考
> [`overrides/mihomo_snippet.yaml`](overrides/mihomo_snippet.yaml)，把对应段落合并进你的配置。

## 送中检测器

```bash
# 检测当前代理出口
python3 scripts/google_geo_check.py --proxy http://127.0.0.1:7890

# 批量检测某个组的所有节点（需先在 FlClash 里开启"外部控制器"）
python3 scripts/google_geo_check.py --api http://127.0.0.1:9090 --group "节点选择"

# 启用本项目的覆写后，省略组名会自动找到 "🌐 Google-AI-出口" 组，
# 一次性测出 WARP 链 + 所有节点各自的 Google 判定
python3 scripts/google_geo_check.py --api http://127.0.0.1:9090
```

批量模式会逐个切换节点、测完自动恢复原节点，并输出报告
（`❌ 已送中` / `✅ 可用` / `⚠️ 未经验证`）。无需第三方依赖。

三秒自测命令（不用本项目也可以用）：

```bash
curl -s -A "Mozilla/5.0" https://policies.google.com/terms | grep -oE 'Country version:</a> [^<]+'
# 输出 "China" = 已送中；输出 "United States" 等 = 干净
```

## 前提与注意事项

- **机场节点需支持 UDP 转发**（WireGuard 握手是 UDP，经 `dialer-proxy` 由前置节点转发）。绝大多数机场支持；若握手失败，换一个前置节点或把 `WARP.port` 改成 `500` / `1701` / `4500`
- **WARP 被墙不影响**：WireGuard 握手发生在你的机场节点上（远端解析 `engage.cloudflareclient.com`），本机是否可达无关紧要
- **账号地区也要对**：Google 账号关联地区需为支持地区（可在
  [policies.google.com/country-association-form](https://policies.google.com/country-association-form) 查看/更改）。
  本项目解决的是"出口 IP 被判定 CN"的问题
- YouTube / 大带宽流量**不会**走 WARP 链（默认规则只覆盖 Google AI/API 域名），不浪费 VPS/WARP 速率
- 隐私：注册脚本仅调用 Cloudflare 客户端公开 API（复刻 [wgcf](https://github.com/ViRb3/wgcf) 流程），
  密钥只写入本地文件（已 gitignore），无任何遥测

## 目录结构

```
scripts/
  warp_register.py      # 一键注册免费 WARP 账号 → 生成 mihomo 出站配置段
  google_geo_check.py   # "IP 送中"检测器（单出口 / 批量遍历代理组）
overrides/
  flclash_override.js   # FlClash 覆写脚本（注入 WARP 链 + 分流规则，幂等）
  mihomo_snippet.yaml   # 通用 mihomo/Clash 配置片段（手动合并用）
```

## FAQ

**Q: 为什么不用独享 VPS？**
A: 也可以，而且更稳（买台美/日 VPS 当落地）。WARP 方案的优势是**免费**且不需要
维护服务器。两者可以共存：把 WARP 出站换成 VPS 上的任意协议即可，分流规则不变。

**Q: WARP 的 IP 会被 Google 送中吗？**
A: 理论上极难。Cloudflare 出口 IP 由海量正常用户共享（包括大量海外真实设备），
Google 的 GeoIP 算法没有理由把它们整体判到中国。个别 WARP IP 触发人机验证时，
重启/重连（换出口 IP）即可。

**Q: 修改后还是报 400？**
A: 依次检查：① `google_geo_check.py` 确认 Google 判定已非 CN；② 账号关联地区；
③ 彻底退出并重启 Antigravity/CLI（旧连接与地区判定缓存在进程内）。

**Q: 支持 Gemini API Key 吗？**
A: 支持。`generativelanguage.googleapis.com` 命中 `googleapis.com` 分流规则，
Key 调用同样受益于干净出口。

## 适用范围与声明

本项目只做两件事：网络分流配置生成 + 出口地区检测。仅供个人正常访问
Google 服务的网络环境配置用途，请遵守相关服务条款与当地法规。

## 致谢

- [wgcf](https://github.com/ViRb3/wgcf) — WARP 账号注册流程的先行者
- [mihomo](https://github.com/MetaCubeX/mihomo) — `dialer-proxy` 链式代理与 WireGuard 出站
- 所有在 [Antigravity 论坛](https://discuss.ai.google.dev) 报告 "Detected location: CN" 的用户

## License

[MIT](LICENSE)
