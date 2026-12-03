#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""google_geo_check.py — "IP 送中"检测器：检测代理出口在 Google 眼里的地理判定。

Google 判定地区依据的是其内部 GeoIP 库（会参考共享节点上大量设备的真实 GPS
定位信号），而不是 IP 的公开注册地。因此第三方 IP 库显示美国、Google 却判定
CN 的节点，就是俗称"被送中"的节点——访问 Gemini / Antigravity 等服务会报:
    FAILED_PRECONDITION (400): User location is not supported for the API use.
    PERMISSION_DENIED (403): Your location is not eligible ... Detected location: CN.

用法:
    # 1) 单出口检测：检测当前本地代理（FlClash 混合端口）
    python3 scripts/google_geo_check.py --proxy http://127.0.0.1:7890

    # 2) 批量检测：逐个切换 mihomo 代理组内的节点并检测（需开启外部控制器）
    python3 scripts/google_geo_check.py --api http://127.0.0.1:9090 --group "节点选择"
    #    （FlClash: 工具 → 设置里开启"外部控制器"；组名省略时自动寻找 warp-chain 的
    #      "🌐 Google-AI-出口" 组，可一次性测出所有节点 + WARP 链路的判定）

    # 3) 不走代理直连检测
    python3 scripts/google_geo_check.py --direct

