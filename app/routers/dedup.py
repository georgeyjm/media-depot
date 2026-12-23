from typing import Optional

from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.db import SessionDep
from app.models import DedupLastDecision, MediaAsset, MediaFingerprint
from app.schemas.dedup import (
    DedupAsset,
    DedupCandidateResponse,
    DedupLastDecisionResponse,
    DedupPostRef,
    DedupResolveRequest,
    DedupStatsResponse,
    DedupUndoRequest,
    DedupUndoResponse,
)
from app.utils.dedup import UndoError, count_pending_candidates, get_next_candidate, resolve_candidate, suggest_keeper, undo_last_decision


router = APIRouter()


def _asset_response(asset: MediaAsset, fingerprint: Optional[MediaFingerprint]) -> DedupAsset:
    posts = [
        DedupPostRef(
            post_id=post_media.post.id,
            title=post_media.post.title or post_media.post.caption_text,
            platform=post_media.post.platform.display_name,
            position=post_media.position,
            is_thumbnail=False,
        )
        for post_media in asset.post_media_refs
    ]
    posts += [
        DedupPostRef(post_id=post.id, title=post.title or post.caption_text, platform=post.platform.display_name, position=None, is_thumbnail=True)
        for post in asset.thumbnail_of_posts
    ]
    return DedupAsset(
        id=asset.id,
        file_path=asset.file_path,
        media_type=asset.media_type,
        file_format=asset.file_format,
        file_size=asset.file_size,
        width=fingerprint.width if fingerprint else None,
        height=fingerprint.height if fingerprint else None,
        posts=posts,
    )


def _pending_stats(db: Session) -> DedupStatsResponse:
    decision = db.query(DedupLastDecision).first()
    last_decision = None
    if decision:
        snapshot = decision.merge_snapshot
        kept = db.get(MediaFingerprint, snapshot['keeper_id']) if snapshot else None
        last_decision = DedupLastDecisionResponse(
            candidate_id=decision.candidate_id,
            action='merge' if snapshot else 'distinct',
            kept_width=kept.width if kept else None,
            kept_height=kept.height if kept else None,
        )
    return DedupStatsResponse(pending=count_pending_candidates(db), last_decision=last_decision)


@router.get('/dedup/stats')
def dedup_stats(db: SessionDep) -> DedupStatsResponse:
    '''Number of pending dedup tasks, and the decision that can be undone.'''
    return _pending_stats(db)


@router.get('/dedup/next', response_model=DedupCandidateResponse, responses={204: {'description': 'No pending tasks'}})
def next_dedup_candidate(
    db: SessionDep,
    exclude: str = Query('', description='Comma-separated candidate ids to skip'),
    prefer: Optional[int] = Query(None, description='Candidate id to return first if it is pending'),
):
    '''The next pending dedup task, closest pair first.'''
    exclude_ids = [int(part) for part in exclude.split(',') if part.strip().isdigit()]
    candidate = get_next_candidate(db, exclude_ids, prefer)
    if candidate is None:
        return Response(status_code=204)

    fingerprint_a = db.get(MediaFingerprint, candidate.asset_a_id)
    fingerprint_b = db.get(MediaFingerprint, candidate.asset_b_id)
    keeper = suggest_keeper(candidate.asset_a, fingerprint_a, candidate.asset_b, fingerprint_b)
    return DedupCandidateResponse(
        id=candidate.id,
        distance=candidate.distance,
        suggested_keep_id=keeper.id,
        asset_a=_asset_response(candidate.asset_a, fingerprint_a),
        asset_b=_asset_response(candidate.asset_b, fingerprint_b),
    )


@router.post('/dedup/undo')
def undo_dedup_decision(request: DedupUndoRequest, db: SessionDep) -> DedupUndoResponse:
    '''Undo the last merge / not-duplicate decision and reopen its task.'''
    try:
        reopened_id, missing = undo_last_decision(db, request.candidate_id)
    except UndoError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return DedupUndoResponse(**_pending_stats(db).model_dump(), reopened_id=reopened_id, missing=missing)


@router.post('/dedup/{candidate_id}/resolve')
def resolve_dedup_candidate(candidate_id: int, request: DedupResolveRequest, db: SessionDep) -> DedupStatsResponse:
    '''Merge the pair (keeping keep_asset_id) or mark it as distinct images.'''
    if request.action == 'merge' and request.keep_asset_id is None:
        raise HTTPException(status_code=422, detail='keep_asset_id is required to merge')
    try:
        resolve_candidate(db, candidate_id, request.action, request.keep_asset_id)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    return _pending_stats(db)
