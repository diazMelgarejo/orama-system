# D7 - Cross-host operator login (design only)

> **Status:** design only. No code, provisioning, or migration in this change.
> **Repository standard:** additive -- [`46-repository-standard.md`](46-repository-standard.md).
> **Date:** 2026-11-27. **Scope:** one person, one login, across several hosts.
> **Parents:** docs 49, 50, 51, 61, 62, 70, 71. **Evidence:** Perpetua-Tools working memory
> `WIN_MAC_AUTH_RESTORATION_AND_60_DAY_RENEWAL_2026-11-17.md` and semantic memory
> `LAN_PEER_TLS_AUTH_CHAIN_AND_RENEWAL_V2_DOMAIN_KNOWLEDGE_2026-11-17.md`; every file name is
> quoted again in the tag map below.
> **Does not supersede** docs 45, 49, 50, 51, 61, 62, 70, 71. D23 in doc 45 still describes the
> live threat model: a single-operator LAN, not multi-principal. `[R70]`

## 0. Statement labels

Each line is `[P]` proposed here, `[U]` unverified, or `[Rxx]` read in the file mapped below:
R46 `46-repository-standard.md`; R49 `49-peer-mesh-auth-tls-v2-plan.md`; R50
`50-mesh-security-migration-ladder.md`; R51 `51-security-sentinel-orbit-passkey-mcp.md`; R61
`61-pt-coordination-principal-identity-design.md`; R62 `62-telos-phylax-authority-gate0-adr.md`;
R70 `70-portal-knowledge-hitl-development-ladder.md`; R71
`71-operator-provisioning-and-autonomous-tier-adr.md`; Rsem
`LAN_PEER_TLS_AUTH_CHAIN_AND_RENEWAL_V2_DOMAIN_KNOWLEDGE_2026-11-17.md`; Rmem
`WIN_MAC_AUTH_RESTORATION_AND_60_DAY_RENEWAL_2026-11-17.md`; Rmesh `orchestrator/mesh_auth.py`;
Rcpa `orchestrator/control_plane_auth.py`; Rspend `orchestrator/spend_gate.py`.

## 1. Goal

- One operator account works on every host, and a rebuilt host loses nothing. `[P]`
- Login proves a human is present, not that a token file was readable. `[P]`
- One per-user data key, wrapped per credential, never plaintext at rest. `[P]`
- Consequential actions (spend arming first) need a server-minted, short-TTL,
  exact-preview-bound human-presence proof. `[P]`
- The bearer mesh keeps working untouched and nobody is forced to migrate: it "must never
  stop working because of an auth change". `[R49]`
- Non-goal: agent-to-agent identity. That is doc 61's subject and stays separate. `[R61]` `[P]`

## 2. What exists today: machine identity only

**2.1 The 3-layer peer chain.** Three independent gates: TLS chain to a pinned CA, TLS
hostname against the leaf **SAN**, then HTTP bearer -- "A fix at one says nothing about the
others." `[Rsem]` Layer 2 dials the raw IP, so the leaf needs the IP SAN ("CN-only certs can
NEVER match an IP connection", RFC 6125); layer 3 sends `Authorization: Bearer` only after
"layers 1+2 passed (RFC 6750 5.3)". Transport proves a host, never a person. `[Rsem]` `[P]`

**2.2 Shared gossip secret.** `gossip_shared_secret()` returns `GOSSIP_SHARED_SECRET`;
`require_gossip_auth()` answers 503 when `PT_BIND_LAN=1` and unset, and 403 on a mismatched
`x-gossip-secret`. `[Rmesh]` It names a machine, not a person. `[P]`

**2.3 Shared control-plane token.** `ENV_TOKEN` is `ORAMA_CONTROL_PLANE_TOKEN`, with `..._LOCAL`,
`..._PEER`, `PT_...` and a persisted `.state/control_plane_token` served by
`pt_lane_token_candidates()` / `orama_lane_token_candidates()`. `[Rcpa]` Operationally "ONE
shared control-plane token, both directions", 43 characters, and inbound validation and
outbound bearer must match on both hosts. `[Rsem]` `[Rmem]` Its identity semantics are already
documented as absent: "The shared control-plane bearer identifies one local-operator
capability, not distinct agents. All callers using it share the Level 0 quota bucket." `[R71]`

