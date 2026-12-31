# DEV-1094 Debian maintenance decisions

On 2026-12-31, the Debian Security Tracker linked below listed all 17 known
HIGH entries as vulnerable for Trixie with no fixed Trixie revision. Each row
remains **open** for Payment Portal operations. Recheck weekly and whenever
Debian publishes an update, either image changes or component usage changes.
Apply supported fixes and verify both targets when available. Escalate any
conflict with merge criteria to the human reviewer. No risk acceptance or
suppression is implied.

## Images and inventory

Both local images are Debian Trixie, Linux amd64, from baseline `cf8d171d`.
The IDs identify the inspected images only. Revalidate on any rebuild.

- **B** API build base `sha256:29f2bcbc93a8524753c4e8117dbada4c3b29cf2050a8ee3ac2be076233755442` defaults to UID 0. Limit builds to trusted inputs.
- **P** API production `sha256:21af501cc3966a2e76e1f38c8e446e160f692a27089b8a32db33168d39348d8d` runs as UID 999. This limits privileges but does not protect data available to that user.

Rechecked locally on 2026-12-31 using Docker image inspection, `dpkg-query -W`,
filesystem inventory, `locale charmap` and Python SQLite `PRAGMA compile_options`
in disposable, network-disabled, read-only containers. Source names below join
each decision to the installed binaries on **both** targets unless qualified.

| Source | Installed binary packages and revisions |
| --- | --- |
| acl | libacl1 2.3.2-2+b1 |
| dpkg | dpkg 1.22.22 |
| glibc | libc-bin, libc6 2.41-12+deb13u6 |
| ncurses | libncursesw6, libtinfo6, ncurses-base, ncurses-bin 6.5+20250216-2 |
| perl | perl-base 5.40.1-6+deb13u1 |
| sqlite3 | libsqlite3-0 3.46.1-7+deb13u2 |
| systemd | libsystemd0, libudev1 257.13-1~deb13u1 |
| util-linux | libblkid1, liblastlog2-2, libmount1, libsmartcols1, libuuid1, util-linux and mount (B only) 2.41.5-0+deb13u1. bsdutils 1:2.41.5-0+deb13u1. login 1:4.16.0-2+really2.41.5-0+deb13u1 |

## Decisions for B and P

Component absence limits the named path only. PostgreSQL use does not exclude
SQLite library calls. Input restrictions below are recommendations. Application
reachability and enforcement of those restrictions have not been established.

| Debian tracker | Source | Trixie status / fixed revision | Component evidence and limits |
| --- | --- | --- | --- |
| [CVE-2026-54369](https://security-tracker.debian.org/tracker/CVE-2026-54369) | acl | Vulnerable / none | ACL library present. Non-root production limits privileges only. |
| [CVE-2026-91094](https://security-tracker.debian.org/tracker/CVE-2026-91094) | dpkg | Vulnerable / none | `dpkg-source` absent. Package manager remains installed. |
| [CVE-2026-146838](https://security-tracker.debian.org/tracker/CVE-2026-146838) | glibc | Vulnerable / none | Default UTF-8 limits CP1255 use. Converter remains installed. |
| [CVE-2025-69720](https://security-tracker.debian.org/tracker/CVE-2025-69720) | ncurses | Vulnerable / none | `infocmp` only in B. Terminal libraries remain in P. |
| [CVE-2026-9538](https://security-tracker.debian.org/tracker/CVE-2026-9538) | perl | Vulnerable (postponed) / none | `Archive::Tar` module file absent. Perl remains installed. |
| [CVE-2026-119373](https://security-tracker.debian.org/tracker/CVE-2026-119373) | sqlite3 | Vulnerable / none | FTS5 enabled. Restrict database inputs. |
| [CVE-2026-119374](https://security-tracker.debian.org/tracker/CVE-2026-119374) | sqlite3 | Vulnerable / none | FTS5 enabled. Restrict database inputs. |
| [CVE-2026-119379](https://security-tracker.debian.org/tracker/CVE-2026-119379) | sqlite3 | Vulnerable / none | Session extension enabled. Restrict changeset inputs. |
| [CVE-2026-119586](https://security-tracker.debian.org/tracker/CVE-2026-119586) | sqlite3 | Vulnerable / none | SQLite shell absent. This limits shell use only. |
| [CVE-2026-154739](https://security-tracker.debian.org/tracker/CVE-2026-154739) | sqlite3 | Vulnerable / none | FTS5 enabled. Restrict database inputs. |
| [CVE-2026-154740](https://security-tracker.debian.org/tracker/CVE-2026-154740) | sqlite3 | Vulnerable / none | FTS5 enabled. Restrict database inputs. |
| [CVE-2026-159452](https://security-tracker.debian.org/tracker/CVE-2026-159452) | sqlite3 | Vulnerable / none | FTS5 enabled. Restrict database inputs. |
| [CVE-2026-16742](https://security-tracker.debian.org/tracker/CVE-2026-16742) | systemd | Vulnerable / none | `systemd-homed` absent. Shared libraries remain. |
| [CVE-2026-76642](https://security-tracker.debian.org/tracker/CVE-2026-76642) | util-linux | Vulnerable / none | `mount` only in B. Mount helper support in libmount remains a concern. |
| [CVE-2026-78408](https://security-tracker.debian.org/tracker/CVE-2026-78408) | util-linux | Vulnerable / none | `nsenter` only in B. Other util-linux code remains. |
| [CVE-2026-78409](https://security-tracker.debian.org/tracker/CVE-2026-78409) | util-linux | Vulnerable / none | `mount` only in B. Retain review of libmount subdirectory handling. |
| [CVE-2026-78410](https://security-tracker.debian.org/tracker/CVE-2026-78410) | util-linux | Vulnerable / none | `mount` only in B. Retain review of bind mounts and libmount. |
