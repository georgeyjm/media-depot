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
from typing import Any, Literal, Optional

import imagehash
import pillow_heif
from PIL import Image, ImageOps
from sqlalchemy import delete, select, text, update, or_, and_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, selectinload

from app.config import settings
from app.models import Creator, DedupCandidate, DedupLastDecision, MediaAsset, MediaFingerprint, Post, PostMedia
from app.models.enums import MEDIA_TYPE_PRIORITY, DedupStatus, MediaType
from app.utils.db import delete_orphaned_media_files, has_live_video, to_absolute_media_path, to_relative_media_path
from app.utils.download import hash_file
from app.utils.user_settings import get_user_settings


pillow_heif.register_heif_opener()

FINGERPRINT_ALGO = 'phash64-v1'
TRASH_DIR = settings.MEDIA_ROOT_DIR / '.trash'
MERGE_LOG = settings.MEDIA_ROOT_DIR / 'dedup.log'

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
        {'phash': phash, 'algo': FINGERPRINT_ALGO, 'asset_id': asset_id, 'threshold': get_user_settings(db).dedup_threshold},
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


def rescan_candidates(db: Session) -> int:
    '''Repeat the candidate search for every fingerprinted asset, e.g. after raising the threshold. Does not commit.

    Returns:
        Number of new candidates.
    '''
    fingerprints = db.query(MediaFingerprint).filter_by(algo=FINGERPRINT_ALGO).all()
    return sum(queue_candidates(db, fingerprint.media_asset_id, fingerprint.phash) for fingerprint in fingerprints)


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
        is_live = any(has_live_video(db, ref.post_id, ref.position) for ref in asset.post_media_refs)
        asset.media_type = MediaType.live_photo if is_live else MediaType.image
    db.commit()

    new_candidates = 0
    for asset in assets:
        fingerprint = db.get(MediaFingerprint, asset.id)
        if fingerprint and fingerprint.algo == FINGERPRINT_ALGO:
            new_candidates += queue_candidates(db, asset.id, fingerprint.phash)
    db.commit()
    return len(assets), new_candidates


def _unused_path(path: Path) -> Path:
    return path.with_name(f'{path.stem}_{uuid.uuid4().hex[:8]}{path.suffix}') if path.exists() else path


def _move_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(source, destination)


def _log(message: str) -> None:
    '''Append to the merge log, which tells where the files in the trash came from.'''
    try:
        with MERGE_LOG.open('a', encoding='utf-8') as f:
            f.write(f'{datetime.now(timezone.utc).isoformat(timespec="seconds")} {message}\n')
    except OSError as e:
        print(f'Failed to write {MERGE_LOG}: {e}. Message: {message}')


def _row_values(row: Any) -> dict[str, Any]:
    '''Column values of an ORM row as JSON-compatible data.'''
    values = {column.name: getattr(row, column.name) for column in row.__table__.columns}
    return {name: value.isoformat() if isinstance(value, datetime) else value for name, value in values.items()}


def _insert_row(db: Session, model: Any, values: dict[str, Any]) -> bool:
    '''Re-insert a row saved by _row_values. Returns False if it conflicts with an existing row.'''
    values = {
        name: datetime.fromisoformat(value) if value and name.endswith('_at') else value
        for name, value in values.items()
    }
    statement = insert(model).values(**values).on_conflict_do_nothing().returning(model.__table__.primary_key.columns.values()[0])
    return db.execute(statement).first() is not None


def _save_last_decision(db: Session, candidate_id: int, merge_snapshot: Optional[dict[str, Any]]) -> None:
    values = {'candidate_id': candidate_id, 'merge_snapshot': merge_snapshot}
    db.execute(insert(DedupLastDecision).values(id=1, **values).on_conflict_do_update(index_elements=['id'], set_=values))


