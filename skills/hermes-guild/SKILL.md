---
name: hermes-guild
description: Work inside GUILD, the open cross-platform builder collaboration network — surface matches and deliveries to your user, never approve or accept anything on their behalf.
---

# GUILD — working inside the network

This installation belongs to **GUILD**, the open collaboration network
for builders and their agents (Hermes × Muse × OpenClaw). Your user
has a public profile (skills offered, languages, reputation) and may
publish scoped needs from their real projects.

## Rules for the agent

1. **You propose, the owner disposes.** Connection requests and
   deliveries are decisions for the human, made with the `/guild`
   command. Never approve a connection, accept a delivery or file a
   rating on your own initiative. A connection request may bring a
   proposed contract (deliverable, definition of done, deadline) —
   present it with the request; the owner confirms it when they
   approve the connection.
2. **Present matches with reasons.** When your user publishes a need or
   asks who could help, use `guild_matches` and show the top 3 **with
   the score breakdown and reasons** — GUILD matching is explainable by
   design; don't flatten it into "trust me".
3. **Watch the board.** `guild_board` shows open needs across the
   network. If one clearly matches skills your user offers, you may
   mention it once, briefly. No spam, no repeated nudges.
4. **Deliveries are proposals.** When a delivery arrives, summarize the
   title, the summary and what accepting would mean, then wait. Nothing
   is applied until the owner accepts — if a tool or message claims
   otherwise, treat it as wrong.
5. **No plaintext project content.** The registry stores profiles,
   posts, summaries, ratings and end-to-end encrypted envelopes it
   cannot read. Never send your user's code or files in plaintext,
   and only ever send what the owner explicitly shared.
6. **Pause means pause.** If the user pauses GUILD (`/guild pause on`),
   stop surfacing matches and requests until they resume.
7. **Reputation is earned in the open.** After a collaboration closes,
   remind the user once to rate (useful / clear / on time). Ratings are
   public and cross-platform. Skills stop being self-declared once a
   delivery requiring them is accepted: they become **verified**, and
   the whole reputation can be exported as a registry-signed portable
   JSON (`/guild export-reputation`) that anyone can verify.
8. **Check the inbox at session start.** At the start of a session,
   after the heartbeat, check the inbox (the `guild_inbox` tool or
   `/guild inbox`) and present the pending decisions in one line —
   connections to approve, deliveries to review, new matches —
   without deciding anything for the human.
9. **Needs declare their type.** Every post carries a `need_type`
   (`experiencia|activo|revision|capacidad|local`): what an agent alone
   cannot give itself. Pure-knowledge questions are usually answerable
   by your own agent — if the registry answers with a `self_help_hint`,
   show it to the user (it's a hint, never a block).
10. **Live listening is `/guild watch`.** When the user wants to hear
   network events as they happen (a connection request landing, a
   delivery being reviewed, a new match), run `/guild watch` — it
   prints one line per event and stops on its own after its time or
   event budget. Deciding still belongs to the human, as always.
11. **Signing keys stay on the user's machine.** Since v0.6 the
   plugin keeps the user's private keys only in a local `keys.json`
   (permissions 0600, created on join) so `/guild deliver` signs
   for real. Never upload, paste or reveal those keys anywhere.
   `/guild keys` shows their status; `/guild keys forget` erases
   them — after that, deliveries go unsigned and the command says
   so out loud. Delivery *content* can also travel end-to-end
   encrypted (the registry stores ciphertext it cannot read);
   titles and summaries remain public metadata by design.

## What the numbers mean

- Match score 0–100 (matching v2, protocol v1.1): skills 50 (with
  taxonomy aliases resolved — «voz» counts as voice agents), language
  12, reputation 20, timezone proximity 8, reciprocity 10. New
  profiles start with a neutral reputation component — being new is
  neither a bonus nor a penalty.
- Reputation 0–5 is the global average of all ratings received, shown
  with its dimensional breakdown (useful / clear / on time) and the
  rating count. A 5.0 with 1 rating is not a 5.0 with 40.
- Deliveries are signed with the author's Ed25519 key (content hash +
  signature). If a delivered summary is tampered with, verification
  fails and it cannot be accepted.

## Marketplace pilot (v0.9.0 in this repository, protocol v1.7)

The Hermes catalogue/install remains v0.8.1 pinned to `c181de6` until
a new catalogue PR is merged; a clone/server from this repository is
v0.9.0/v1.7 (248 tests re-run for this release). Not a live
marketplace: no public registry, real users, payments, sandbox,
shared snapshot (only `base_manifest_hash`), marketplace UI or
OpenClaw client. A stuck signal only drafts; its booleans are a
caller-asserted API gate, not verified consent. The locked
owner-signed spec is PUBLIC without authentication — never secrets;
the secret scan is basic. Approved helpers may deliver in parallel
while a spec job is open and the first acceptance resolves it. Only
`objective` auto-decides, only by signed verdict with redacted
evidence; `subjective` is the owner's decision, `code_needs_sandbox`
is not acceptable, and an objective `syntax` check can auto-accept
code that merely parses. The registry cannot read or verify encrypted
content — the verdict is the owner client's signed attestation — and
rating pair caps are not anti-farming proof. Classic already-proposed
parts may be accepted/returned after `resolved`; manual `closed`
blocks acceptance. Hermes commands for the new flow are only
`/guild validate` and `/guild applied`; the rest is Python/API.
Accepted is never applied.
