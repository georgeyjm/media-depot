'''
Media deduplication.

Two kinds of duplicates:
- Identical bytes (same checksum + size): merged automatically.
- Visually similar images (close pHash, different bytes): queued as a DedupCandidate
  task and only merged once the user confirms it in the Dedup tab.

Merging collapses the physical MediaAsset only. Every PostMedia / thumbnail /
profile pic reference is re-pointed to the kept asset, and the losing file is
moved to MEDIA_ROOT_DIR/.trash rather than deleted.
'''

import shutil
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, Optional

import imagehash
import pillow_heif
from PIL import Image, ImageOps
from sqlalchemy import delete, select, text, update, or_, and_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.models import Creator, DedupCandidate, MediaAsset, MediaFingerprint, Post, PostMedia
from app.models.enums import MEDIA_TYPE_PRIORITY, DedupStatus, MediaType
from app.utils.db import to_absolute_media_path, to_relative_media_path


pillow_heif.register_heif_opener()

FINGERPRINT_ALGO = 'phash64-v1'
TRASH_DIR = settings.MEDIA_ROOT_DIR / '.trash'

# Asset types that are visually compared with each other
DEDUP_FAMILY = (MediaType.image, MediaType.live_photo, MediaType.thumbnail)


def _to_signed64(value: int) -> int:
    return value - (1 << 64) if value >= (1 << 63) else value


def compute_fingerprint(path: Path) -> tuple[int, int, int]:
    '''Return (signed 64-bit pHash, width, height) of an image, after applying EXIF orientation.'''
    with Image.open(path) as img:
        img = ImageOps.exif_transpose(img)
        width, height = img.size
        phash = imagehash.phash(img.convert('RGB'))
    return _to_signed64(int(str(phash), 16)), width, height


def find_similar_assets(db: Session, asset_id: int, phash: int) -> list[tuple[int, int]]:
    '''
    Return (asset_id, distance) of every fingerprinted asset within the pHash threshold.

    A thumbnail with fewer pixels than its match is skipped: it is a downscaled rendition
    (usually of its own post's first image), and merging it would make the library grid
    load the full-size file. Same-or-higher resolution thumbnails are still matched.
    '''
    rows = db.execute(
        text('''
            WITH source AS (
                SELECT f.width * f.height AS pixels, a.media_type
                FROM media_fingerprints f
                JOIN media_assets a ON a.id = f.media_asset_id
                WHERE f.media_asset_id = :asset_id
            )
            SELECT f.media_asset_id, bit_count((f.phash # :phash)::bit(64)) AS distance
            FROM media_fingerprints f
            JOIN media_assets a ON a.id = f.media_asset_id
            CROSS JOIN source s
            WHERE f.algo = :algo
              AND f.media_asset_id <> :asset_id
              AND bit_count((f.phash # :phash)::bit(64)) <= :threshold
              AND NOT (a.media_type = 'thumbnail' AND f.width * f.height < s.pixels)
              AND NOT (s.media_type = 'thumbnail' AND s.pixels < f.width * f.height)
        '''),
        {'phash': phash, 'algo': FINGERPRINT_ALGO, 'asset_id': asset_id, 'threshold': settings.DEDUP_PHASH_THRESHOLD},
    ).all()
    return [(row.media_asset_id, row.distance) for row in rows]


def queue_candidates(db: Session, asset_id: int, phash: int) -> int:
    '''Create pending DedupCandidates for every asset similar to this one. Existing pairs (any status) are left alone.

    Returns:
        Number of new candidates.
    '''
    matches = find_similar_assets(db, asset_id, phash)
    if not matches:
        return 0
    rows = [
        {
            'asset_a_id': min(asset_id, other_id),
            'asset_b_id': max(asset_id, other_id),
            'distance': distance,
            'status': DedupStatus.pending,
        }
        for other_id, distance in matches
    ]
    statement = insert(DedupCandidate).values(rows).on_conflict_do_nothing(constraint='uq_dedup_candidate_pair').returning(DedupCandidate.id)
    return len(db.execute(statement).all())


def find_exact_twin(db: Session, asset: MediaAsset) -> Optional[MediaAsset]:
    '''Return the oldest other asset with identical bytes, if any.'''
    return db.query(MediaAsset).filter(
        MediaAsset.checksum_sha256 == asset.checksum_sha256,
        MediaAsset.file_size == asset.file_size,
        MediaAsset.id != asset.id,
    ).order_by(MediaAsset.id).first()


