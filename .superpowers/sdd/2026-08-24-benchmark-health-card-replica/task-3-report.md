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

## Fix round 1: review findings

### Root-cause evidence

The focused RED run added regression cases and produced 13 expected failures.
They established four boundary causes: `int()`/`float()` conversion errors were
chained into the public exception; URL matching did not normalize full-width
characters; duplicate source records summed every count; and target-path
resolution could hide a symlink or Windows special syntax.

### Changes

- All caught untrusted conversion, read, reference, and catalog exceptions now
  use `from None`, so an exception traceback safe for application logging has
  no raw source value in its cause chain.
- Added NFKC/casefold safety shadows which remove control and format characters.
  The adapter checks every retained text input before catalog conversion, and
  Task 1's catalog validator uses the same shadow before media-location
  detection.
- Rejected formula-leading retained values, Windows ADS/device/reserved-name
  syntax, and all symlink components on export or reference paths.
- Records with the same hashed source ID must share a title/author/duration
  fingerprint. Aggregate snapshot counts use the maximum, while unique raw
  comment rows are counted through transient hashes only; neither identifier
  nor hash reaches the result.
- Renamed the serialized record key and model property to `public_id_sha256`,
  matching the policy template.

### TDD evidence

```text
RED: pytest test/services/test_wx_channel_benchmark_import.py \
  test/services/test_benchmark_topic_catalog.py -q \
  --basetemp .tmp\\pytest-wx-fix-red

13 failed, 43 passed, 1 skipped

GREEN: pytest test/services/test_wx_channel_benchmark_import.py \
  test/services/test_benchmark_topic_catalog.py -q \
  --basetemp .tmp\\pytest-wx-fix-green-2

56 passed, 1 skipped
```

The skipped test creates export/reference symlinks. Windows denied symlink
creation in this environment, so that test remains an executable regression
case for environments where symlink creation is available; the implementation
uses `Path.is_symlink()` before resolving either path.

### Fix-round final verification

```text
python -m py_compile app/services/wx_channel_benchmark_import.py \
  app/services/benchmark_topic_catalog.py
python -m pytest test/services/test_wx_channel_benchmark_import.py \
  test/services/test_benchmark_topic_catalog.py \
  test/services/test_health_content.py -q --basetemp .tmp\\pytest-wx-fix-final-2

262 passed, 1 skipped in 0.75s
```

## Fix round 2: path and deterministic aggregation hardening

### Root-cause evidence

The new RED cases showed that UNC paths reached `_has_symlink_component`
before rejection; only symbolic links were checked; the duplicate fingerprint
omitted `abstract_topic` and selected the first row; and top-level comment-row
aggregation used only a commenter identifier.

### Changes

- UNC forms (`\\server\\share` and `//server/share`) are rejected before any
  symlink, stat, resolve, or read operation. The test replaces those path
  methods for the candidate and proves none was invoked.
- Path components are now rejected when they are symlinks or Windows reparse
  points. Python 3.11 uses `stat(follow_symlinks=False).st_file_attributes`
  when available and treats stat failure as unsafe. A platform-neutral test
  supplies a reparse attribute; it does not depend on junction-creation
  privileges.
- Duplicate identity/content fingerprints now include abstract topic. Safe
  repeated snapshots choose the latest offset-aware `observed_at` independent
  of source row order, while retaining the maximum public metric and aggregate
  comment count.
- Comment aggregation prefers a comment ID. Without one it hashes only a
  transient commenter/content/timestamp/comment-specific projection, allowing
  multiple comments by one commenter while making exact duplicate rows
  idempotent. Those fields and hashes remain outside serialization and logs.

### TDD evidence

```text
RED: pytest test/services/test_wx_channel_benchmark_import.py -q \
  --basetemp .tmp\\pytest-wx-fix2-red-b

6 failed, 20 passed, 1 skipped

GREEN: pytest test/services/test_wx_channel_benchmark_import.py -q \
  --basetemp .tmp\\pytest-wx-fix2-green-2

26 passed, 1 skipped
```

### Fix-round final verification

```text
python -m py_compile app/services/wx_channel_benchmark_import.py
python -m pytest test/services/test_wx_channel_benchmark_import.py \
  test/services/test_benchmark_topic_catalog.py \
  test/services/test_health_content.py -q --basetemp .tmp\\pytest-wx-fix2-final

269 passed, 1 skipped in 0.82s
```

## Fix round 3: equal-timestamp determinism

### Root-cause evidence and decision

The RED run demonstrated two order-dependent representations: a full-width
title/author/abstract normalized to the same safety shadow as an ASCII variant
and was silently accepted, while `max(1, 1.0)` preserved whichever Python type
arrived first. Because titles and abstracts are user-visible output, this round
chooses the fail-closed alternative: raw-different retained metadata for the
same source ID is a conflicting duplicate, even when their safety shadows are
equivalent.

### Changes

- The duplicate fingerprint now compares trimmed raw retained title, author,
  duration, and abstract topic. This eliminates an otherwise arbitrary output
  spelling when timestamps tie.
- Finite whole-number floats normalize to `int` at the numeric import boundary.
  Thus `1` and `1.0` serialize as the same public metric regardless of row
  order. Existing boolean and non-finite rejection is covered explicitly.

### TDD evidence

```text
RED: pytest test/services/test_wx_channel_benchmark_import.py -q \
  --basetemp .tmp\\pytest-wx-fix3-red

2 failed, 26 passed, 1 skipped

GREEN: pytest test/services/test_wx_channel_benchmark_import.py -q \
  --basetemp .tmp\\pytest-wx-fix3-green-2

31 passed, 1 skipped
```

### Fix-round final verification

```text
python -m py_compile app/services/wx_channel_benchmark_import.py
python -m pytest test/services/test_wx_channel_benchmark_import.py \
  test/services/test_benchmark_topic_catalog.py \
  test/services/test_health_content.py -q --basetemp .tmp\\pytest-wx-fix3-final

274 passed, 1 skipped in 0.79s
```