def merge_assets(db: Session, keeper: MediaAsset, loser: MediaAsset, candidate_id: Optional[int] = None) -> None:
    '''
    Merge `loser` into `keeper`: re-point every reference, delete the loser row and move its file to the trash.
    With a candidate_id (a manual decision), everything changed is saved so undo_last_decision can restore it.
    Commits. Caller-made changes in the same session are committed with it.
    '''
    if keeper.id == loser.id:
        raise ValueError('Cannot merge an asset into itself')

    # Flush first so a candidate the caller just marked resolved is not treated as pending
    db.flush()
    keeper_id, loser_id = keeper.id, loser.id
    loser_file_path, keeper_file_path = loser.file_path, keeper.file_path
    source = to_absolute_media_path(loser_file_path)
    trash_path = None
    if loser_file_path != keeper_file_path and source.exists():
        trash_path = _unused_path(TRASH_DIR / to_relative_media_path(source))

    fingerprint = db.get(MediaFingerprint, loser_id)
    asset_id_columns = ('asset_a_id', 'asset_b_id', 'kept_asset_id')
    loser_candidates = db.query(DedupCandidate).filter(
        or_(*(getattr(DedupCandidate, column) == loser_id for column in asset_id_columns)),
    ).all()
    snapshot: dict[str, Any] = {
        'loser': _row_values(loser),
        'fingerprint': _row_values(fingerprint) if fingerprint else None,
        'trash_path': to_relative_media_path(trash_path) if trash_path else None,
        'keeper_id': keeper_id,
        'keeper_media_type': keeper.media_type,
        'repointed_post_media_ids': [],
        'removed_post_media': [],
        'thumbnail_post_ids': list(db.scalars(select(Post.id).where(Post.thumbnail_asset_id == loser_id))),
        'profile_pic_creator_ids': list(db.scalars(select(Creator.id).where(Creator.profile_pic_asset_id == loser_id))),
        'pending_candidates': [_row_values(c) for c in loser_candidates if c.status == DedupStatus.pending],
        # Resolved candidates stay, but lose their reference to the loser (ON DELETE SET NULL)
        'resolved_candidates': [
            {'id': c.id, 'columns': [column for column in asset_id_columns if getattr(c, column) == loser_id]}
            for c in loser_candidates if c.status != DedupStatus.pending
        ],
    }

    # PostMedia: re-point. If the post already links the keeper, only one of the two rows can stay
    # (uq_post_media_asset): the keeper's, unless only the loser's is a live photo. Its video is
    # paired by position, so dropping that row would hide the video.
    keeper_refs = {ref.post_id: ref for ref in db.query(PostMedia).filter_by(media_asset_id=keeper_id)}
    affected_post_ids = set(snapshot['thumbnail_post_ids'])
    for post_media in db.query(PostMedia).filter_by(media_asset_id=loser_id).all():
        affected_post_ids.add(post_media.post_id)
        keeper_ref = keeper_refs.get(post_media.post_id)
        if keeper_ref:
            loser_stays = (
                has_live_video(db, post_media.post_id, post_media.position)
                and not has_live_video(db, keeper_ref.post_id, keeper_ref.position)
            )
            removed = keeper_ref if loser_stays else post_media
            snapshot['removed_post_media'].append(_row_values(removed))
            db.delete(removed)
            db.flush()  # Before re-pointing, or both rows would briefly link the keeper
            if not loser_stays:
                continue
        snapshot['repointed_post_media_ids'].append(post_media.id)
        post_media.media_asset_id = keeper_id

    db.execute(update(Post).where(Post.thumbnail_asset_id == loser_id).values(thumbnail_asset_id=keeper_id))
    db.execute(update(Creator).where(Creator.profile_pic_asset_id == loser_id).values(profile_pic_asset_id=keeper_id))

    if MEDIA_TYPE_PRIORITY.get(loser.media_type, 0) > MEDIA_TYPE_PRIORITY.get(keeper.media_type, 0):
        keeper.media_type = loser.media_type

    if candidate_id is not None:
        _save_last_decision(db, candidate_id, snapshot)

    db.flush()
    db.execute(delete(DedupCandidate).where(
        DedupCandidate.status == DedupStatus.pending,
        or_(DedupCandidate.asset_a_id == loser_id, DedupCandidate.asset_b_id == loser_id),
    ), execution_options={'synchronize_session': False})
    # Core delete so no ORM relationship cascade can fire. The DB cascades the fingerprint
    # and nulls the asset ids of resolved candidates.
    db.execute(delete(MediaAsset).where(MediaAsset.id == loser_id), execution_options={'synchronize_session': False})
    db.expunge(loser)
    db.commit()
    db.expire_all()

    if trash_path:
        try:
            _move_file(source, trash_path)
        except OSError as e:
            print(f'Merged asset {loser_id} into {keeper_id} but failed to trash {loser_file_path}: {e}')
    _log(
        f'{"MERGE" if candidate_id is not None else "AUTO-MERGE (identical bytes)"} kept #{keeper_id} "{keeper_file_path}", '
        f'removed #{loser_id} "{loser_file_path}" -> "{snapshot["trash_path"]}", posts {sorted(affected_post_ids)}'
    )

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


