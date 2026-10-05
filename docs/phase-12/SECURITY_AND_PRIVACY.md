# Brief §12 — Security & privacy architecture

The project claims privacy-preserving AI, and the brief gives that claim its own phase. This
document maps each requirement to the control that meets it, the code, and the test that checks it.
Most data-protection controls were built in Phase 2 ([ARCHITECTURE §4–5](../phase-2/ARCHITECTURE.md)).
§12 added five things:

1. encryption of the lecture text itself;
2. a classified inventory of all stored data;
3. enforcement that AI processing stays local;
4. tenant isolation;
5. the learner's own data: export and deletion.

## 1. Data protection

| Brief item | Control | Where | Tested by |
|---|---|---|---|
| Password hashing | PBKDF2-SHA256, salted; rehashed at sign-in when the cost changes | `platform_core/security.py` | `test_passwords_and_tokens` |
| Encryption in transit | TLS at the gateway (`COMPANION_TLS=1`, self-signed certificate from `tools/make_cert.py`), HSTS when on; services listen on 127.0.0.1 or a private container network | `services/gateway`, `launcher.py` | `test_gateway_security_headers_and_unknown_routes` |
| Encryption at rest | AES-256-GCM, keys derived by HKDF per purpose. **New in §12:** lecture transcripts, study kits and notes (key `lecture`), encrypted on write and decrypted on read by the database layer | `platform_core/crypto.py`, `db.py`, `storage.py` | `test_lecture_text_and_study_kit_are_encrypted_at_rest`, `test_messages_and_uploads_are_encrypted_at_rest`, `test_s3_object_storage_is_encrypted` |
| Secure session management | HttpOnly SameSite cookies, Secure under TLS; 15-minute access tokens; refresh rotation with reuse detection; logout, disabling and moving an account revoke sessions | `services/users` | `test_refresh_tokens_rotate_and_reuse_revokes_the_session`, `test_disabled_accounts_are_signed_out` |
| JWT/session security | RS256, signed only by the users service, verified by every service; issuer, audience and expiry checked | `platform_core/security.py`, `auth.py` | `test_expired_access_token_is_rejected`, `test_gateway_never_shares_one_users_session_with_another` |
| RBAC | learner < instructor < admin, permissions cumulative; instructors can now create courses | `platform_core/auth.py` | `test_role_based_access`, `test_organisations_keep_their_users_courses_and_content_apart` |
| Input validation | Pydantic models with lengths and patterns on every body; unknown share permissions and items refused | all services | throughout, e.g. `test_nobody_passes_on_more_than_they_hold` |
| File validation | uploads identified by their contents (not their extension), probed with ffprobe or pypdf, size-limited, fingerprinted | `companion/ingest.py` | `test_media_is_validated_by_its_contents`, `test_bad_pdfs_are_refused_at_upload` |
| API rate limiting | token buckets at the gateway for sign-in, uploads and the API | `services/gateway` | `test_rate_limiter` |
| Audit logging | hash-chained per service; now also data export, account deletion, organisations and account moves | `platform_core/audit.py` | `test_audit_chain_detects_tampering`, `test_security_events_are_audited` |
| Access control | per-lesson grants with items and permissions (§10), checked server-side on every request, **and never across organisations** | `services/learning/store.py` | `test_collab.py`, `test_privacy.py` |

## 2. AI privacy: processing stays local

```
User data → Local processing → Local Whisper → Local embeddings → Local vector DB → Local Ollama
```

Every stage was local by default. It wasn't *enforced*, though: setting `COMPANION_OLLAMA_HOST` to an
outside API would have quietly sent lecture text there. Now:

