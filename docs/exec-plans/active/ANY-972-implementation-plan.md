# ANY-972 — Qualify OpenSSL updates in the production API image

December 8, 2026 update. Qualify the normal API build with the supported Trixie system update now. `trixie-security` accepted OpenSSL `3.5.10-1~deb13u1` on December 4. Debian marks CVE-2026-124709 and CVE-2026-121482 fixed in that revision. This satisfies the early recheck trigger ahead of the December 9 checkpoint. [Debian acceptance](https://tracker.debian.org/news/1832538/accepted-openssl-3510-1deb13u1-source-into-stable-security/) · [CVE-2026-124709](https://security-tracker.debian.org/tracker/CVE-2026-124709) · [CVE-2026-121482](https://security-tracker.debian.org/tracker/CVE-2026-121482)

The December 7 Security CI build on `d82fe913` installed `openssl`, `libssl3t64` and `openssl-provider-legacy` at `3.5.10-1~deb13u1` via the existing apt upgrade in the normal production recipe. This verifies package uptake in CI. Use the normal recipe and the existing Python base pin for the supported candidate. Full qualification still requires an immutable candidate digest, both import orders with live TLS, provider and native-library evidence, and a fresh same-database scan pair against the retained baseline. Record the deployed digest before any rollout approval. Psycopg 3.3.4 still supplies a private OpenSSL 3.5.4 copy and needs an independently qualified wheel. [Security build log](https://github.com/gushinets/payments-portal/actions/runs/47865785624/job/146791608195) · [CI artifact](https://github.com/gushinets/payments-portal/actions/runs/47865785624/artifacts/16081400841)

[Issue](https://linear.app/paveldik/issue/ANY-972) · [ANY-674 owner discussion](https://linear.app/paveldik/issue/ANY-674#comment-7545d4a8-12d3-4891-8810-28189cc80945)

## 1. December 3 baseline and supplier evidence

Team main `6e9546197da976e39b0994aea6d60dad53a7c76e`, Security [run 47092611431](https://github.com/gushinets/payments-portal/actions/runs/47092611431), [artifact 15710967594](https://github.com/gushinets/payments-portal/actions/runs/47092611431/artifacts/15710967594). The artifact ZIP SHA-256 is `7290550ba4f799a068d288bb3cad5bdfa674babb6e6e1483ac73aa02be88d35e`. Final CI image `sha256:569de25c19df5e1d61444e5d4413afc6d5bfe98ce3195943e94a81b8552bf6e9`, built base stage `sha256:5838839fdb09fb3cdcfc4d2af7a44ddae2fe421f737078e68b5462acd77d8385`. The official Python base index is pinned at `sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b`. CPython 3.12.16 runs as app. Trivy 0.72.0 used DB schema 2 updated December 2 at 19:16:36 UTC. Enforcement was skipped.

| Runtime consumer | Supply and native linkage | Compatibility evidence required |
| --- | --- | --- |
| Python `_ssl`, `_hashlib`, openssl CLI and checksum executables | Trixie `openssl`, `libssl3t64`, `openssl-provider-legacy` 3.5.9-1~deb13u1. Standard SONAMEs in `/usr/lib/x86_64-linux-gnu`. Python reported OpenSSL 3.5.9. | Map both system objects, default provider, SHA-256, stored PBKDF2-HMAC-SHA256 password and actual HTTPX trust behavior. |
| Provider and engine modules | Installed legacy.so and afalg/loader_attic/padlock engines can be loaded explicitly. CLI reported only default provider active. | Track module origin, hash and loaded status. Enable legacy only for a demonstrated consumer. |
| Psycopg binary 3.3.4 | Both extensions need private libpq-2be5f14a.so.5.18 via $ORIGIN/../psycopg_binary.libs. Private libpq and LDAP need libssl-4a840876.so.3 and libcrypto-e7530dde.so.3, OpenSSL 3.5.4. | Verify actual loaded objects in both import orders with live PostgreSQL, SCRAM and certificate-verified TLS. Keep wheel search paths. |
| Builder only | Locked uv 0.12.7 wheel-only sync in a separate stage; production gets the venv and excludes pip/ensurepip. | Inventory builder separately. Preserve ANY-742/744 install policy. |

On December 3, Debian listed both targets as vulnerable in Trixie stable and security, while Sid 3.6.5-2 included the fixes. Trixie backports had no OpenSSL source package. The December 8 update above records the supported delivery and qualification steps.

The published Psycopg 3.3.9 cp312 manylinux amd64 wheel (SHA-256 `a99f0b9a19ed7a56bf5d6776456b8f15f5364db8853b0f5d184db394a45c391d`) embeds OpenSSL 3.5.9, below the 3.5.10 target-fix boundary. For a qualifying wheel inspect distribution hash, ABI, glibc tag and embedded DSOs first. Change only the exact binary pin in apps/api/pyproject.toml and regenerate apps/api/uv.lock via `npm run lock:api`; run `npm run lock:check:api` and `npm run sync:api`. No switch to Sid, custom OpenSSL, source-built Psycopg, symlink substitution or relaxed installation policy. [Psycopg releases](https://www.psycopg.org/psycopg3/docs/news.html)

CVE-2026-124709 involves a QUIC server, and CVE-2026-121482 involves CMS/PKCS#7 verification with CRL checking. Neither specific Portal caller was established. Preserve 124709's scanner High and upstream Low ratings. Track the 13 additional CVE-2026 IDs individually for each copy. Upstream identifies 3.5.10 for 107494 and 84785 (QUIC), 120666 (AES-SIV), 107496, 35190, 84786, 95691, 95692, 107493, 88822 and 88823. A released 3.5.10 fix for 121481 (EVP_EncodeBlock) and 95690 (DTLS) was not established. A Debian backport requires explicit per-ID patch evidence. [Upstream register](https://openssl-library.org/news/vulnerabilities-3.5/)

## 2. Image and platform qualification

Use a fresh isolated codex worktree from fetched team main, coordinating lockfile changes. Record the deployed registry manifest, platform child digest, source, base and lock hashes before rollout; retain the immutable rollback image. The CI image is not deployment attestation. This qualification covers linux/amd64 exclusively. The inspector accepts little-endian ELF64 e_machine 62. Obtain the operator's platform list. A different platform needs separately scoped readelf -h/-d/-V inspection, verified machine/SONAME/NEEDED/search paths and native runtime/scan tests before rollout to that platform.

From the Linux/WSL worktree root on D:, build the control or qualified candidate with:

```sh
docker build --pull --no-cache --platform linux/amd64 --target production \
  -f apps/api/Dockerfile -t any972-api:candidate .
docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}}' any972-api:candidate
```

For each immutable image use the read-only component inspection invocation in .github/workflows/security.yml. Freeze a reviewed expected JSON file under ignored .harness/any972/expected/ before running the live verifier. Source paths and hashes from retained trusted image inventories or verified vendor package/wheel contents. Do not derive expected hashes from the process under test.

| Manifest field | Required contents |
| --- | --- |
| schema, image_id, platform | 2, exact immutable image ID and linux/amd64 |
| families.system, families.wheel | Each contains intent (baseline, retain or update), package revision (wheel distribution version for wheel) and full OpenSSL version string. Retain uses previous approved bytes. |
| roles | system_ssl, system_crypto, wheel_ssl, wheel_crypto, wheel_libpq. Each has path, soname and lowercase sha256. Use canonical absolute paths. |
| libpq | Integer build and runtime versions from the verified wheel. |
| providers | Array of approved optional loadable modules, each with path, sha256 and family. |
| active_providers | Sorted, unique provider names expected in each default context (`system` and `wheel`) following normal TLS use. Review these names against the approved configuration before running. The retained control and local candidate expect `["default"]` in each family. The installed system `legacy` module remains inactive in ordinary operation. |

For retained schema-1 artifacts, preserve the original manifest and report. Create a schema-2 copy of the manifest with the reviewed active-provider names and the original image, library and module identities.

## 3. Fixture verification

Run against both immutable images. The original one-argument PostgreSQL verifier remains available. The opt-in fixture creates its own internal network, DNS aliases, ephemeral TLS and trust material, disposable PostgreSQL 18.4 server and HTTPS server. The published server certificate for each has only its correct DNS SAN. Neither port needs host exposure. The production API, migration and probe clients receive only public CA files and synthetic credentials. Use the existing app identity, dropped caps and no-new-privileges. Discard the fixture on any exit.

Preload the peer once while registry access is available. For an offline run, confirm that its exact digest is already cached with `docker image inspect` before starting. The fixture uses `--pull=never`.

```sh
PG_IMAGE='postgres:18.4-alpine3.22@sha256:774521500f4c22761b25a6bdb772a0a3c2e8dd32468210bdad9231c5752ea398'
docker pull --platform linux/amd64 "$PG_IMAGE"
test "$(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$PG_IMAGE")" = linux/amd64 || exit 1
sh security/trivy/verify-api-runtime.sh "$IMAGE"
mkdir -p "$PWD/.harness/any972/tmp"
export TMPDIR="$PWD/.harness/any972/tmp"
sh security/trivy/verify-api-postgres.sh "$IMAGE" --openssl-contract "$EXPECTED_JSON"
```

The orchestration owner mounts scripts in /probe, trust at /run/any972/{ca,untrusted-ca}.pem and the expected inventory at /run/any972/expected.json. All clients use the local fixture. Kernel, LBX source and LBX account pools must each get 200/ok from https.any972.test:8443/health, reject the independently untrusted issuer and reject reachable wrong-https.any972.test specifically for hostname mismatch. The native worker runs fresh ssl-first and psycopg-first processes, performs HTTPS and real PostgreSQL queries, verifies pg_stat_ssl, the mapped library identities/bytes and each already-loaded crypto DSO version. Prove a known digest and compatibility with the synthetic baseline password.

Require `linux/amd64` from the exact-digest cache check. In each worker, enumerate providers in each loaded libcrypto's default context while the TLS connections are open, using `OSSL_PROVIDER_do_all` before any availability probe or explicit provider load. Report the exact reviewed active names beside the installed module identities. An extra active provider fails qualification even if its module is installed and matches the expected hash. The installed-module check and a separate explicit legacy compatibility check have their own results.

Pass the same explicit production DATABASE_URL with sslmode=verify-full, sslrootcert=/run/any972/ca.pem and connect_timeout=5 to Alembic and the actual default API command. Require upgrade head, downgrade base, upgrade head on the disposable database, live/ready responses, non-root UID and PID 1 restrictions. Repeat with the wrong CA and the reachable wrong-pg.any972.test alias. Require online Alembic failure and a nonzero default API exit. Check its bounded startup log for the expected certificate error between Uvicorn's startup-wait and startup-failed events. Reject a startup-complete or listener log event even if the API exits before the first HTTP probe. Missing or truncated startup evidence fails the check. Require trusted success again. No normal production migration is introduced.

Machine results contain only bounded status, normalized checks, identity, platform, UID, ordered approved library evidence and cleanup outcome. Never retain raw diagnostics, full inspect, request headers, keys or DSNs. Use 5-second peer connections, a direct HTTPS readiness connection to the local peer, bounded readiness/migration waits and a 10-minute side deadline. Cleanup uses invocation-owned resources, bounded removal attempts that continue after individual failures, and final container and network inventory checks. An interrupted or partial report is a failure.

## 4. Comparable scans and release evidence

From the same root use security/trivy/compare-api-openssl.py:

```sh
python3 security/trivy/compare-api-openssl.py "$BASELINE_ID" "$CANDIDATE_ID" \
  --baseline-base "$BASELINE_BASE_DIGEST" --candidate-base "$CANDIDATE_BASE_DIGEST" \
  --baseline-source "$BASELINE_SHA" --candidate-source "$CANDIDATE_SHA"
```

Use one refreshed DB; check its hash, scanner binary and policy hashes on both sides. Raw vuln/secret JSON lives only under ignored .harness/any972, under private staging. Run the existing `python3 scripts/repo.py trivy redact REPORT_DIR` before promoting any reports. Both expected image IDs, report coverage and absence of sensitive fields must validate before publishing the redacted pair; hash the final sanitized bytes. Keep image/base/source identities, DB metadata, scanner metadata and policy hashes in separate provenance. Retain the report-only policy and exceptions. Record per-CVE/per-copy repair, reclassification, omission or unresolved status, and retain separate native evidence.

## 5. Acceptance, rollback and status

Focused contract tests in apps/api/tests cover native inventory and both import orders, HTTPS failure causes, fixture orchestration/cleanup, real Docker integration, and synthetic-secret report redaction. Invoke the opt-in test with ANY972_TEST_IMAGE and ANY972_EXPECTED_JSON. Retain test_deployment_contract.py, test_production_image_build_readiness.py and test_api_health_system.py. Run focused iterations, then the broadest supported npm run check with the isolated test DB. Reuse valid evidence and record any environment limitation.

Reject an incomplete certificate, mapping, package, rollback, migration, isolation, password or redaction gate. Retain the prior immutable API/migration image for restore. Roll back by digest and revert only the scoped base pin or manifest/lock change, then verify DB TLS and health. No production schema or data rollback. Preserve contour isolation, verified TLS, Python 3.12, Trixie and non-root PostgreSQL-backed service. Web/Alpine, Caddy, the PostgreSQL server image and unrelated advisories are out of scope.

A later PR follows ANY-972 - <concrete summary>, links the issue and supplies actual validation, residual findings and rollback identity. Draft PR stays In Progress; non-draft moves to In Review. Merge of the completing PR or manual completion without a PR goes to Ready for Acceptance. Done belongs to the accepting human. A verifier-only or partial change does not complete ANY-972.

## Continuation plan

Continue the existing reviewed worktree. Compare the dirty file hashes against the independent review and check overlap with fetched team main. Refresh the official Debian package indexes and inspect the released Psycopg binary wheel independently. Qualify any supported fix by library family using the existing fixture and Trivy comparator. Reproduce the prior PostgreSQL failures and rerun the canonical PostgreSQL partition with unbuffered worker logs. Record supplier blockers, verified results and local rollback identity here.

### Supplier refresh, 2026-12-03T18:37:10+03:00

The existing `codex/any-972-openssl` worktree and fetched `origin/main` both resolve to `6e9546197da976e39b0994aea6d60dad53a7c76e`. All 12 dirty file hashes matched the independent review before this plan update. No overlapping changes arrived from main.

The official amd64 Trixie index lists `libssl3t64`, `openssl` and `openssl-provider-legacy` at `3.5.9-1~deb13u1`. Their SHA-256 values are `ffefb9af363e0e4592251b2533eb06453c8e470f7772e40263c4b2129251a6d5`, `faf53a993766c81f94f35b6a31202f0dcd936e1529791790a393aa59f41c0993` and `67c70904c8d494b4631e136a6bdb692cbb44515757d63c55e7bd1d2016f9f09f`, respectively. Trixie security lists the three packages at `3.5.7-1~deb13u3`. Neither the amd64 updates nor backports main index lists these packages. Debian explicitly lists both target CVEs as vulnerable at both Trixie revisions. [Trixie index](https://deb.debian.org/debian/dists/trixie/main/binary-amd64/Packages.xz) · [Security index](https://deb.debian.org/debian-security/dists/trixie-security/main/binary-amd64/Packages.xz) · [Updates index](https://deb.debian.org/debian/dists/trixie-updates/main/binary-amd64/Packages.xz) · [Backports index](https://deb.debian.org/debian/dists/trixie-backports/main/binary-amd64/Packages.xz)

Downloaded the official PyPI wheel independently in memory and verified its SHA-256. `psycopg_binary-3.3.9-cp312-cp312-manylinux2014_x86_64.manylinux_2_17_x86_64.whl` matches `a99f0b9a19ed7a56bf5d6776456b8f15f5364db8853b0f5d184db394a45c391d`. ELF metadata confirms private `libpq-e9b5c9ac.so.5.18` needs `libssl-6a9b88ec.so.3` and `libcrypto-3a0647ea.so.3`. Private SSL needs the same private crypto. The crypto binary reports `OpenSSL 3.5.9 29 Sep 2026`. No official target backport to that wheel was established. [PyPI distribution](https://pypi.org/project/psycopg-binary/3.3.9/#files) · [Psycopg release notes](https://www.psycopg.org/psycopg3/docs/news.html)

| CVE | Family | Baseline version and status | Candidate version and status | Fix evidence | Remaining action |
| --- | --- | --- | --- | --- | --- |
| CVE-2026-124709 | Debian system | 3.5.9-1~deb13u1, vulnerable | Unavailable in supported Trixie suites | Debian lists Trixie as vulnerable and Sid 3.6.5-2 as fixed. [Tracker](https://security-tracker.debian.org/tracker/CVE-2026-124709) | Qualify a supported Trixie fix or explicit backport. |
| CVE-2026-121482 | Debian system | 3.5.9-1~deb13u1, vulnerable | Unavailable in supported Trixie suites | Debian lists Trixie as vulnerable and Sid 3.6.5-2 as fixed. [Tracker](https://security-tracker.debian.org/tracker/CVE-2026-121482) | Qualify a supported Trixie fix or explicit backport. |
| CVE-2026-124709 | Psycopg wheel | 3.3.4 / OpenSSL 3.5.4, in affected range | Released 3.3.9 / 3.5.9 is in the affected range | Upstream fixed boundary is 3.5.10. [Advisory](https://openssl-library.org/news/secadv/20261117.txt) | Wait for a qualifying wheel and inspect its embedded DSOs. |
| CVE-2026-121482 | Psycopg wheel | 3.3.4 / OpenSSL 3.5.4, in affected range | Released 3.3.9 / 3.5.9 is in the affected range | Upstream fixed boundary is 3.5.10. [Advisory](https://openssl-library.org/news/secadv/20261124.txt) | Wait for a qualifying wheel and inspect its embedded DSOs. |

No qualifying partial update was identified. The control image `sha256:6dd1bcbefdc6b90335d47e4cc1e2c2e1e6baa65e899c3e0cbc73204ce47998be` is the immutable local comparison and rollback reference. Obtain the actual deployed registry digest separately before a production rollout. Candidate verification and same-database before/after scans are pending supplier delivery. Proposed checkpoint December 9, 2026, with an earlier recheck when Debian publishes a relevant Trixie fix or Psycopg publishes a new wheel.

The retained local control resolves to amd64 manifest `sha256:fe00bd99c406dd555eb222e194bb562e0e48e68f56757ee3138672a0544a90e5`. The reviewed expected manifest has SHA-256 `39ac2a26f4adefcb4bc3b5f3b1a19593c2f6b8e421a1d4b5913ffccf4a77fa31` and the retained successful native/TLS report has SHA-256 `2c9d4ac317029cae4ddb589cfe846a5c329e6d3a9e4d34d6fa1d6a3bc99d61c2`. The independent review confirmed 133 focused cases and a separate real control-image run. Those results are reusable because the reviewed verification source is byte-for-byte identical.

### PostgreSQL continuation

The previous interrupted Windows run retained partial worker logs. The workers had reached roughly half to three-quarters of their cases, and the commercial-mapping shard already showed failures. The focused Windows reproduction completed with 24 passed, 1 skipped and 3 failures. All three failures were `AttributeError` on `os.geteuid` in the unchanged commercial-mapping tests. This API is POSIX-specific. The follow-up canonical PostgreSQL run uses the repository's existing Linux development target with locked Python dependencies, image `sha256:ca5bc059a5a9ef0376e6e7e73ae98db9010232878ff9122a8367fa68333c42b3`, and the worktree's disposable PostgreSQL server. The source bind is read-only and worker logs are written to ignored storage on D:.

The first Linux collection attempt failed because pytest could not truncate an unlinked temporary file on the Windows bind mount. Moving only the ephemeral pytest temp directory to container RAM resolved collection. The canonical four-worker PostgreSQL run then completed all 1,428 cases with **1,359 passed, 68 failed and 1 skipped**. Fifty-eight failures were `PreflightCleanupPending` and ten were billing/source or command assertion failures. The previously failing `test_real_clients_publish_queryable_immutable_simulated_row` passed by itself in the same Linux image. The full report is retained under ignored `.harness/any972/linux-postgres/api-tests/api-postgres-f31cac3f95534823a2ade91c33004152/`. The suite did not pass. No application source or platform test was changed for this investigation.

Serial execution from the Windows-mounted checkout recovered 53 of the 68 cases. Thirteen of the remaining failures were preflight cleanup timeouts and two involved commercial-mapping subprocess deadlines. All 15 passed in 29.71 seconds from a byte-for-byte Git archive of team main extracted into Linux RAM, with the same development image and PostgreSQL server. This implicates source-file access through the Windows bind mount, with identical application and PostgreSQL test files on both sides. The final rerun stages team main plus the checked dirty-file overlay in RAM. Its reports and the reproducible input archives stay under ignored `.harness/any972/linux-postgres/` on D:.

The final canonical Linux PostgreSQL partition exited 0 with **1,427 passed, 1 skipped and 0 failures** across four workers. The skip requires the separately prepared paired Kernel checkout (`ANY766_KERNEL_ROOT`). This completes the local PostgreSQL partition. Reuse the earlier passing generation, architecture, lint, install-policy, web build, component and fast API evidence for the unchanged inputs. Browser E2E and final-head remote CI remain outside this local result.

The team-main input archive SHA-256 is `5d917a085a41269f33716191f47809daa4107e94ef4a5473f9eb175abf3fb612`; the reviewed-file overlay SHA-256 is `b5b3644598ccb05ab94b93555b574223c1878597bf5d2259058c454011053cc6`. The overlay contains the unchanged verifier source and tests plus the execution plan snapshot. Later plan text and the documentation index do not affect the test inputs. The final merged JUnit report is retained at `.harness/any972/linux-postgres/ram-run/api-tests/api-postgres-aa47e16332b34275b977aea959bca19a/junit.xml`, SHA-256 `6c652196e9735752ca6d9cf2277645e2451f796a7f70a54ab688ec0ec3a7d90e`.

## 6. December 3 local verification

The verifier and scan comparator are implemented. The fresh amd64 control built from team main has image ID `sha256:6dd1bcbefdc6b90335d47e4cc1e2c2e1e6baa65e899c3e0cbc73204ce47998be`. The control matched the five expected native library hashes and the installed legacy provider from retained baseline evidence. Both import orders passed while verified HTTPS and PostgreSQL connections were open. The actual API and Alembic paths passed the trusted case, rejected both certificate failure cases and passed the trusted recheck. Cleanup passed.

The comparator's redaction, publication and identity checks passed synthetic regression tests. Local Docker confirmed distinct index, platform manifest and configuration digests. Candidate verification, the real two-image Trivy comparison and deployment attestation remain open. The latest supplier check still found Trixie OpenSSL 3.5.9-1~deb13u1 and Psycopg 3.3.9 with embedded OpenSSL 3.5.9.

Local checks passed for 133 focused verifier and scan cases, 77 deployment and health cases, and one opt-in Docker integration case through the shell entry point. The existing final-image packaging and runtime verifier also passed.

The canonical check passed documentation, generation, architecture, API lint, install-policy checks, web boundaries, web lint, 562 web component tests and the web production build after limiting Vitest to two workers on this host. The fast API partition recorded 2,738 passed and 53 skipped. The full PostgreSQL partition was stopped locally after nearly 12 minutes without a completed worker report. All 13 focused PostgreSQL migration regression cases subsequently passed and the isolated database was stopped. Browser E2E was outside this run.

## 7. Immediate system-library experiment

The December 3 continuation keeps the [December 9 official-package checkpoint](https://linear.app/paveldik/issue/ANY-972#comment-e65d4f32-c69b-48e7-afb5-9fc7613cee20). Team main and the task HEAD are both `6e9546197da976e39b0994aea6d60dad53a7c76e`. Debian still lists both target CVEs as vulnerable in Trixie stable and security. The upstream 3.5.10 security release explicitly lists both fixes. [Upstream release](https://github.com/openssl/openssl/releases/tag/openssl-3.5.10)

Add `apps/api/Dockerfile.openssl-experiment` and update this plan. Build 3.5.10 using the verified Trixie packaging recipe, preserved Debian patches and multiarch build settings, a pinned Python slim-Trixie builder and dated signed Debian package indexes. Export the three local runtime packages and separate provenance from the builder. Install them through dpkg into the retained production control and return to the existing app user. Preserve Debian trust paths, library SONAMEs and provider placement. The package revision identifies the local upstream build. Keep the existing Psycopg wheel and its private libraries.

Qualify amd64 package consistency, provider compatibility, both native load orders, outbound and DB TLS, API startup, migration and non-root behavior with the current verifiers. Derive expected hashes from independently exported package bytes and the reviewed wheel inventory. Compare immutable images with the existing Trivy comparator and one fresh DB. Assess any scanner discrepancy against the source fixes and the mapped binaries. Run the PostgreSQL partition with verified Linux RAM staging. The rollback is the existing immutable control image. The production Dockerfile remains the default, and production adoption of custom packages is outside this experiment.

The supplier refresh at `2026-12-03T19:39:07+03:00` reconfirmed all four Trixie indexes and the published PyPI amd64 wheel SHA-256 from the earlier table. OpenSSL release tarball SHA-256 `809c73022dfbda5dc7c6c6908cb838d59cbbace61c02f4e6b5cbf0b3c456ca03` matches the published checksum and GitHub asset digest. The detached signature validated against primary fingerprint `B146647E45A7B33947AB226B2A2C87D161692D40` and signing subkey `C46ED3F2CBEFDA1FDAADA44264ED7B1DCCE71CB2`. The Debian packaging archive has SHA-256 `7d5158a87cd24641316b050de419be4ebddb1f180afd7ebaa3bc990036c38ec6`, matching the Debian source descriptor. [Official OpenSSL downloads and signing fingerprint](https://openssl-library.org/source/) · [Debian source descriptor](https://deb.debian.org/debian/pool/main/o/openssl/openssl_3.5.9-1~deb13u1.dsc)

From the worktree root stage the verified upstream tarball as `$SOURCES/openssl-3.5.10.tar.gz` and the Debian packaging archive as `$SOURCES/debian.tar.xz`. Use ignored paths on D: for both arguments. Keep the retained baseline tag bound to its documented immutable ID before building.

```sh
test "$(docker image inspect --format '{{.Id}}' any972-api:control)" = \
  sha256:6dd1bcbefdc6b90335d47e4cc1e2c2e1e6baa65e899c3e0cbc73204ce47998be || exit 1
docker build --platform linux/amd64 -f apps/api/Dockerfile.openssl-experiment \
  --build-context api_runtime=docker-image://any972-api:control \
  --build-context "openssl_sources=$SOURCES" --target openssl-artifacts \
  --output "type=local,dest=$PACKAGES" .
docker build --platform linux/amd64 -f apps/api/Dockerfile.openssl-experiment \
  --build-context api_runtime=docker-image://any972-api:control \
  --build-context "openssl_sources=$SOURCES" --target candidate \
  -t any972-api:openssl-3.5.10-self-tested .
```

Debian's seven patches applied in the first attempt and its recipe selected the amd64 multiarch paths, standard SONAMEs, zlib/zstd and the Debian provider configuration. The runtime package set excludes the separate FIPS package and makes no FIPS validation claim. The original build used `nocheck`. The current recipe runs the Debian `dh_auto_test` phase on the patched build and copies the runtime packages only after the package build and its tests succeed. The exported `dpkg-build.log` records test results and skips, and `SHA256SUMS` covers the log along with the package and toolchain evidence.

The retry built and exported the runtime packages and installed them through dpkg with a clean package audit. Compiler and packaging dependencies live in the builder. The builder used GCC 14.2.0-19, binutils 2.44-3, dpkg-dev 1.22.22, debhelper 13.24.2, glibc 2.41-12+deb13u5, make 4.4.1-2, zlib1g-dev 1:1.3.dfsg+really1.3.1-1+deb13u1 and libzstd-dev 1.5.7+dfsg-1+deb13u1. Full installed versions and Debian build metadata are exported beside the packages in `toolchain.tsv` and `openssl_3.5.10-0+any972.1_amd64.buildinfo`.

| Runtime package, version 3.5.10-0+any972.1 | SHA-256 |
| --- | --- |
| libssl3t64 | `1bdcf912d5366beea93ea31745f1cb4b02649ba4a1e55cf1d06d1777439132aa` |
| openssl-provider-legacy | `e49c37d277fc2bfb06d079a74e498929c9574255495e75bff62e6abc4599721f` |
| openssl | `cf0f55159bddc0184b8c252110d90a883b6e4fad4f115385668b5b8c43077fa4` |

### Self-tested candidate and final December 3 evidence

The December 3 rebuild reported PASS with 4,944 tests across 349 files and 12 file-level skips for platform, configuration or external-suite requirements. All three exported runtime packages match the hashes above. The installed native libraries and the bundled Psycopg bytes also match. The rebuilt image passed the repository packaging and non-root runtime checks and the complete TLS fixture. Both import orders reported only `default` as active in each library family and recorded `legacy` as an installed system module.

| Rebuilt candidate provenance | Identity |
| --- | --- |
| Source revision with the test gate | `67f134682be8c3aba21c3f7f08d59adae01b338e` |
| Reviewed Dockerfile SHA-256 | `dad1f77be75b27fb47d8ba40beeae16fc343b8aefacb2b494767e49dfb07b489` |
| Builder Python image and control's base input | `sha256:5e2bdb1b0d542d5039cffb8181c65930093949194a65c365dfb1b0fe13a4fa5b` |
| Immediate base, scanned control and local rollback image | `sha256:6dd1bcbefdc6b90335d47e4cc1e2c2e1e6baa65e899c3e0cbc73204ce47998be` |
| Docker image index | `sha256:203e9bcabfb524b1316a60261ada8cecd385b2c97a75d1e0e046b9a7fd66c0cc` |
| linux/amd64 manifest | `sha256:76e1909598f47aa07dd2c13af1cb74aba0c835c20dac174369b36ebe0cf74be0` |
| OCI configuration | `sha256:8f5ac97554c03b34f9241a22d2d704f97224a52f44c2f56c826fe60a49c9bdbb` |

The build began from a worktree containing the Dockerfile bytes recorded above. The source and base inputs are corroborated by the build command, retained files and package export. The comparator labels them caller declarations. Docker inspection and export verify the image index, platform manifest and OCI configuration.

The real Trivy 0.72.0 pair completed at `2026-12-03T20:54:11Z` with one database refreshed at `2026-12-03T19:06:34Z`. Both sanitized reports contain 212 finding rows and zero secret findings. Trivy retains `fix_deferred` for both target Debian alerts. The independently reviewed source fixes and mapped system bytes establish the local system-copy result. Psycopg's private copy remains affected. The suite, manifest, runtime and scan evidence is retained under `.harness/any972/human-review/` on D:.

| Rebuilt candidate evidence | SHA-256 |
| --- | --- |
| Exported `packages/dpkg-build.log` | `f15f3135689d24d81be329536d21d0a8139771ae75b22b2b7ea63b095c8056c1` |
| Independently assembled candidate manifest | `64925bec8fb6056fb49c48f05f5364af42e13f15fccff1046568f1ade89bb30b` |
| Candidate runtime report | `24a6f53da7392c51328a92665125324dfafc95882ae0301c53d0f2712850ae27` |
| Control runtime report | `bf77a5b42831c31a21013aaffe625e12fdd361fe4e5f9b5636dcf211f76da95f` |
| Shared Trivy database | `fb32b91ba3c223f4feb2137f001900e37edc285acb9a8717259a898497a3cceb` |
| Sanitized baseline scan report | `2571d0c4b62a1c9b483b5cec358ea43ea518df4a5ba27e9d427469742c924875` |
| Sanitized candidate scan report | `2829954aaba834b2ac36154f8b12c211b6307296cc975eb9ae4407ad0de5cdc5` |
| Scan provenance | `28f35536eec0f876d1758647df5c4f3494941df8518ffae6155414a75e560a69` |

On December 4, both immutable images passed the strengthened startup check and retained the runtime report hashes above. The rerun files are under `.harness/any972/startup-review/`. The package build and scan evidence still apply to the same image identities.

This opt-in experiment remains historical evidence. Use the normal production recipe to qualify the supported package identified in the December 8 update. This local build did not change production images or databases.

### Earlier December 3 experiment with package self-tests disabled

| Earlier candidate identity | Digest |
| --- | --- |
| Docker image index | `sha256:ad917a1579caa8b0fa63381625d72d6a3451ed0444e6f473042ec79139861115` |
| linux/amd64 manifest | `sha256:b323e488ee58b9e5f2f368593fa9a7772273803429284e689b1597b497de4ce9` |
| OCI configuration | `sha256:68039900b580db067297b978d73a3168bad9f7369cb39f2ae6fc41fe42c06b15` |

The earlier candidate passed the existing packaging and runtime fixture with UID 999. Both import orders mapped system OpenSSL 3.5.10 and the same private wheel OpenSSL 3.5.4 and libpq 18.0. The expected manifest was derived from the exported Debian package payloads and the independently reviewed wheel inventory. Its SHA-256 is `535e89e606ee06e01c2f1b0d1e2907305e409f0a59a248b4ae83782eeb3ce4a6`. The runtime report SHA-256 is `64930684deca1d81dc4874c1c3e7d6a084c2e1a5a3f0eb5728ecdb2b31a2388a`. Source Dockerfile SHA-256 is `c15249157eab6b71a57814cfa06582d46de55efeff2ef7112edacc0d7ec03ac3`. Both default and explicitly selected legacy providers loaded successfully. The system configuration and CA bundle hashes matched the baseline. The HTTPX pools, verified PostgreSQL connections and migrations, trust rejection, password compatibility, startup, liveness, readiness and fixture cleanup all passed.

The December 3 provider review reran the full fixture on the same immutable control and candidate images. In both import orders, the system and wheel each reported only `default` as active and the system `legacy` module appeared in the installed inventory. A separate isolated candidate probe explicitly activated `legacy` and verified that the default-only policy rejected it. Cleanup passed on both full runs. Schema-2 evidence is retained under `.harness/any972/provider-review/` on D:.

| Schema-2 evidence | SHA-256 |
| --- | --- |
| Control expected manifest | `b6436adaf06478ee41ae36bd97ca6bfc6af53218207798246b2ace76c7c60723` |
| Control runtime report | `bf77a5b42831c31a21013aaffe625e12fdd361fe4e5f9b5636dcf211f76da95f` |
| Candidate expected manifest | `88a174b6183ab0c1b78f8438133d5f55225e79a05d13080b4f6473a1d4eae051` |
| Candidate runtime report | `34bd62a5b197ccb8ba895db3e4d0a7e41abd968d66529a4b3cb84c13bec88e90` |

The real Trivy 0.72.0 pair completed at `2026-12-03T18:28:54Z`. The fresh DB was updated at `2026-12-03T13:06:23Z` and had SHA-256 `d3401e1202653d434c913aa483d2e4ab4dc970ea523ef3866ef9660fcc40014b` on both sides. The policy files were common to both scans. Sanitized reports and provenance are under `.harness/any972/experiment/scan-pair/` on D:. Baseline report SHA-256 is `2668d3d2948b157296a645e1579eee24b68e1757ac3c272f5c8b6f43202fdc8f`. Candidate report SHA-256 is `6d343d7c0c6d20cda39289782177abc540ad7dd084478aa7940e610e3ae38753`. Image and configuration identities are verified from Docker. Source and base fields in the scan provenance are caller declarations, corroborated here by the worktree and build receipt.

The December 3 Docker-backed scan returned the index digest in `Metadata.ImageID`. The current comparator instead scans each verified single-platform amd64 export with `--input`. It checks the archive path and exact OCI configuration digest in the report before publication. This binds the scan to the selected amd64 image on hosts that cache multiple variants of one index.

| CVE | Runtime copy | Baseline | Candidate | Fix evidence | Remaining work |
| --- | --- | --- | --- | --- | --- |
| CVE-2026-124709 | System | 3.5.9-1~deb13u1 affected | 3.5.10-0+any972.1 verified fixed by upstream source and actual mapping | Signed 3.5.10 release explicitly includes this fix. Trivy still reports High and `fix_deferred` against all three Debian-format package records. [Advisory](https://openssl-library.org/news/secadv/20261117.txt) | Qualify supported Debian delivery at the checkpoint or on release. |
| CVE-2026-121482 | System | 3.5.9-1~deb13u1 affected | 3.5.10-0+any972.1 verified fixed by upstream source and actual mapping | Signed 3.5.10 release explicitly includes this fix. Trivy still reports Medium and `fix_deferred` against all three Debian-format package records. [Advisory](https://openssl-library.org/news/secadv/20261124.txt) | Qualify supported Debian delivery at the checkpoint or on release. |
| CVE-2026-124709 | Psycopg private | 3.3.4 / 3.5.4 affected | Same verified private bytes and unresolved CVE | The wheel's embedded library is in the affected range. Trivy does not emit a wheel finding for it. | Adopt an independently qualified binary wheel. |
| CVE-2026-121482 | Psycopg private | 3.3.4 / 3.5.4 affected | Same verified private bytes and unresolved CVE | The wheel's embedded library is in the affected range. Trivy does not emit a wheel finding for it. | Adopt an independently qualified binary wheel. |

Both reports contain the same 45 OpenSSL package finding rows across 15 unique IDs. Across all packages, both have 212 finding rows across 94 unique IDs with zero additions or removals by package, CVE, scanner status, severity and fixed version. The release evidence covers the 13 IDs mapped to 3.5.10 in the earlier register. No fix is claimed here for the other two IDs, CVE-2026-121481 and CVE-2026-95690. No scan enforcement or ignore policy changed.

The candidate test layer uses the same runtime system packages with the repository's locked development wheels. Its API-fast partition ran 2,791 cases. The initial result was 2,776 passed, 8 skipped and 7 test-environment failures. The failures were missing uv or Docker executables, an executable stub on a no-exec mount, and Windows CRLF in the sourced shell verifier. All seven passed in focused reruns after restoring the pinned test CLIs, using executable RAM storage and applying Linux checkout line endings in the ephemeral test copy. All 95 final comparator tests passed on the candidate test layer as well. The production candidate remains free of these test-only additions.

The candidate PostgreSQL partition completed with **1,427 passed, 1 paired-Kernel skip and 0 failures**. The combined backend invocation retains its initial nonzero exit from the seven fast harness failures, with the corrected results in separate JUnit files. The combined JUnit SHA-256 is `3b34c0e933a0a176a28868d2df19f8010c50730a90628bd5bbe5ccdf81856d85`; the two focused reruns are `092157412460a80b5a99cda17e593c33a824dceeb00f616b578664d96afe60ad` and `59bdbbedd1bcf22c66a2717e8ffab7d4d35d4d0c45d4967dab082a6e0ca06e28`. Reuse the earlier checks for unchanged web inputs. The local experiment has no browser E2E or remote CI result.

The recovered build used RAM for compiler scratch after host disk exhaustion interrupted the first Docker build. The retained baseline was accessible under the same immutable identity after Docker recovered. The scanner used RAM for temporary image exports and its fresh database. Only the sanitized pair and its provenance were copied to D:. The disposable runtime fixture and backend database were removed after verification.
