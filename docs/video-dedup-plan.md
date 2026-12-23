# Video dedup — plan (not implemented)

Image dedup (`app/utils/dedup.py`) is live. This document covers how videos
should plug into the same machinery: `MediaFingerprint` for fingerprints,
`DedupCandidate` for tasks, `merge_assets` for the actual merge. Exact-byte
duplicate videos are already merged automatically today; this is only about
*different files of the same footage*.

## Rules (from the requirements)

| A vs B | Verdict |
|---|---|
| Same footage, different encode/resolution/watermark | Duplicate — keep higher resolution, then larger file |
| B is A trimmed (A has extra footage only at the start and/or end) | Duplicate — keep the **longer** one |
| A contains B plus other snippets in the middle (compilation, re-edit) | **Different** |
| Mostly overlapping but re-cut / re-ordered | Different |

Only "extremely similar" pairs should ever become tasks.

## Fingerprint

Per video, computed in the worker after download (ffmpeg is already in the image):

- `duration` (ffprobe)
- `frames`: pHash sequence sampled at a fixed rate, e.g. 1 fps:
  `ffmpeg -i in.mp4 -vf fps=1,scale=64:-1 -f image2pipe -vcodec png -`
  → `imagehash.phash` per frame → `bigint[]`
- Scene-change frames are tempting but sampling at a fixed rate makes alignment trivial;
  start there.

Storage: a new table `video_fingerprints (media_asset_id PK, algo, duration, frame_hashes bigint[])`
(a new table keeps `create_all()` sufficient — no ALTER). Two minutes at 1 fps = 120 bigints, cheap.

## Candidate search

Comparing every frame sequence against every other is O(N²·L²). Prune first:

1. **Coarse index:** take a few "key" hashes per video (e.g. frames at 10/30/50/70/90 % of duration)
   and store them in an indexable form. A candidate must share at least one key hash within
   Hamming ≤ 8 of *any* frame of the other video. Simple version: SQL `bit_count` scan over
   key hashes only — still linear in library size but tiny.
2. **Alignment** on the survivors: slide the shorter sequence B over A; for each offset compute
   the fraction of frames with Hamming ≤ T (T≈10). Take the best offset.
   - Allow ±1 frame jitter (sample timing differs between encodes).
   - Frame-rate / speed changes are out of scope.

## Decision on an aligned pair

Let `best` be the best offset, `match` the fraction of B's frames matching A at that offset,
`coverage = duration(B) / duration(A)`.

- `match < 0.9` → not similar, no task.
- `match ≥ 0.9` and B maps onto a **single contiguous** run in A:
  - extra footage in A only before and/or after that run → **trimmed**, queue a task,
    suggested keeper = longer video.
  - `coverage ≥ 0.98` → same video, suggested keeper = higher resolution, then larger file.
- B matches a run but A also has non-matching footage **inside** B's span, or B matches
  several separate runs → compilation/re-edit → **no task**.

Open question: a minimum coverage for "trimmed". A 10 s clip inside a 3 min video with the
extra footage at the ends is technically "trimmed". Proposal: require `coverage ≥ 0.5`,
tune on real data.

## Review UI

Reuse the Dedup tab. For video tasks the stage shows both videos at the aligned offset:

- Synchronized playback (one play/pause/seek drives both, B offset by `best / fps`).
- The same hold-to-reveal overlay and difference mode work on `<video>` elements.
- A timeline strip shows A's duration with B's matched span highlighted, so trimming is
  obvious at a glance.

## Open points

- **Audio:** a re-upload with different music but the same footage — duplicate or not?
  Probably needs an audio fingerprint (chromaprint) as a second signal; ask before building.
- **live_video:** live-photo motion clips are tiny (≈3 s) and paired with a still; leave them
  out, or only compare them with each other.
- **Cost:** fingerprinting decodes the whole video once. At 1 fps with ffmpeg's fast seeking,
  it's a few seconds per video; do it in the worker after download, plus a backfill script
  like `scripts/dedup_backfill.py`.
- `DedupCandidate` needs a way to tell image and video tasks apart (join on `media_type`
  is enough) and to store the alignment offset. `dedup_candidates` already exists, so a new
  column means a hand-written `ALTER TABLE` (`scripts/verify_import.py` flags it) — or keep
  the offset in `video_fingerprints`-side data / a small `video_dedup_alignments` table.