def index_asset(db: Session, asset: MediaAsset) -> tuple[bool, int]:
    '''
    Dedup-index one asset: merge exact-byte twins, then fingerprint it and queue visual candidates.
    Commits.

    Returns:
        (whether an exact-duplicate merge happened, number of new visual candidates)
    '''
    exact_merged = False
    twin = find_exact_twin(db, asset)
    if twin:
        keeper, loser = (twin, asset) if twin.id < asset.id else (asset, twin)
        merge_assets(db, keeper=keeper, loser=loser)
        asset = keeper
        exact_merged = True

    if asset.media_type not in DEDUP_FAMILY:
        return exact_merged, 0

    existing = db.get(MediaFingerprint, asset.id)
    if existing and existing.algo == FINGERPRINT_ALGO:
        return exact_merged, 0

    path = to_absolute_media_path(asset.file_path)
    if not path.exists():
        return exact_merged, 0

    phash, width, height = compute_fingerprint(path)
    if existing:
        existing.algo, existing.phash, existing.width, existing.height = FINGERPRINT_ALGO, phash, width, height
    else:
        db.add(MediaFingerprint(media_asset_id=asset.id, algo=FINGERPRINT_ALGO, phash=phash, width=width, height=height))
    db.flush()

    new_candidates = queue_candidates(db, asset.id, phash)
    db.commit()
    return exact_merged, new_candidates


def index_post_assets(db: Session, post: Post) -> None:
    '''Dedup-index every asset of a post. Failures are logged per asset and never raised.'''
    asset_ids = [post_media.media_asset_id for post_media in post.media_items]
    if post.thumbnail_asset_id:
        asset_ids.append(post.thumbnail_asset_id)

    for asset_id in asset_ids:
        asset = db.get(MediaAsset, asset_id)
        if asset is None:
            continue  # Already merged away by an earlier asset in this loop
        try:
            index_asset(db, asset)
        except Exception as e:
            db.rollback()
            print(f'Dedup indexing failed for asset {asset_id}: {type(e).__name__}: {e}')


def repair_thumbnail_typed_post_media(db: Session) -> tuple[int, int]:
    '''
    Retype assets that are a post's carousel item but still typed 'thumbnail', then re-run their
    candidate search. These were left by the old ingest dedup, which kept the thumbnail's type when
    a post image with the same bytes arrived. Their files stay where they are. Commits.

    Returns:
        (number of assets retyped, number of new candidates)
    '''
    assets = db.query(MediaAsset).filter(
        MediaAsset.media_type == MediaType.thumbnail,
        MediaAsset.post_media_refs.any(),
    ).all()
    for asset in assets:
        # A still that shares its carousel position with a live_video is a live photo
        is_live = any(
            db.query(PostMedia).join(PostMedia.media_asset).filter(
                PostMedia.post_id == ref.post_id,
                PostMedia.position == ref.position,
                MediaAsset.media_type == MediaType.live_video,
            ).first() is not None
            for ref in asset.post_media_refs
        )
        asset.media_type = MediaType.live_photo if is_live else MediaType.image
    db.commit()

    new_candidates = 0
    for asset in assets:
        fingerprint = db.get(MediaFingerprint, asset.id)
        if fingerprint and fingerprint.algo == FINGERPRINT_ALGO:
            new_candidates += queue_candidates(db, asset.id, fingerprint.phash)
    db.commit()
    return len(assets), new_candidates


def _move_to_trash(file_path: str) -> Optional[Path]:
    '''Move a media file into the trash directory, keeping its relative path. Returns the new path.'''
    source = to_absolute_media_path(file_path)
    if not source.exists():
        return None
    destination = TRASH_DIR / to_relative_media_path(source)
    if destination.exists():
        destination = destination.with_name(f'{destination.stem}_{uuid.uuid4().hex[:8]}{destination.suffix}')
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(source, destination)
    return destination


