#!/usr/bin/env python3
'''
Dedup-index the existing library.

First retypes carousel items still typed 'thumbnail' (left by an older ingest
dedup). Then, for every media asset: merge exact-byte duplicates automatically, fingerprint
images/live-photo stills/thumbnails, and queue visually similar pairs as
pending tasks for the Dedup tab. New downloads are indexed by the worker, so
this is only needed once for the existing library. Also removes dedup entries whose
images were both deleted (left by older versions). (Raising the sensitivity in
the settings modal rescans by itself.) Safe to re-run: fingerprinted assets are skipped and
pairs already decided are never re-queued.

Usage:
    docker compose exec worker uv run scripts/dedup_backfill.py
    docker compose exec worker uv run scripts/dedup_backfill.py --rescan   # re-run candidate search for all fingerprints
'''

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sqlalchemy import delete, select
from tqdm import tqdm

from app.db import SessionLocal
from app.models import DedupCandidate, MediaAsset, MediaFingerprint
from app.utils.dedup import FINGERPRINT_ALGO, index_asset, repair_thumbnail_typed_post_media, rescan_candidates


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--rescan', action='store_true', help='Re-run the candidate search for already-fingerprinted assets')
    args = parser.parse_args()

    db = SessionLocal()
    try:
        retyped, new_candidates = repair_thumbnail_typed_post_media(db)
        exact_merges = 0
        errors: list[str] = []

        asset_ids = db.scalars(select(MediaAsset.id).order_by(MediaAsset.id)).all()

        for asset_id in tqdm(asset_ids, desc='Indexing', unit='asset'):
            asset = db.get(MediaAsset, asset_id)
            if asset is None:
                continue  # Merged away as an exact duplicate of an earlier asset
            try:
                merged, candidates = index_asset(db, asset)
            except Exception as e:
                db.rollback()
                errors.append(f'asset {asset_id}: {type(e).__name__}: {e}')
                continue
            exact_merges += merged
            new_candidates += candidates

        if args.rescan:
            new_candidates += rescan_candidates(db)
            db.commit()

        removed = db.execute(delete(DedupCandidate).where(
            DedupCandidate.asset_a_id.is_(None), DedupCandidate.asset_b_id.is_(None),
        )).rowcount
        db.commit()

        fingerprinted = db.query(MediaFingerprint).filter_by(algo=FINGERPRINT_ALGO).count()
        print(f'Thumbnail-typed carousel items retyped: {retyped}')
        print(f'Exact-duplicate merges: {exact_merges}')
        print(f'Fingerprinted images:   {fingerprinted}')
        print(f'New dedup tasks:        {new_candidates}')
        print(f'Leftover entries removed: {removed}')
        if errors:
            print(f'\n{len(errors)} asset(s) failed:')
            for error in errors:
                print(f'  {error}')
    finally:
        db.close()

    return 1 if errors else 0


if __name__ == '__main__':
    raise SystemExit(main())
