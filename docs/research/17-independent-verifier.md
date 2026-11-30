# Independent Flutter Verifier

Status: QUALIFIED

## Verified configuration

- Native permission profiles.
- Managed network proxy.
- Loopback TCP communication.
- Disposable Flutter SDK and Pub Cache.
- Offline dependency restoration.
- External PIPE-based log collection.
- Bounded subprocess execution.

## Qualification

| Implementation | Expected exit | Actual exit | Seconds |
| --- | ---: | ---: | ---: |
| Historical defect | 1 | 1 | 81.363 |
| Historical correction | 0 | 0 | 82.218 |

Both expected results observed.
Protected file probes passed.
Implementation, test and lockfile hashes preserved.
Disposable environments removed.
Model inference: none.

## Decision

Separate model execution from independent verification.

Keep verification tools inaccessible to the model worker.

## Limitations

- Tested network restrictions are not comprehensive isolation.
- Local network access is required by Flutter.
- Verification covers selected regression tests.
- Integrity checks cover selected files.
- Disposable toolchain preparation has measurable overhead.
- Actual model execution with custom permissions remains unverified.