**2.4 One LAN certificate authority, key custody on one host.** "One CA, one pin, one token";
"CA private keys never travel"; peers send CSRs and the CA-holding host signs 60-day leaves,
though there is "no CSR path in `orchestrator/lan_control_plane_pki.py`; CSR signing is an
operator procedure". `[Rsem]` `ca-pin.json` pins the CA DER sha256 at first start and refuses a
different CA (exit 3), but there is "no CRL/OCSP path", so "a compromised old leaf that still
chains to the pinned CA remains trusted until it expires". Two same-subject CAs once coexisted
and produced "pin X matches nothing"; believing the first available pin cost a whole
restoration session. Inventory first. `[Rsem]` `[Rmem]`

**2.5 What is missing.** No user record, credential registry, or per-user key in the paths read:
a search for any principal/session/auth concept "found zero matches" in the coordination CLI.
`[R61]` The spend gate's human gate is a static file -- `_attestation()` reads a JSON record and
`preflight()` refuses with `attestation-required` -- and a same-user process can write it, so it
cannot tell a human from an agent. `[Rspend]` `[P]` `GOSSIP_SHARED_SECRET` has been observed
"visible in env dumps" `[Rmem]`. `session_secrets.KeyProvider` already exists for the session
store (`key()` with exception-based denial), but there is still no per-user WebAuthn-bound
provider (Section 6). `[P]`

A later change in Perpetua-Tools makes an attestation record count only while its revocation epoch is
live. That ends races between writing and revoking; it does not stop forgery by a same-user
process. `[U]`

## 3. Proposed model

**3.1 One user record, authoritative in Perpetua-Tools.** Single `operator` record: `user_id`,
`status` (`active`/`revoked`), `created_at`, `revision`. Enrolment, revocation, and recovery-code
consumption advance `revision` so operations against stale state fail. This extends the rule in
the discipline doc 61 ("advance the revision on every revoke"). `[R61]` `[P]` One user, N credentials:
credentials are rows, not identities. `[P]`

**3.2 Credentials: one per device, plus one roaming key.** Each device enrols one platform
credential (device-bound authenticator in TPM / Secure Enclave); exactly one roaming FIDO2 key
is enrolled so a rebuilt host can still log in. Both are WebAuthn credentials bound to one RP ID
(Section 4) and the private key never leaves the authenticator -- the split the sentinel design
assumes: "The agent runtime never holds the human verification key." `[P]` `[R51]`

**3.3 The per-user data key.** One random 32-byte DEK per user, created at first enrolment, not
rotated by login. Kept only as N wraps, one per credential, each AEAD with AAD binding
`user_id`, `credential_id`, and `wrap_version`, so a wrap cannot move between users or
credentials and unwraps only against a fresh assertion. No unwrapped DEK is on disk or in any
config. `[P]`

**3.4 PRF wrapping, with a per-machine fallback.** Preferred: the WebAuthn PRF extension is
evaluated over a **stable per-credential input**, fixed at enrolment and stored beside the wrap
(a domain-separated value over `user_id`, `credential_id` and `wrap_version`). The same input
yields the same secret at every ceremony, so the KEK derived from it unwraps what it wrapped and
is never stored. Freshness is a separate check: the assertion signs the server's new challenge,
which is never an input to the wrap. `[P]` Fallback where PRF is unsupported: a per-machine key
in the OS keystore (Keychain item, DPAPI blob, Secret Service entry). It resists file copy and
backup extraction, not a same-user process (Section 9), so `kek_source = prf | os-keystore` is
recorded per wrap and weak wraps stay auditable. `[P]` PRF availability on the operator's real
browsers and authenticators is unverified. `[U]`

**3.5 Recovery must survive the loss of a host.** An `os-keystore` wrap dies with its machine, so
it never counts as a recovery path, whichever authenticator it belongs to. The roaming credential
is accepted as the recovery credential only if it supports PRF; one without PRF is refused for
that role, and the operator must then hold the sealed recovery code (Section 5, step 7) before a
DEK is created. `[P]`

## 4. The relying-party-id problem