说明: 批量模式会临时切换所选组的节点，结束后自动恢复原节点；测试期间访问
Google 的流量会经过被测节点，建议空闲时运行。仅标准库，无第三方依赖。
"""

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request

VERDICT_URL = "https://policies.google.com/terms"
TRACE_URL = "https://www.cloudflare.com/cdn-cgi/trace"
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"

# Google "Country version" 页面返回的国家名 → ISO 代码
COUNTRY_NAME_TO_CODE = {
    "United States": "US", "China": "CN", "Japan": "JP", "Singapore": "SG",
    "United Kingdom": "GB", "Hong Kong": "HK", "Taiwan": "TW", "Macao": "MO",
    "Macau": "MO", "Germany": "DE", "France": "FR", "South Korea": "KR",
    "India": "IN", "Canada": "CA", "Australia": "AU", "Netherlands": "NL",
    "Russia": "RU", "Belarus": "BY", "North Korea": "KP", "Iran": "IR",
    "Syria": "SY", "Cuba": "CU", "Venezuela": "VE", "Vietnam": "VN",
    "Thailand": "TH", "Malaysia": "MY", "Philippines": "PH", "Indonesia": "ID",
    "Turkey": "TR", "United Arab Emirates": "AE", "Saudi Arabia": "SA",
    "Italy": "IT", "Spain": "ES", "Switzerland": "CH", "Sweden": "SE",
    "Brazil": "BR", "Mexico": "MX", "Poland": "PL", "Ukraine": "UA",
    "Ireland": "IE", "New Zealand": "NZ", "Argentina": "AR", "Chile": "CL",
    "Colombia": "CO", "South Africa": "ZA", "Israel": "IL", "Nigeria": "NG",
    "Kenya": "KE", "Egypt": "EG", "Pakistan": "PK", "Bangladesh": "BD",
    "Cambodia": "KH", "Myanmar (Burma)": "MM", "Mongolia": "MN",
    "Kazakhstan": "KZ", "Nepal": "NP", "Sri Lanka": "LK", "Laos": "LA",
}

# 经验分区：Gemini / Antigravity 明确不可用或高度可疑的地区
BLOCKED = {"CN", "HK", "MO", "KP", "IR", "SY", "CU", "RU", "BY", "VE"}
# 经验分区：已知的 Antigravity 可用地区（以实测判定为准）
GOOD = {
    "US", "JP", "SG", "GB", "DE", "FR", "KR", "IN", "CA", "AU", "NL", "SE",
    "CH", "IT", "ES", "FI", "DK", "NO", "IE", "AT", "BE", "PT", "PL", "CZ",
    "MX", "BR", "ID", "TH", "MY", "PH", "VN", "TR", "AE", "SA", "IL", "ZA",
    "NZ", "AR", "CL", "CO", "PE", "GR", "HU", "RO", "HR", "UA", "TW",
}
WARP_CHAIN_NOTE = {"TW"}  # 官方列表在列，但社区有 Antigravity 异常报告


def classify(code):
    if code is None:
        return "⛔", "无法判定"
    if code in BLOCKED:
        return "❌", "已送中/不可用地区 (%s)" % code
    if code in WARP_CHAIN_NOTE:
        return "⚠️", "TW：官方支持但社区有异常报告"
    if code in GOOD:
        return "✅", "可用地区 (%s)" % code
    return "⚠️", "未经验证地区 (%s)" % code


def make_opener(proxy=None):
    handlers = []
    if proxy:
        handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    return urllib.request.build_opener(*handlers)


def fetch(url, opener, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9"})
    with opener.open(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "ignore")


def google_verdict(opener):
    """返回 Google 认定的国家名（无则 None）。"""
    html = fetch(VERDICT_URL, opener)
    import re
    m = re.search(r"Country version:</a>\s*([^<]+?)\s*</p>", html)
    return m.group(1).strip() if m else None


def cloudflare_trace(opener):
    """返回 (出口IP, Cloudflare判定的地区码)。"""
    text = fetch(TRACE_URL, opener, timeout=8)
    ip = loc = None
    for line in text.splitlines():
        if line.startswith("ip="):
            ip = line[3:]
        elif line.startswith("loc="):
            loc = line[4:]
    return ip, loc


def test_once(opener):
    name = google_verdict(opener)
    code = COUNTRY_NAME_TO_CODE.get(name) if name else None
    try:
        ip, cf_loc = cloudflare_trace(opener)
    except Exception:
        ip, cf_loc = None, None
    return name, code, ip, cf_loc


def api_json(base, path, secret=None, method="GET", body=None):
    url = base.rstrip("/") + path
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if secret:
        req.add_header("Authorization", "Bearer " + secret)
    with urllib.request.build_opener().open(req, timeout=15) as resp:
        raw = resp.read().decode()
    return json.loads(raw) if raw else {}


def q(name):
    return urllib.parse.quote(name, safe="")


def pick_group(api, secret, wanted):
    proxies = api_json(api, "/proxies", secret)["proxies"]
    if wanted:
        if wanted not in proxies:
            sys.exit("[!] 找不到组: %s\n可用组: %s" % (
                wanted, ", ".join(p["name"] for p in proxies.values() if p.get("type") in ("Selector", "URLTest", "Fallback"))))
        return wanted
    for name in ("🌐 Google-AI-出口", "Google-AI-出口"):  # warp-chain 覆写注入的组
        if name in proxies:
            return name
    groups = [p["name"] for p in proxies.values() if p.get("type") in ("Selector", "URLTest", "Fallback")]
    if not groups:
        sys.exit("[!] 配置里没有代理组")
    print("[i] 未指定 --group，请从以下组中选择一个（用 --group 指定）:")
    for g in groups:
        print("    - " + g)
    sys.exit(2)


def run_batch(api, secret, group, wait, out_json, proxy_port):
    info = api_json(api, "/proxies/" + q(group), secret)
    candidates = [n for n in info.get("all", []) if n != "REJECT"]
    original = info.get("now")
    print("[*] 组 %s 共 %d 个出口，当前: %s" % (group, len(candidates), original))
    print("[!] 测试期间会逐个切换节点（结束后自动恢复），请勿在期间依赖代理进行重要操作\n")

    results = []
    try:
        for i, node in enumerate(candidates, 1):
            api_json(api, "/proxies/" + q(group), secret, method="PUT", body={"name": node})
            time.sleep(wait)
            # 经混合端口走规则分流后访问 Google；若覆写已启用，则应直接指定该组名
            opener = make_opener(proxy_port)
            try:
                name, code, ip, cf_loc = test_once(opener)
                emoji, note = classify(code)
            except Exception as e:
                name, code, ip, cf_loc, emoji, note = None, None, None, None, "⛔", "请求失败: %s" % e
            print("  [%2d/%2d] %-28s %s %s  (Google: %s | IP: %s / %s)" % (
                i, len(candidates), node[:28], emoji, note,
                ("%s→%s" % (name, code)) if name else "未知", ip or "?", cf_loc or "?"))
            results.append({"node": node, "google_country": name, "code": code,
                            "exit_ip": ip, "cloudflare_loc": cf_loc})
    except KeyboardInterrupt:
        print("\n[i] 用户中断，恢复原节点 ...")
    finally:
        if original:
            try:
                api_json(api, "/proxies/" + q(group), secret, method="PUT", body={"name": original})
                print("[✓] 已恢复原节点: %s" % original)
            except Exception as e:
                print("[!] 恢复失败，请手动切回 %s: %s" % (original, e))

    if out_json:
        with open(out_json, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
        print("[✓] 报告已保存: %s" % out_json)

    clean = [r["node"] for r in results if r["code"] not in BLOCKED and r["code"] is not None]
    print("\n" + "=" * 62)
    if clean:
        print("[✓] 未被送中的出口: %s" % ", ".join(clean))
    else:
        print("[✗] 所有节点均被 Google 判为不可用地区。")
        print("    建议使用 warp-chain 的 WARP 链式出口方案根治（见 README）")
    print("=" * 62)


def run_single(proxy, direct, out_json):
    if direct:
        opener = make_opener(None)
        label = "直连"
    else:
        p = proxy or "http://127.0.0.1:7890"
        opener = make_opener(p)
        label = p
    print("[*] 检测出口 %s 在 Google 眼里的地区 ..." % label)
    name, code, ip, cf_loc = test_once(opener)
    emoji, note = classify(code)
    print()
    print("  Cloudflare 视角 : %s  (%s)" % (ip or "?", cf_loc or "?"))
    print("  Google 判定     : %s" % (("%s (%s)" % (name, code)) if name else "未知"))
    print("  结论            : %s %s" % (emoji, note))
    if out_json:
        with open(out_json, "w", encoding="utf-8") as f:
            json.dump({"exit_ip": ip, "cloudflare_loc": cf_loc, "google_country": name,
                       "code": code}, f, ensure_ascii=False, indent=2)
    print()
    if code == "CN":
        print("  [!] 该出口已被 Google \"送中\"——即便它注册地是美国。这是共享节点的")
        print("      常见问题。根治方案见 README（WARP 链式出口 / 换干净节点）。")
    return 0 if code not in BLOCKED and code is not None else 1


def main():
    ap = argparse.ArgumentParser(description="检测代理出口的 Google 地理判定（IP 送中检测器）")
    ap.add_argument("--proxy", help="HTTP 代理地址 (默认 http://127.0.0.1:7890)")
    ap.add_argument("--direct", action="store_true", help="不走代理，直接检测本机出口")
    ap.add_argument("--api", help="mihomo external-controller 地址，如 http://127.0.0.1:9090")
    ap.add_argument("--secret", help="external-controller 密钥（如有）")
    ap.add_argument("--group", help="批量模式下要遍历的代理组名")
    ap.add_argument("--wait", type=float, default=1.5, help="切换节点后的等待秒数 (默认 1.5)")
    ap.add_argument("--json", dest="out_json", help="保存 JSON 报告的文件名")
    args = ap.parse_args()

    if args.api:
        proxy_port = "http://127.0.0.1:7890"
        group = pick_group(args.api, args.secret, args.group)
        run_batch(args.api, args.secret, group, args.wait, args.out_json, proxy_port)
    else:
        sys.exit(run_single(args.proxy, args.direct, args.out_json))


if __name__ == "__main__":
    main()