- **The rule.** A model host must be loopback, a private or link-local address, or a single-label
  name (a container on the deployment's private network). See `privacy.is_local`.
- **What happens to any other host.** The provider reports it as unavailable, so the platform falls
  back to its offline engine, and a direct call raises an error rather than sending anything.
- **The exception.** Only `COMPANION_ALLOW_REMOTE_AI=1` permits a remote host, for a deliberate
  setup.
- **Transparency.** The **Privacy** page (`#/privacy`, `GET /api/system/privacy`) shows every learner
  where each stage runs and whether it is local.

Whisper's model files can be downloaded once from ModelScope. That fetches model weights, not
anyone's data.

## 3. Privacy model: the six classes

[`platform_core/privacy.py`](../../platform_core/privacy.py) lists every table of every service, and
every other store, with its class, what it holds, how it's protected and what deletes it. The
Privacy page renders that list. `test_every_stored_table_is_classified` runs the platform through
its features, then fails on any database table missing from the inventory.

| Class | Holds | Examples |
|---|---|---|
| **User data** | who a learner is | `users`, `sessions`, connections, blocks |
| **Lecture data** | what a learner brought | `lessons` (transcript encrypted), uploads (encrypted), the search index |
| **Generated data** | what AI and study produced | questions, cards, answers, schedules, explanations (encrypted), study time |
| **Shared data** | what learners exchange | shares, groups and courses, lecture chats and messages (encrypted) |
| **System data** | what runs the platform | organisations, the job queue, keys, logs |
| **Audit data** | security events | `audit_log` in each service: metadata only, never content |

**Not encrypted, deliberately:** quiz and flashcard text, schedules, and the vector index's
passages. They are derived from the lecture and protected by access control and the server's
disks, not by field encryption. Encrypting the index would stop the vector database searching it.
This is the main remaining gap if the brief's "encryption at rest" is read as *every* derived
field.

## 4. Tenant isolation

```
University A ── users ── courses ── content        University B ── users ── courses ── content
```

**Organisations.** These are the `tenants` table in the users service. Learners without a code
belong to *Independent learners* (organisation 1, where all earlier accounts are).

**Joining and managing:**
- A learner joins an organisation by entering its **join code** at sign-up. Codes aren't
  case-sensitive, and only their SHA-256 is stored.
- An administrator creates organisations and rotates their codes in *Admin → Organisations*.
- An administrator can move an account to another organisation. That ends its sessions and its
  connections and memberships in the old one, and its own lessons move with it.

**The organisation is enforced in each layer:**
- **Token:** the `tenant` claim travels with every request.
- **Users:**
  - people lists, search, username lookup and profiles only ever return the same organisation;
  - connection requests across one return 404;
  - `/internal/connected` is false across organisations, so messages and direct shares are
    impossible.
- **Groups and courses:** these belong to an organisation, and an outsider gets 404 to list, open or
  join them. Courses (`kind = course`) are created by instructors and listed first.
- **Content:** lessons carry their organisation. `Access.grant` refuses any grant to someone in
  another organisation, even from a share row that somehow points there. The test forges such a
  row and checks it is refused. If the users service can't confirm a learner's organisation, shared
  access is refused (fail closed); a learner's own lessons are unaffected.

**Limits.** The platform administrator is global: one installation, one operator. Organisation
administrators are not implemented. All organisations share one master key and one set of
databases. Isolation is enforced in the application, not by physically separate stores.

## 5. Your own data

**Download** (`GET /api/me/export`, *Profile → Your data*). This produces one JSON file with
everything every service holds about you, decrypted:

- account, sessions, connections, blocks and groups;
- your lessons, including their transcripts, study kits, questions and cards;
- your answers, schedules, reviews, explanations and study time;
- shares you made and received;
- your lecture chats, group messages and private conversations, with their lesson references.

**Delete** (`DELETE /api/me`, password required):

- **What goes:**
  - your lessons, with their files, search index and everyone's progress on them;
  - your progress on other people's lessons;
  - every share you made or received, and shares to groups you owned;
  - those groups themselves;
  - everything you wrote in chat;
  - your sessions, connections, blocks and the account itself.
- **What stays:** messages other people sent you stay with them.
- **Order:** the other services go first. If one can't be reached, nothing is deleted from the
  account, and you can try again.
- **Administrators:** the only administrator can't delete their account.
- **The audit log** keeps the security events that name the account (who, what and when, never
  content). Its hash chain can't be edited, and a record of, for example, sign-ins is kept for
  security.

## 6. Tests and live check

[`tests/test_privacy.py`](../../tests/test_privacy.py) has 7 tests:

- ciphertext on disk;
- every table classified;
- local-only AI, including the refusal of remote hosts;
- the brief's two-university isolation, end to end;
- export;
- deletion across services;
- the last administrator.

Live run on the multi-process platform (ports 8200–8205, Chromium):

1. An administrator created University A and B. The join codes were shown once.
2. Alice and Carol joined A and Bob joined B. Alice's people list showed only Carol, and searching
   for Bob found nobody.
3. Alice, made an instructor, created the course *Networks 101*. Carol saw it marked as a course;
   Bob didn't see it at all.
4. The Privacy page showed all five processing stages ✓ local, and the six data classes.
5. Carol downloaded her data and deleted her account, and her sign-in then failed.

Two problems found on the way were fixed:
- the organisation short-name field used a `pattern` attribute that current browsers reject as an
  invalid regular expression;
- the inventory claimed deleted accounts are pseudonymised in the audit log. They aren't, and the
  text now says what happens.

There were no console errors (apart from the walkthrough's own expected 409 when re-registering
the admin), and no horizontal overflow at 390 px.

**Not done:**
- master-key rotation (encrypted values carry no key id yet);
- organisation-level administrators;
- TLS with a real certificate (the platform generates a self-signed one).