def merge_assets(db: Session, keeper: MediaAsset, loser: MediaAsset) -> None:
    '''
    Merge `loser` into `keeper`: re-point every reference, delete the loser row and move its file to the trash.
    Commits. Caller-made changes in the same session are committed with it.
    '''
    if keeper.id == loser.id:
        raise ValueError('Cannot merge an asset into itself')

    keeper_id, loser_id = keeper.id, loser.id
    loser_file_path, keeper_file_path = loser.file_path, keeper.file_path

    # PostMedia: re-point, unless the post already links the keeper (uq_post_media_asset)
    keeper_post_ids = set(db.scalars(select(PostMedia.post_id).where(PostMedia.media_asset_id == keeper_id)))
    for post_media in db.query(PostMedia).filter_by(media_asset_id=loser_id).all():
        if post_media.post_id in keeper_post_ids:
            db.delete(post_media)
        else:
            post_media.media_asset_id = keeper_id
            keeper_post_ids.add(post_media.post_id)

    db.execute(update(Post).where(Post.thumbnail_asset_id == loser_id).values(thumbnail_asset_id=keeper_id))
    db.execute(update(Creator).where(Creator.profile_pic_asset_id == loser_id).values(profile_pic_asset_id=keeper_id))

    if MEDIA_TYPE_PRIORITY.get(loser.media_type, 0) > MEDIA_TYPE_PRIORITY.get(keeper.media_type, 0):
        keeper.media_type = loser.media_type

    # Flush first so a candidate the caller just marked resolved is not deleted as pending
    db.flush()
    db.execute(delete(DedupCandidate).where(
        DedupCandidate.status == DedupStatus.pending,
        or_(DedupCandidate.asset_a_id == loser_id, DedupCandidate.asset_b_id == loser_id),
    ), execution_options={'synchronize_session': False})
    db.flush()
    # Core delete so no ORM relationship cascade can fire. The DB cascades the fingerprint
    # and nulls the asset ids of resolved candidates.
    db.execute(delete(MediaAsset).where(MediaAsset.id == loser_id), execution_options={'synchronize_session': False})
    db.expunge(loser)
    db.commit()
    db.expire_all()

    if loser_file_path != keeper_file_path:
        try:
            _move_to_trash(loser_file_path)
        except OSError as e:
            print(f'Merged asset {loser_id} into {keeper_id} but failed to trash {loser_file_path}: {e}')

    # Assets that resembled the loser now need comparing against the keeper
    fingerprint = db.get(MediaFingerprint, keeper_id)
    if fingerprint and fingerprint.algo == FINGERPRINT_ALGO:
        queue_candidates(db, keeper_id, fingerprint.phash)
        db.commit()


def suggest_keeper(
    asset_a: MediaAsset, fingerprint_a: Optional[MediaFingerprint],
    asset_b: MediaAsset, fingerprint_b: Optional[MediaFingerprint],
) -> MediaAsset:
    '''Prefer the higher resolution, then the larger file, then the older asset.'''
    def key(asset: MediaAsset, fingerprint: Optional[MediaFingerprint]) -> tuple[int, int, int]:
        pixels = fingerprint.width * fingerprint.height if fingerprint else 0
        return pixels, asset.file_size or 0, -asset.id
    return asset_a if key(asset_a, fingerprint_a) >= key(asset_b, fingerprint_b) else asset_b


def _pending_filter():
    return and_(
        DedupCandidate.status == DedupStatus.pending,
        DedupCandidate.asset_a_id.is_not(None),
        DedupCandidate.asset_b_id.is_not(None),
    )


def count_pending_candidates(db: Session) -> int:
    return db.query(DedupCandidate).filter(_pending_filter()).count()


def get_next_candidate(db: Session, exclude: list[int]) -> Optional[DedupCandidate]:
    '''Next pending task: closest pair first, then oldest.'''
    asset_loads = [
        selectinload(relationship).options(
            selectinload(MediaAsset.post_media_refs).selectinload(PostMedia.post).selectinload(Post.platform),
            selectinload(MediaAsset.thumbnail_of_posts).selectinload(Post.platform),
        )
        for relationship in (DedupCandidate.asset_a, DedupCandidate.asset_b)
    ]
    query = db.query(DedupCandidate).options(*asset_loads).filter(_pending_filter())
    if exclude:
        query = query.filter(DedupCandidate.id.not_in(exclude))
    return query.order_by(DedupCandidate.distance, DedupCandidate.id).first()


def resolve_candidate(
    db: Session,
    candidate_id: int,
    action: Literal['merge', 'distinct'],
    keep_asset_id: Optional[int] = None,
) -> DedupCandidate:
    '''
    Apply the user's decision on a candidate.

    Raises:
        LookupError: candidate does not exist
        ValueError: candidate is not pending, or keep_asset_id is not part of the pair
    '''
    candidate = db.get(DedupCandidate, candidate_id, with_for_update=True)
    if candidate is None:
        raise LookupError(f'Dedup candidate {candidate_id} not found')
    if candidate.status != DedupStatus.pending or candidate.asset_a_id is None or candidate.asset_b_id is None:
        raise ValueError(f'Dedup candidate {candidate_id} is no longer pending')

    candidate.resolved_at = datetime.now(timezone.utc)
    if action == 'distinct':
        candidate.status = DedupStatus.distinct
        db.commit()
        return candidate

    if keep_asset_id not in (candidate.asset_a_id, candidate.asset_b_id):
        raise ValueError(f'Asset {keep_asset_id} is not part of dedup candidate {candidate_id}')
    keeper, loser = (candidate.asset_a, candidate.asset_b) if keep_asset_id == candidate.asset_a_id else (candidate.asset_b, candidate.asset_a)
    candidate.status = DedupStatus.merged
    candidate.kept_asset_id = keeper.id
    merge_assets(db, keeper=keeper, loser=loser)
    return candidate
