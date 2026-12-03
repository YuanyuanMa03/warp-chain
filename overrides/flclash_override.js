// warp-chain · FlClash 覆写脚本
// ---------------------------------------------------------------
// 作用：给现有订阅注入
//   1) 一个 WireGuard 类型的 "WARP 链式出口"（经你的机场前置 → Cloudflare WARP）
//   2) 一个 "🌐 Google-AI-出口" 选择组（默认走 WARP 链，可随时手动切换）
//   3) Google AI 相关域名的分流规则（仅这些域名走 WARP，其余流量不受影响）
//
// 使用方法（FlClash）：
//   工具 → 覆写 → 新建(JavaScript) → 粘贴本文件 → 启用 → 重新载入配置
//
// ★★★ 先运行 scripts/warp_register.py，把生成的 5 个值填进下面 WARP 常量 ★★★
// （dialer-proxy 保持 "auto" 即可自动识别你的机场主选择组）

const WARP = {
  name: "🪐 WARP-Chain",
  privateKey: "PASTE_HERE", // warp_keys.yaml 里的 private-key
  publicKey: "PASTE_HERE", // public-key（服务器 peer 公钥）
  ipv4: "PASTE_HERE", // ip
  ipv6: "PASTE_HERE", // ipv6
  reserved: "PASTE_HERE", // reserved（client_id 原样，base64 字符串）
  server: "engage.cloudflareclient.com",
  port: 2408,
  mtu: 1280,
};

// WARP 链路挂靠的前置出口（机场主选择组名）；"auto" = 自动识别
const FRONT_PROXY = "auto";

const GROUP_NAME = "🌐 Google-AI-出口";

// 只分流这些域名（聚焦 Google AI/API，避免 YouTube 等大带宽流量走 WARP）
const RULE_SUFFIXES = [
  "googleapis.com", // generativelanguage / daily-cloudcode-pa / aicode 等 API 全部命中
  "google.com", // gemini.google.com / accounts.google.com（OAuth）等
  "antigravity.google",
  "gstatic.com",
  "googleusercontent.com",
  "recaptcha.net",
  "withgoogle.com",
];

function main(config) {
  if (!WARP.privateKey || WARP.privateKey.indexOf("PASTE") >= 0) {
    throw new Error("[warp-chain] 请先运行 scripts/warp_register.py，并把结果填入 WARP 常量");
  }

  config.proxies = config.proxies || [];
  config["proxy-groups"] = config["proxy-groups"] || [];

  // 1) 识别前置出口组（自动模式：跳过本脚本注入的组，取第一个 Selector 组）
  let front = FRONT_PROXY;
  if (front === "auto") {
    const sel = config["proxy-groups"].find(
      (g) => g.type === "select" && g.name !== GROUP_NAME &&
        !(g.proxies || []).includes(WARP.name)
    );
    if (!sel) {
      throw new Error("[warp-chain] 未找到可用的前置选择组，请手动设置 FRONT_PROXY");
    }
    front = sel.name;
  }
  if (front === WARP.name || front === GROUP_NAME) {
    throw new Error("[warp-chain] FRONT_PROXY 不能指向 WARP 自己（会造成回环）");
  }

  // 2) 注入 WARP 链式出站（幂等：先移除同名再添加）
  config.proxies = config.proxies.filter((p) => p.name !== WARP.name);
  config.proxies.push({
    name: WARP.name,
    type: "wireguard",
    server: WARP.server,
    port: WARP.port,
    ip: WARP.ipv4,
    ipv6: WARP.ipv6,
    "private-key": WARP.privateKey,
    "public-key": WARP.publicKey,
    reserved: WARP.reserved,
    udp: true,
    mtu: WARP.mtu,
    "dialer-proxy": front, // ★ 关键：WARP 握手(UDP)先经机场节点，再由 WARP 落地访问 Google
  });

  // 3) Google AI 出口组：默认 WARP 链；同时列出所有节点，方便送中检测器逐一验证
  const nodeNames = config.proxies.filter((p) => p.name !== WARP.name).map((p) => p.name);
  config["proxy-groups"] = config["proxy-groups"].filter((g) => g.name !== GROUP_NAME);
  config["proxy-groups"].push({
    name: GROUP_NAME,
    type: "select",
    proxies: [WARP.name].concat(nodeNames).concat(["DIRECT"]),
  });

  // 4) 分流规则前置注入（幂等：先移除旧规则再添加）
  const newRules = RULE_SUFFIXES.map((d) => "DOMAIN-SUFFIX," + d + "," + GROUP_NAME);
  config.rules = (config.rules || []).filter(
    (r) => !(r.split(",")[2] === GROUP_NAME)
  );
  config.rules = newRules.concat(config.rules);

  console.log(
    "[warp-chain] 已注入: " + WARP.name + " (前置: " + front + ") → " + GROUP_NAME
  );
  return config;
}
