# MasterDB Final Sanitized Diff (`env_(6)` -> `env_(7)`)

**Date:** 2026-12-19  
**Security Note:** Zero passwords, API keys, JWT secrets, or connection strings appear in this diff. Secret equality is verified via truncated SHA-256 digests (`len` + first `8` hex chars).

```diff
--- env_(6) (75 lines, 22 unique keys, 3 duplicates)
+++ env_(7) (71 lines, 22 unique keys, 0 duplicates)

@@ MDU_BASE_URL (deduplicated; effective value UNCHANGED — Kavy-approved) @@
-MDU_BASE_URL=https://parakosha.blackholeinfiverse.com   # env_(6) L008
-MDU_BASE_URL=https://parakosha.blackholeinfiverse.com   # env_(6) L062
+MDU_BASE_URL=https://parakosha.blackholeinfiverse.com   # env_(7) L008 (sha256:be7e8c36 -> be7e8c36)

@@ AUTH_ENTITLED_APPS_TANTRA_EXECUTION (deduplicated; effective value UNCHANGED — Kavy-approved) @@
-AUTH_ENTITLED_APPS_TANTRA_EXECUTION=TANTRA              # env_(6) L060
-AUTH_ENTITLED_APPS_TANTRA_EXECUTION=TANTRA              # env_(6) L066
+AUTH_ENTITLED_APPS_TANTRA_EXECUTION=TANTRA              # env_(7) L062 (sha256:07538dbd -> 07538dbd)

@@ MASTERDB_DATABASE_URL (CONFLICT — external URL removed; effective hash CHANGED!) @@
-MASTERDB_DATABASE_URL=postgresql://<redacted>@dpg-da23fi0jo6nc73fjau5g-a/masterdb_db  # env_(6) L037
-MASTERDB_DATABASE_URL=postgresql://<redacted>@postgres:5432/masterdb                  # env_(6) L055 (sha256:35e8069c)
+MASTERDB_DATABASE_URL=postgresql://<redacted>@postgres:5432/masterdb                  # env_(7) L054 (sha256:ba900786)

@@ POSTGRES_PASSWORD (UNEXPECTED CHANGE — len 27 -> 25!) @@
-POSTGRES_PASSWORD=<redacted len=27 sha256:6767de92>     # env_(6) L054
+POSTGRES_PASSWORD=<redacted len=25 sha256:b249ade0>     # env_(7) L053
```

*(All other `18` unique keys are byte-for-byte unchanged between `env_(6)` and `env_(7)`.)*