**4.1 The constraint.** A credential is bound to one RP ID, and an RP ID must be a domain
string: an IP literal is not a usable RP ID, and the browser origin's host must equal the RP ID
or be its subdomain. `[P]` The fleet dials raw IPs by design (layer 2 hostname == "the URL host =
the raw IP"), so today's addresses cannot carry a credential at all. `[Rsem]` `[P]`

**4.2 One stable shared name.** All hosts must serve one stable DNS name the browser can reach
on every host (hosts file, split-horizon DNS, or mDNS -- the resolution choice is an operator
decision). `[P]` The port is not part of the RP ID, but it **is** part of the origin, and an
assertion is verified against exact origins. The registry therefore holds an explicit allowlist
of `https` origins (scheme + shared name + port). It starts with one canonical entry, the TLS
front end on `8443`; any other port is offered the ceremony only after the operator adds its
exact origin. A plain-HTTP origin, a wildcard and an unlisted port are refused. `[P]` Every leaf
must then carry the shared name as a **DNS SAN** beside the IP SAN the peer mesh requires;
hostname binding already fails this way in practice ("certificate is not valid for the previous
Mac host"). `[P]` `[Rmem]`

**4.3 What that means for the pinned CA.** Still one CA, one pin, one custody host; the pinning
discipline does not change. `[P]` But CA authority grows: it can now mint a leaf asserting the
operator-facing origin name, so a CA key compromise escalates from "peer transport" to "an
origin the browser will accept for passkeys". `[P]` Required mitigations: a sign-time allowlist
of permitted DNS SANs, a shared name inside a namespace the fleet owns that cannot collide with
a public registrable domain, and the existing fail-closed pin check ("PEER_CA_FILE does not
match PEER_CA_SHA256; refusing to trust it"). Certificates stop carrying operator identity: a
valid leaf will mean "this transport reached an authorised host", nothing more. `[Rmem]` `[P]`

## 5. Enrolment and revocation flows

| Step | Action | Rule |
| --- | --- | --- |
| 1 | Operator opens the fixed origin and the existing control-plane bearer is accepted **once**, with the row recording `mode = grandfathered`. `[P]` | Bootstrap only, once per user |
| 2 | Perpetua-Tools mints a single-use challenge: TTL, `user_id`, device label, nonce, registry `revision`. `[P]` | Single use, short TTL |
| 3 | Browser calls `navigator.credentials.create` with `rpId` = shared name, user verification required, PRF requested. `[P]` | `rpId` is the one shared name (Section 4) |
| 4 | Perpetua-Tools verifies the attestation, refuses duplicate credential ids, stores public key, `aaguid`, transports, `prf_supported`. `[P]` | Registry `revision` bumps |
| 5 | Enrolment is staged until a host-independent recovery capability is held: a PRF-capable roaming credential, or the sealed recovery code held by the operator (step 7). Only then are the DEK and its wraps created together. A platform credential or `os-keystore` wrap alone never unlocks creation. Later credentials need a second assertion from an existing credential to unwrap and re-wrap it. `[P]` | No usable recovery path means refusal, never a guess |
| 6 | Revoke one credential: set `revoked_at`, delete its wrap, bump `revision`; siblings keep working. Before deleting this wrap, prove another wrap can recover the DEK (successful unwrap of a sibling, or a successful read-only recovery-code unwrap). That proof validates the code and DEK without consuming the code, changing its wrap, or granting a recovery session. Actual recovery in step 7 consumes the code. Registration alone is not proof of usability. If that proof is unavailable, the revoke is refused unless the operator confirms DEK loss in so many words. The proof and the deletion are one serialised step: the deletion commits only while the `revision` the proof was made on is still current (compare-and-set), otherwise the proof is redone. No revocation, concurrent ones included, may leave a user with no usable wrap unless that DEK-loss confirmation is recorded. Revoking the user disables every credential and the key provider refuses (`key()` raises); the wraps are kept unless DEK loss is confirmed. `[P]` | Immediate, checked at assertion time -- unlike leaf revocation, which has no CRL/OCSP path today `[Rsem]` |
| 7 | Total credential loss: a sealed one-time recovery code over a memory-hard KDF, or accepted DEK loss (Section 12). Recovery serialises with revocation on the same registry `revision`. A successful recovery consumes the code, advances `revision`, and installs a usable replacement wrap in one transaction. A revocation that used the old revision must prove recoverability again. Each step writes an audit row and one GossipBus `identity.enrolment` event. `[P]` | A missing receipt is `unknown`, never permission to retry |

## 6. Interaction with the session key store

- Today `session_secrets.KeyProvider.key()` supplies the session-store key and callers handle
  denial through an exception. D7 **adapts** that existing Protocol: a per-user provider keeps
  `key() -> bytes` and exception-based denial, keyed to the authenticated user, while preserving
  fail-closed behaviour. It does not introduce a parallel `resolve(...)->None` API. The store
  stays in its existing location. `[P]`
- Contract: the existing `KeyProvider` Protocol (`user_id` + `key() -> bytes`), plus an explicit
  `mode` (`per-user` | `legacy-control-plane` | `absent`). Denial raises; it never returns a
  silent default key. New installs have no default key, so consumers refuse with an observable
  reason. `[P]`
- The control-plane key stays as the grandfathered development mode: a
  `ControlPlaneKeyProvider` answers only when the legacy token is present **and** an explicit
  flag is set; each use writes a warning row tagged `mode = legacy-control-plane` and is never
  auto-selected. Modes are never blended, so an audit can separate them. `[P]`
- Switching to `per-user` refuses while legacy-encrypted session secrets remain. The operator
  must explicitly remove or migrate those records while the legacy key is still available.
  Check for legacy ciphertext and commit the mode change under the same store write guard
  that fences legacy writes. A refused or interrupted transition keeps the legacy mode and
  records available. `[P]`
- Already documented: under the legacy mode all callers share one Level 0 quota bucket. `[R71]`

## 7. Human-presence proof for spend arming

- Today `preflight()` checks an on-disk attestation record and refuses with
  `attestation-required`; a static file cannot tell a human from an agent. `[Rspend]` `[P]`
- Proposed: Perpetua-Tools mints an arming challenge bound to the exact preview -- a canonical
  JSON digest over provider, seat, mode, model, projected amount, budget window and expiry --
  plus a nonce, a short TTL, and single-use state. `[P]`
- Only the browser relays the assertion. The signed challenge carries `challenge_id` and
  `preview_digest`, which is what binds the proof to one preview. A ceremony that must also
  release the DEK evaluates PRF over the stable per-credential input of Section 3.4; that output
  is the same for every preview, so it authorises nothing and is never accepted as a proof. `[P]`
- The verifier checks signature, user-verification flag, RP ID, exact origin, TTL, single use
  and digest equality, then stores the arming record. Absent, expired, consumed, or
  preview-changed challenges all refuse, and a consumed challenge is never licence to mint a
  replacement automatically. `[P]`
- **Trust boundary of the arming record.** It lives with the verifier, under a separate operating
  system account or on a separate host, in storage that no agent process can write. `preflight()`
  does not read a file for it: it asks the verifier to consume the arm, and the verifier checks
  the verification result, the bound challenge, the preview digest, the expiry and the unused
  state in one atomic step at that moment. A record found anywhere else, including any file the
  operator account can write, is ignored. Where no such boundary exists, spend is not armed this
  way and `preflight()` keeps refusing. `[P]`
- Presence is the WebAuthn user-verification gesture, not a long press: hold-to-confirm is not
  identity. `[P]` This matches the framing already stated: "No irreversible action without a
  server-issued, time-limited approval that binds the reviewed preview to the launch", and
  "No agent may self-approve". `[R70]`

## 8. Consumer boundary rule

- **Scope: v1 and v2 are separate regimes.** This design covers v1 only. Perpetua-Tools verifies
  operator-portal assertions and owns the credential registry and revocation state; orama-system,
  which serves the portal, consumes that verifier. In v2, Phylax owns signature verification, with
  its own public-key registry and revocation state. Neither regime imports the other's verifier,
  shares its keys or state, or accepts its proofs or arming records. The seed-free serving rule of
  doc 71 is adopted for v1 by analogy: the serving process "must not load a seed, P5 secret, or
  issuer-write capability". `[P]` `[R71]`
- **Parallel running (operator, 2027-01-01).** v1 and v2 run in parallel until v2 reaches feature
  parity. Reaching parity or migrating to v2 does not stop, remove or degrade any v1 function.
  Retiring a v1 function would need its own explicit operator decision. `[P]`
- No passkey (WebAuthn) verifier exists yet in either regime. `[P]`
- orama-system gets an injected verifier port only:
  `verify(assertion, expectation) -> Verified | Rejected | Unavailable`, deny by default and
  fail closed. Doc 62 says "A v2 consumer MUST NOT maintain a permanent independent
  endpoint-security implementation." It applies here by analogy, as does its rule that there is no
  silent direct-network fallback and that failure to obtain a valid Telos result is fail-closed.
  `[R62]` `[P]`
- `Unavailable` is a refusal, never an assumption of success and never a trigger for a local
  re-implementation. One verifier of record per surface: Perpetua-Tools is the v1 verifier of
  record, and orama consumes the port for its own v1 surfaces. No second v1 implementation. `[P]`
  `[R62]`

## 9. Threat model: a same-user local agent

- A same-user agent can write any file the operator account owns, so it could forge an arming
  record kept there, as it can the attestation file of Section 2.5. The boundary of Section 7 is
  the defence: forged records are never consulted. `[P]`
- Private keys are non-exportable, so an agent can only ask a browser to use them, and user
  verification needs the operator; PRF wraps derive the KEK per assertion and store nothing. `[P]`
- OS-keystore wraps are the soft spot: DPAPI is per-user (so a same-user process can decrypt)
  and a Keychain item may be granted to an agent running as the operator. Treat
  `kek_source = os-keystore` as transport-grade, not identity-grade. `[P]`
- An in-memory DEK is readable by a same-user debugger where the OS allows it; residual risk,
  documented, not solved. Agents can spam challenge minting: rate-limit per user and host. `[P]`
- A same-user agent can read the legacy tokens, so the grandfathered mode is no defence here;
  that is why it stays a development mode. Doc 61's honesty note applies: this raises the bar
  rather than closing the class. `[Rmem]` `[R61]` `[P]`
- Out of scope: kernel or hypervisor attackers, counterfeit authenticators, browser compromise,
  an unlocked unattended device, and DEK loss. `[P]`

## 10. Migration without breaking the bearer mesh

- Grandfathered, never forced: bearer stays registered and last in priority, exactly as doc 49
  specifies. `[R49]`
- M-D7-0 is today (machine identity only). M-D7-1 is opt-in: user record, credentials, and
  `KeyProvider`, while users with no credentials keep the bearer path unchanged: neither the
  mesh nor portal access depends on the key store. The legacy **key provider** is different: the
  old token alone never enables it. It answers only where the operator has set the explicit flag
  of Section 6; an existing install without the flag gets a refusal that names it, and no upgrade
  step sets it. `[P]`
- M-D7-2 covers new surfaces only: the presence path is required for new installs and new
  sensitive actions, while existing installs keep the old path with a warning row. M-D7-3 is an
  operator decision per action, with no global cutover date and no forced re-enrolment. `[P]`
- Never, at any stage: rotate the shared token as a side effect, require the presence path on the
  peer mesh, or move the CA key off its custody host. `[R49]` `[Rsem]` `[P]`
- Rollback: removing credentials never silently destroys the DEK, because the last wrap goes only
  by confirmed DEK loss (Section 5, step 6). A user with zero credentials falls back to legacy
  only if the legacy key is present and the explicit flag is set, otherwise refuses. `[P]`

## 11. Test plan

Each test file lands with the source file it pins; no library version is pinned here.

- Challenges: TTL expiry, single use, replay, wrong `preview_digest`, wrong `user_id`, stale
  `revision`, clock skew at the boundary.
- Assertions: unknown or revoked credential, revoked user, verification flag false, wrong RP ID,
  wrong origin, IP-literal origin, sign-count regression, malformed key.
- Wraps: AAD mismatch across `user_id` / `credential_id` / `wrap_version`, tampered ciphertext,
  substituted wrap from another user, and a PRF-less authenticator that must not silently take
  the PRF path. Two ceremonies with different challenges unwrap the same DEK; a PRF-less
  credential is refused as the recovery credential; revoking the last wrap is refused without
  recovery or a confirmed DEK loss.
- Arming boundary: a record forged by a same-user process is ignored; consumption re-checks the
  result, challenge, digest, expiry and single use; no boundary means refusal.
- Cross-host and CA: the shared name accepted on two hosts, a different host name refused, a leaf
  without the DNS SAN refused, an off-roster SAN refused at sign time, pin mismatch still refused,
  and an origin on an unlisted port or over plain HTTP refused.
- `KeyProvider`: new install refuses via exception / absent mode, legacy mode needs token and
  flag, no implicit default, and every consumer refuses on denial.
- Spend arming and migration: a preview edit or expiry invalidates, a second use refuses, success
  arms exactly one preflight, and the bearer suite passes unchanged with the flag off.
- Determinism: a fake in-process authenticator, no hardware, no network, no wall clock.

## 12. Open questions for the operator

1. Which stable shared name, and who owns its resolution on each host? `[P]`
2. Is it inside a registrable domain the fleet controls, or a `.local`-style name? `[P]`
3. Is one roaming key enough, or is a second held off-site? `[P]`
4. All authenticators lost: sealed recovery code, or accepted DEK loss and re-enrolment? `[P]`
5. Attestation policy: accept "none", or require vendor attestation for the roaming key? `[P]`
6. Where does the verifier run -- a separate account on the same host, or a separate host? The
   answer names the arming record's boundary (Section 7); the operator's own account does not
   qualify. Doc 71's Level 1 gate requires an isolated signer and a seed-free server. `[R71]`
7. Which actions become presence-required first: spend arming only, or Class-3/4 from doc 70's
   portal table? `[R70]`
8. Is the browser the only relay, or is a headless-host fallback required? Doc 51 leaves "single
   sentinel per machine vs fleet-wide approval service" open. `[R51]`
9. Re-key the DEK on every revocation (forward secrecy) or only on recovery (convenience)? `[P]`
10. Do these rows land in the HMAC-chained audit log that doc 49 still lists as not implemented,
    and who signs off additions to the CA SAN allowlist? `[R49]` `[P]`
