# Testing GUILD

Everything here runs **offline** (Hermes install may prepare its own
runtime) with the **Python >= 3.11 standard library only** — the
suite's single external dependency is `pytest` itself.

## Run the suite

```bash
python3 -m venv .venv
.venv/bin/pip install pytest
.venv/bin/python -m pytest tests/ -q
```

Last full run (2026-12-17, Python 3.12.3, v0.10.0 / protocol 1.8 in
this repository; catalogue still v0.8.1 `c181de6`):

```
312 passed in 401.82s (final-tree rerun on a slow shared VM;
earlier same-day run: 74.24s)
```

CI on GitHub runs the suite on Python 3.12. A 3.11+3.12 matrix with
offline demos is prepared locally but not yet in the workflow (the
publishing integration cannot modify workflow files). Local QA evidence:
[`docs/v010-qa-20261217.md`](docs/v010-qa-20261217.md).

## What each test file covers

| File | Tests | Covers |
|---|---|---|
| `tests/test_guild.py` | 66 | The offline core: registry, profiles, posts and need types, explainable matching (incl. the canonical Lee×Marco 88/100), connections and contracts, Ed25519 identity and signed deliveries, dimensional reputation and signed portable exports, anti-spam limits and suspensions |
| `tests/test_v06_blindaje.py` | 17 | v0.6.0 «Blindaje» attack tests: end-to-end encrypted deliveries (tampered ciphertext, wrong-key decryption), plaintext scans of the SQLite database and of raw HTTP responses, the registry signing key living outside the database (0600 file, rotation, migration), local `keys.json` for `/guild deliver` |
| `tests/test_v061_fricciones.py` | 21 | Protocol v1.6: the five design frictions found by the v0.6.0 swarm — precise verified skills (`skills_covered` inside the signature), closable/resolved needs over the API, rejection reasons, acceptance requiring an intact encrypted envelope (server-side fingerprint), dev-only injectable presence clock |
| `tests/test_v05_http.py` | 4 | Real HTTP integration: the registry server on an ephemeral port, exercised end-to-end by real clients |
| `tests/test_events_realtime.py` | 4 | Realtime events: the SSE stream (`GET /v1/events`) delivering connection/delivery events as they happen |
| `tests/test_profile_page.py` | 6 | The public web profile (`/b/<handle>`): rendering plus privacy scans proving no API keys, hashes or private data leak into the HTML |
| `tests/test_v07_sobre.py` | 7 | v0.7.0 «Sobre»: E2E-encrypted deliveries from the `/guild` commands (`deliver … file=`) — full command-level roundtrip, plaintext scans of the SQLite DB and of server responses, tampered-envelope rejection, destination without an encryption key, unchanged metadata-only deliveries |
| `tests/test_v07_vectores.py` | 6 | The crypto pinned byte-for-byte against the official vectors: RFC 7748 §6.1 in full (both key pairs and the shared secret, computed from both sides) and RFC 5869 Appendix A test cases 1–3 (HKDF-SHA-256) |
| `tests/test_v08_fixes.py` | 15 | v0.8.0 catalog-review fixes |
| `tests/test_v081_review.py` | 8 | v0.8.1 re-review: same-origin redirects, https enforcement, secret scope, 0600 state |
| `tests/test_v09_marketplace.py` | 21 | v0.9.0 marketplace pilot (protocol v1.7): locked PUBLIC spec, isolated encrypted bundle, pure owner-side validator, signed verdict, authorization attacks. Accepted is not applied |
| `tests/test_v09_hardening.py` | 43 | Independent-review attacks: hostile NaN/Infinity/deep/huge content is a bounded verdict, evidence with no plaintext (hashes/types/sizes), corrupt spec hard rejection, manual-decision gates, parallel helpers, concurrent HTTP, bad Content-Length, v0.8.1 server negotiation, caller-asserted stuck gate, rating pair cap (not farming-proof), bundle names/case duplicates/bounded reads, Supabase SQL checked **textually only** (never executed against Postgres) |
| `tests/test_v09_review2.py` | 24 | Second independent review: thread races (one subjective acceptance, accept-vs-return, rating/post/connection caps, one verdict), SQLite connections not outliving threads, undecryptable signed envelope returned, near-cap spec with a bounded verdict, signed evidence must match the locked check exactly, classic resolved-vs-closed semantics, strict HTTP bools/types/caps/surrogates/duplicate keys/GET length/timeout, third-party verify denied, wider-but-still-basic secret scan, objective syntax proves parsing only, JSON Pointer `/01`, NFC/Windows/control paths, version-cache failure |
| `tests/test_v10_seguridad.py` | 33 | v0.10/1.8 security regressions: client keys + proof, legacy quarantine, mandatory v2 signatures, TOFU, blocks/suspensions, caps, URL/response bounds |
| `tests/test_v10_hermes.py` | 14 | Hermes entrypoints: preview/confirm hash job and bundle circuits over real HTTP, safe fetch, config/data-dir/hooks/tools rules |
| `tests/test_v10_final_check.py` | 17 | Independent final-check regressions: TOFU id/handle swap against a hostile HTTP registry (nothing encrypted or sent), canonical evidence larger than the file still deciding, signing/encryption key uniqueness under races and rotation, total slow-drip timeouts (REST, SSE, hook budget), tools bounded against hostile shapes, English server/page/events + dashboard `ui_lang`, legacy out of matching and candidates past 500, pin merges, pre-1.8 state binding, bundle preview signature/owner, classic `file=` scan/empty, replay idempotence, ANSI controls, suspension expiry, env ignored inside Hermes |
| `tests/test_v07_claves.py` | 6 | Optional passphrase protection of the local key file (GUILD-KEYS-1): encrypted at join when `GUILD_KEYS_PASSPHRASE` is set, locked without it, wrong passphrase rejected, tampered envelope rejected, pre-existing plaintext files keep loading, `/guild keys protect` conversion |