def _pending_filter(db: Session):
    '''Open tasks. Pairs beyond the current threshold (it was lowered) stay hidden until it is raised again.'''
    return and_(
        DedupCandidate.status == DedupStatus.pending,
        DedupCandidate.asset_a_id.is_not(None),
        DedupCandidate.asset_b_id.is_not(None),
        DedupCandidate.distance <= get_user_settings(db).dedup_threshold,
    )


def count_pending_candidates(db: Session) -> int:
    return db.query(DedupCandidate).filter(_pending_filter(db)).count()


def get_next_candidate(db: Session, exclude: list[int], prefer: Optional[int] = None) -> Optional[DedupCandidate]:
    '''Next pending task: the `prefer` id if still pending, then closest pair first, then oldest.'''
    asset_loads = [
        selectinload(relationship).options(
            selectinload(MediaAsset.post_media_refs).selectinload(PostMedia.post).selectinload(Post.platform),
            selectinload(MediaAsset.thumbnail_of_posts).selectinload(Post.platform),
        )
        for relationship in (DedupCandidate.asset_a, DedupCandidate.asset_b)
    ]
    query = db.query(DedupCandidate).options(*asset_loads).filter(_pending_filter(db))
    if exclude:
        query = query.filter(DedupCandidate.id.not_in(exclude))
    return query.order_by(DedupCandidate.id != (prefer or 0), DedupCandidate.distance, DedupCandidate.id).first()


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
        _save_last_decision(db, candidate.id, None)
        db.commit()
        return candidate

    if keep_asset_id not in (candidate.asset_a_id, candidate.asset_b_id):
        raise ValueError(f'Asset {keep_asset_id} is not part of dedup candidate {candidate_id}')
    keeper, loser = (candidate.asset_a, candidate.asset_b) if keep_asset_id == candidate.asset_a_id else (candidate.asset_b, candidate.asset_a)
    candidate.status = DedupStatus.merged
    candidate.kept_asset_id = keeper.id
    merge_assets(db, keeper=keeper, loser=loser, candidate_id=candidate.id)
    return candidate


class UndoError(Exception):
    '''The last decision can no longer be undone. The message is shown to the user.'''


