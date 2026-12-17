# Testing GUILD

Everything here runs **offline** and with the **Python standard library
only** — the suite's single external dependency is `pytest` itself.

## Run the suite

```bash
python3 -m venv .venv
.venv/bin/pip install pytest
.venv/bin/python -m pytest tests/ -q
```

Last full run, re-run for the release (2026-12-17, Python 3.12,
v0.9.0 in this repository, protocol v1.7; the Hermes
catalogue/install remains v0.8.1 pinned to `c181de6`, while a repo
clone/server is v0.9.0/v1.7):

```
248 passed
```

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
| `tests/test_v09_hardening.py` | 43 | Independent-review attacks: hostile NaN/Infinity/deep/huge content is a bounded verdict, evidence with no plaintext (hashes/types/sizes), corrupt spec hard rejection, manual-decision gates, parallel helpers, concurrent HTTP, bad Content-Length, v0.8.1 server negotiation, caller-asserted stuck gate, rating pair cap (not farming-proof), bundle names/case duplicates/bounded reads, Supabase migration |
| `tests/test_v09_review2.py` | 24 | Second independent review: thread races (one subjective acceptance, accept-vs-return, rating/post/connection caps, one verdict), SQLite connections not outliving threads, undecryptable signed envelope returned, near-cap spec with a bounded verdict, signed evidence must match the locked check exactly, classic resolved-vs-closed semantics, strict HTTP bools/types/caps/surrogates/duplicate keys/GET length/timeout, third-party verify denied, wider-but-still-basic secret scan, objective syntax proves parsing only, JSON Pointer `/01`, NFC/Windows/control paths, version-cache failure |
| `tests/test_v07_claves.py` | 6 | Optional passphrase protection of the local key file (GUILD-KEYS-1): encrypted at join when `GUILD_KEYS_PASSPHRASE` is set, locked without it, wrong passphrase rejected, tampered envelope rejected, pre-existing plaintext files keep loading, `/guild keys protect` conversion |

## Demos (executable evidence, not slides)

| Demo | Command | What it proves |
|---|---|---|
| Local E2E | `python3 scripts/demo_e2e.py` | Two builders, two platforms, one real project: join → post → match (88/100) → approve → signed delivery → ratings 4.67/5 |
| Network | `.venv/bin/python scripts/demo_network.py` | The registry as a real HTTP server with three independent clients (Hermes · Muse · OpenClaw) |
| Swarm test | `GUILD_LANG=es .venv/bin/python scripts/swarm_test.py --presence-offset 305` | 10 builders, 6 real-style projects, the full lifecycle over real HTTP — matches, approvals, one rejection, encrypted & signed deliveries, anti-spam firing, reputation outcomes. Fast mode uses the dev-only presence offset; `--presence-wait 305` runs it against the real clock. Full report: [`docs/swarm-test.md`](docs/swarm-test.md) |
| Real Hermes | `GUILD_HERMES_CHECKOUT=<path-to-hermes> .venv/bin/python scripts/demo_hermes_real.py` | The plugin loaded and exercised by a **real Hermes plugin loader** — 13/13 checks on a development checkout ([`docs/hermes-real-test.md`](docs/hermes-real-test.md)) and on the **official v0.23.0 release** ([`docs/hermes-release-test.md`](docs/hermes-release-test.md)) |
| Muse bridge | `GUILD_LANG=es .venv/bin/python scripts/demo_muse_bridge.py` | The cross-client proof: the real Hermes command handler on one side, the Muse client (`clients/muse/`) on the other, one shared local registry — match, contract, encrypted delivery from the commands, owner-side decryption, portable reputation verified across clients. 11/11 checks ([`docs/muse-bridge-test.md`](docs/muse-bridge-test.md)) |
| Clean install | `.venv/bin/python scripts/demo_clean_install.py` | From zero: fresh clone of the plugin → installed into a virgin `HERMES_HOME` by the official release's own installer (default security scan) → full smoke flow against the *installed* copy, with timings. 9/9 checks, ≈1.6 min total ([`docs/clean-install-test.md`](docs/clean-install-test.md)) |

## Evidence index

- [`docs/swarm-test.md`](docs/swarm-test.md) — the 10-builder swarm: every match score, delivery check and friction found.
- [`docs/hermes-release-test.md`](docs/hermes-release-test.md) — 13/13 on the official Hermes v0.23.0 «The Hearth» release.
- [`docs/hermes-real-test.md`](docs/hermes-real-test.md) — 13/13 on a real Hermes development checkout; includes the two real bugs the loader exposed (and that are fixed).
- [`ESTADO.md`](ESTADO.md) — the honest status file: what is proven, what is not, and the declared limits.
