# Task 3 report: sanitized wx_channel export adapter

## Delivered

- Added `app/services/wx_channel_benchmark_import.py` with
  `import_wx_channel_export(path: Path) -> SanitizedBenchmarkImport`.
- Accepts only an explicit local `.json` or `.csv` export.  It has no
  `wx_channel` client, subprocess, HTTP, Hub, or network dependency.
- Projects source records through an allow-list: stable SHA-256 public ID,
  public title/duration/metric/abstract/timestamp, fixed source label, and
  aggregate comment count.  Unknown and sensitive source fields are not
  represented in either object serialization or log output.
- Drops raw commenter IDs and comment text after counting.  A local reference
  file is streamed only to compute its SHA-256; its path and bytes are not
  retained.  The result also carries the nonpublishable structural-analysis
  rights note.
- Rejects lexical path escapes, reference-file escapes, non-JSON/CSV inputs,
  malformed local exports, and any HTTP/HTTPS endpoint in an export.
- Converts the safe projection into a temporary, sanitized
  `benchmark-topic-catalog-v1` candidate and validates it with Task 1's
  `load_benchmark_catalog` before returning it.
- Added `09_泛健康日更/templates/wx-channel-import-policy-v1.json` as the
  machine-readable boundary policy.

## TDD evidence

1. RED: the newly added focused test module initially failed during collection
   with `ModuleNotFoundError: app.services.wx_channel_benchmark_import`.
2. GREEN: after the minimal adapter implementation,
   `python -m pytest test/services/test_wx_channel_benchmark_import.py -q
   --basetemp .tmp\\pytest-wx-green` passed (`8 passed`).
3. Security RED/GREEN: added a remote HTTPS endpoint case; it failed because
   the importer accepted the value, then passed after HTTP/HTTPS inputs were
   rejected.

## Final verification

```text
python -m py_compile app/services/wx_channel_benchmark_import.py
python -m pytest test/services/test_wx_channel_benchmark_import.py \
  test/services/test_benchmark_topic_catalog.py \
  test/services/test_health_content.py -q --basetemp .tmp\\pytest-wx-final

249 passed in 0.69s
```

`ruff` was not present in the project virtual environment, so it was not run.
`git diff --check` completed without whitespace errors.

## Self-review

- No adapter code imports a network library, invokes a process, or references
  an external `wx_channel` executable.
- The serializer is explicit and cannot include the raw export, source IDs,
  URLs, secrets, binding data, commenters, or reference bytes.
- Reference hashing reads fixed-size chunks rather than retaining a complete
  file payload in memory.
- The temporary file passed to Task 1 contains only already-sanitized catalog
  candidates and is deleted in a `finally` block.

## Scope note

The adapter accepts a local export wherever the caller explicitly supplies it;
it does not infer an export directory.  Path traversal is rejected for both
the supplied lexical path and an export-relative reference file.  This permits
normal user-selected local exports without granting access to a path named by
the export itself.
