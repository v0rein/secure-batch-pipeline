# ADR 0001: S3 emulator image (replaces MinIO)

Status: accepted, 2026-11-18. Amends the spec wording "MinIO and Postgres use upstream images".

## Context
The design needs a local S3-compatible object store. MinIO was the plan. It no longer has a
usable official image (checked 2026-11-18):

| Option | Evidence | Verdict |
|---|---|---|
| `docker.io/minio/minio` | `docker manifest inspect docker.io/minio/minio:RELEASE.2025-10-15T17-29-55Z` -> `denied: requested access to the resource is denied`; Docker Hub API `repositories/minio/minio` -> 404 | gone |
| `quay.io/minio/minio` | `docker manifest inspect quay.io/minio/minio:RELEASE.2025-10-15T17-29-55Z` -> `no such manifest`; tag-list endpoint -> 401 UNAUTHORIZED | not pullable |
| Build MinIO from source | GitHub API `minio/minio`: `archived: true`, last push 2026-04-24; last release `RELEASE.2025-10-15T17-29-55Z` has 0 assets (source-only); the previous 2025-09-07 release is the last with binaries (48 assets). A source build is an unpatched, archived codebase with known CVEs that we would own. | rejected |
| `pgsty/silo` (community MinIO fork; the first attempt) | Publisher is a single community org (PGSTY). No cosign signature: `cosign verify pgsty/silo@sha256:c20d1123...` -> `no signatures found`. Tags were date-stamped `RELEASE.2026-11-12T00-00-00Z`, indistinguishable from a placeholder. AGPL. Base image RHEL 9 root. | rejected: weakest provenance |
| Garage (`dxflrs/garage`) | Active, but tags are bare commit SHAs, no signature checked; not evaluated further because SeaweedFS already met the bar. | not chosen |
| **SeaweedFS** (`chrislusf/seaweedfs`) | Apache-2.0, `github.com/seaweedfs/seaweedfs` not archived, released 4.54 on 2026-11-16 (4.53 on 11-08, 4.52 on 11-02). Release workflow signs images keyless with cosign and attests provenance. | **chosen** |

## Decision
Use SeaweedFS `mini` mode with the S3 gateway (`weed mini -dir=/data -s3`), pinned:

    chrislusf/seaweedfs:4.54@sha256:4b42c212543a0acd4c0e675215ecdcaf62a186ef98def76c7e12701871222d15

- Publisher: the SeaweedFS project (GitHub org `seaweedfs`, Docker Hub `chrislusf`, maintainer Chris Lu). Apache-2.0.
- Verified 2026-11-18 with cosign v2.5.3 (keyless):

      cosign verify \
        --certificate-oidc-issuer https://token.actions.githubusercontent.com \
        --certificate-identity-regexp '^https://github.com/seaweedfs/seaweedfs/\.github/workflows/container_release_unified\.yml@refs/' \
        chrislusf/seaweedfs@sha256:4b42c212543a0acd4c0e675215ecdcaf62a186ef98def76c7e12701871222d15

  Result: claims validated, Rekor entry verified, certificate subject
  `.../container_release_unified.yml@refs/tags/4.54`, repository `seaweedfs/seaweedfs`,
  commit `5ef99c1d8dbbeb4a035c055e3b464620506aefac`. So the digest was built by the project's own
  release workflow from tag 4.54, not just pulled by tag.
- Same S3 code path for the pipeline: `boto3` and Spark S3A (`hadoop-aws` 3.3.4, path-style,
  `EnvironmentVariableCredentialsProvider`) are unchanged. Smoke on this image: fixture uploaded to
  `raw`, `python -m spark.clean` with `s3a://` paths -> `good=10 rejected=0`, Parquet in `curated`
  and `quarantine`. Bad credentials are rejected (`InvalidAccessKeyId`).
- The Compose service keeps the name `minio` (spec and brief name it) and the env var `S3_ENDPOINT_URL`
  is the only thing the pipeline sees. Bucket creation moved from `mc` to boto3 in `minio-init`, so
  there is no second third-party image.
- Credentials: one S3 identity (`S3_ACCESS_KEY` / `S3_SECRET_KEY` from `.env`) is given to the
  server and to the pipeline. No separate root user exists in this setup. In AWS (Phase 2) the
  pipeline uses an IAM role instead.
- Hardening: `read_only`, `cap_drop: ALL`, `no-new-privileges`, tmpfs `/tmp`. Needs `CHOWN`,
  `SETUID`, `SETGID` back because the entrypoint starts as root, fixes `/data` ownership, then
  `su-exec`s to uid 1000 (`seaweed`). Verified to run under these flags.

## Scan coverage
- Trivy (T9) must scan this image by digest like the others. A local check on 2026-11-18 with
  `aquasec/trivy:0.58.0 image --severity HIGH,CRITICAL --scanners vuln` ran against the digest
  (Alpine 3.24 base, Go binary) and reported no HIGH/CRITICAL findings (empty table). T9 owns the
  CI gate and any exceptions.
- Gitleaks covers the repo, including `.env.example`; no credentials for this service are committed
  beyond obviously fake dev values.
- The image is upstream, not signed by us. We verify the publisher's signature (above) and pin the digest.

## Consequences
- Not MinIO: S3 behavior differences are possible. Anything MinIO-specific (console on 9001,
  `mc`) is gone. The SeaweedFS admin UI port is not published.
- Spec text "MinIO ... upstream images, scanned but not signed" is updated to "S3 emulator
  (SeaweedFS, see ADR 0001)".

## Revisit when
- An official MinIO image is published again by MinIO Inc. on a registry we can verify, or
- SeaweedFS stops signing images / archives the repo, or
- A Phase 2 AWS deploy makes the emulator irrelevant for non-local runs (keep it for local only).