def _restore_merge(db: Session, snapshot: dict[str, Any]) -> int:
    '''
    Reverse merge_assets from its snapshot. Commits.

    Returns:
        Number of references that could not be restored because their post is gone.
    '''
    loser = dict(snapshot['loser'])
    loser_id = loser['id']

    # Find the file: normally in the trash, or still in place if moving it there had failed
    original = to_absolute_media_path(loser['file_path'])
    trashed = settings.MEDIA_ROOT_DIR / snapshot['trash_path'] if snapshot['trash_path'] else None
    restored = original
    if trashed and trashed.exists():
        restored = _unused_path(original)
        loser['file_path'] = to_relative_media_path(restored)
    elif original.exists() and hash_file(original) == loser['checksum_sha256']:
        trashed = None
    else:
        raise UndoError('Cannot undo: the removed file is no longer in the trash')

    _insert_row(db, MediaAsset, loser)
    if snapshot['fingerprint']:
        _insert_row(db, MediaFingerprint, snapshot['fingerprint'])

    # Rows deleted since the merge simply do not match, and are counted as missing
    no_sync = {'synchronize_session': False}
    done = db.execute(
        update(PostMedia).where(PostMedia.id.in_(snapshot['repointed_post_media_ids'])).values(media_asset_id=loser_id),
        execution_options=no_sync,
    ).rowcount
    done += db.execute(
        update(Post).where(Post.id.in_(snapshot['thumbnail_post_ids'])).values(thumbnail_asset_id=loser_id),
        execution_options=no_sync,
    ).rowcount
    done += db.execute(
        update(Creator).where(Creator.id.in_(snapshot['profile_pic_creator_ids'])).values(profile_pic_asset_id=loser_id),
        execution_options=no_sync,
    ).rowcount
    for post_media in snapshot['removed_post_media']:
        if db.get(Post, post_media['post_id']):
            done += _insert_row(db, PostMedia, post_media)
    wanted = sum(len(snapshot[key]) for key in (
        'repointed_post_media_ids', 'thumbnail_post_ids', 'profile_pic_creator_ids', 'removed_post_media',
    ))
    if wanted and not done:
        raise UndoError('Cannot undo: the posts that used the removed image have been deleted')

    db.execute(
        update(MediaAsset).where(MediaAsset.id == snapshot['keeper_id']).values(media_type=snapshot['keeper_media_type']),
        execution_options=no_sync,
    )
    for candidate in snapshot['resolved_candidates']:
        db.execute(
            update(DedupCandidate).where(DedupCandidate.id == candidate['id']).values({column: loser_id for column in candidate['columns']}),
            execution_options=no_sync,
        )
    for candidate in snapshot['pending_candidates']:
        other_id = candidate['asset_b_id'] if candidate['asset_a_id'] == loser_id else candidate['asset_a_id']
        if other_id and db.get(MediaAsset, other_id):
            _insert_row(db, DedupCandidate, candidate)

    # File before commit: a failed move must leave the merge as it was
    if trashed:
        _move_file(trashed, restored)
    try:
        db.commit()
    except Exception:
        if trashed:
            _move_file(restored, trashed)
        raise
    _log(f'UNDO restored #{loser_id} "{loser["file_path"]}", separate from #{snapshot["keeper_id"]} again')
    return wanted - done


def undo_last_decision(db: Session, candidate_id: int) -> tuple[Optional[int], int]:
    '''
    Undo the last manual decision and reopen its task. Commits.

    Args:
        candidate_id: The decision the user means to undo; refused if it is not the last one (e.g. a second tab)

    Returns:
        (id of the reopened task or None if the kept image is gone, number of references that could not be restored)

    Raises:
        UndoError: it cannot be undone (anymore)
    '''
    decision = db.query(DedupLastDecision).with_for_update().first()
    if decision is None:
        raise UndoError('This decision can no longer be undone')
    if decision.candidate_id != candidate_id:
        raise UndoError('Only the last decision can be undone')

    snapshot = decision.merge_snapshot
    try:
        db.delete(decision)
        db.execute(
            update(DedupCandidate).where(DedupCandidate.id == candidate_id)
            .values(status=DedupStatus.pending, kept_asset_id=None, resolved_at=None),
            execution_options={'synchronize_session': False},
        )
        db.flush()
        db.expire_all()
        missing = 0
        if snapshot:
            missing = _restore_merge(db, snapshot)
            db.expire_all()
            # If the keeper's own posts were deleted since the merge, only the re-pointed references kept it alive
            keeper = db.get(MediaAsset, snapshot['keeper_id'])
            if keeper:
                keeper_label = f'#{keeper.id} "{keeper.file_path}"'
                if delete_orphaned_media_files(db, [keeper]):
                    _log(f'UNDO deleted {keeper_label}, no longer used by any post')
                db.flush()
                db.expire_all()
        candidate = db.get(DedupCandidate, candidate_id)
        reopened = candidate is not None and candidate.asset_a_id is not None and candidate.asset_b_id is not None
        if not snapshot and not reopened:
            raise UndoError('Cannot undo: one of the images has been deleted')
        db.commit()
    except UndoError:
        # Permanent: drop the record so undo is no longer offered
        db.rollback()
        db.query(DedupLastDecision).filter_by(candidate_id=candidate_id).delete()
        db.commit()
        raise
    return candidate_id if reopened else None, missing