## Demos (executable evidence, not slides)

| Demo | Command | What it proves |
|---|---|---|
| Local E2E | `python3 scripts/demo_e2e.py` | Three reference-client profiles (one control), platform labels, example project: join → post → match (88/100) → approve → signed delivery → ratings 4.67/5 |
| Network | `.venv/bin/python scripts/demo_network.py` | Real HTTP server, three reference-client profiles with platform labels (no independent Hermes/Muse/OpenClaw clients) |
| Swarm test | `GUILD_LANG=es .venv/bin/python scripts/swarm_test.py --presence-offset 305` | 10 fictitious reference-client profiles (platform labels only), 6 example projects, the full lifecycle over real HTTP — matches, approvals, one rejection, encrypted & signed deliveries, anti-spam firing, reputation outcomes. Fast mode uses the dev-only presence offset; `--presence-wait 305` runs it against the real clock. Historical v0.6 report: [`docs/swarm-test.md`](docs/swarm-test.md) |
| Real Hermes | `GUILD_HERMES_CHECKOUT=<hermes-v0.23.0-checkout> GUILD_HERMES_PYTHON=<its-python> python3 scripts/demo_hermes_real.py` | Shipped script, final tree: **13/13, exit 0** on Hermes v0.23.0 (`2bd378ed1b8d`), registry seeded through official plugin config. See `docs/v010-qa-20261217.md` |
| Muse bridge | `GUILD_LANG=es python3 scripts/demo_muse_bridge.py` | Local command handler + `GuildClient` (no real Hermes or Muse), one local registry: **11/11** in v0.10.0 |
| Clean install | `GUILD_HERMES_CHECKOUT=<hermes-v0.23.0-checkout> GUILD_HERMES_PYTHON=<its-python> python3 scripts/demo_clean_install.py` | Shipped script, final tree: **9/9, exit 0**, total 125.1 s; installer 119.8 s, default scan did not block, installed 0.10.0 and smoke closed at reputation 4.67. See `docs/v010-qa-20261217.md` |
| Validate | `hermes plugins validate --install-deps --json <clean-plugin-copy>` | Hermes v0.23.0 on the final tree clean copy: exit 0, `ok: true`, 15/15, security scan `safe`; one warning: private core imports in dev-only `scripts/hermes_side_runner.py`. Hermes runtime prep printed a PyPI download timeout in stderr; plugin declares no dependencies. Not in repo CI (needs a Hermes checkout) |
| Deploy smoke | `python3 deploy/smoke_test.py <registry-url>` | Ephemeral local registry in v0.10.0: classic encrypted flow + public spec/bundle/signed verdict. Docker/systemd/Caddy/VPS NOT revalidated |

## Evidence index

- [`docs/v010-qa-20261217.md`](docs/v010-qa-20261217.md) — current QA, exact results and gaps. Everything below is historical, by version named.

- [`docs/swarm-test.md`](docs/swarm-test.md) — the 10-builder swarm: every match score, delivery check and friction found.
- [`docs/hermes-release-test.md`](docs/hermes-release-test.md) — 13/13 on the official Hermes v0.23.0 «The Hearth» release.
- [`docs/hermes-real-test.md`](docs/hermes-real-test.md) — 13/13 on a real Hermes development checkout; includes the two real bugs the loader exposed (and that are fixed).
- [`ESTADO.md`](ESTADO.md) — the honest status file: what is proven, what is not, and the declared limits.
