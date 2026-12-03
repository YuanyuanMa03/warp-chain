# warp-chain 🪐 → 🌐

**Route Google AI traffic through a free Cloudflare WARP egress — permanently fix the "User location is not supported" / "Detected location: CN" error.**

```
FAILED_PRECONDITION (code 400): User location is not supported for the API use.
PERMISSION_DENIED (403): Your location is not eligible ... Detected location: CN.
```

## What is this?

Google determines your region with its **internal GeoIP database**, not the public
IP registry. Popular shared proxy exit nodes used by many users in mainland China
(whose phones report GPS locations through those same IPs) get re-labeled as
`CN` by Google — even when every public GeoIP service still says "US". This is
the so-called *"IP gets reassigned to China"* problem. Since the check happens on
Google's servers, no local trick (fake headers, timezone, locale) can help.

warp-chain solves it at the network layer: only Google AI domains are routed
through a chained exit —

```
Google AI domains → 🪐 WARP-Chain (WireGuard) → your existing proxy node(s) → Cloudflare WARP egress → Google ✅
Everything else → unchanged (your original proxy rules)
```

The WARP egress is a Cloudflare edge IP shared by masses of legitimate worldwide
devices, so it does not get mislabeled. The WireGuard handshake is forwarded
**through your front proxy** (`dialer-proxy`), so WARP being blocked locally is
irrelevant.

## Quick start (FlClash)

```bash
# 1) Register a free WARP account (keys stay local)
python3 scripts/warp_register.py -o warp_keys.local.yaml

# 2) Fill the 5 values into overrides/flclash_override.js (WARP const),
#    then FlClash → Tools → Override → New (JavaScript) → paste → enable

# 3) Verify
python3 scripts/google_geo_check.py
```

Non-FlClash users: merge [`overrides/mihomo_snippet.yaml`](overrides/mihomo_snippet.yaml)
into your mihomo/Clash config.

## Node checker

```bash
# Current exit
python3 scripts/google_geo_check.py --proxy http://127.0.0.1:7890

# Batch-test every node in a group (requires mihomo external-controller)
python3 scripts/google_geo_check.py --api http://127.0.0.1:9090 --group "MyGroup"
```

Zero third-party dependencies (Python 3 stdlib + openssl CLI only). Batch mode
restores your original node selection afterwards.

## Notes

- The front proxy node must support **UDP** (WireGuard handshake). If it fails, switch nodes or change `WARP.port` to `500`/`1701`/`4500`.
- Your **Google account country** must also be a supported region — check at [policies.google.com/country-association-form](https://policies.google.com/country-association-form).
- YouTube and bulk traffic are **not** routed through WARP by default.
- No telemetry; registration replicates the public Cloudflare client API (same as [wgcf](https://github.com/ViRb3/wgcf)).

## License

[MIT](LICENSE)
