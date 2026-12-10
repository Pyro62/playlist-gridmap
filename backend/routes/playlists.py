from fastapi import APIRouter, HTTPException, status
from spotify_scraper import AsyncSpotifyClient
from models import Track as TrackModel, PreviewEmbedding, EmbedStatus
from database import SessionLocal
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
import asyncio
import logging
import numpy as np
from projection import project
logger = logging.getLogger(__name__)
from sqs import send_uris
router = APIRouter()  
BATCH_LIMIT = 500
# track limit for super large playlists, so we only ingest batchlimit at a time

def validate_playlist_url(playlist_url: str): # todo make validator and pass it in
    return


@router.post("/playlist/ingest")
async def get_playlist_tracks(playlist_id: str):
    async with AsyncSpotifyClient() as client:
        try:    
            playlist = await client.get_playlist(playlist_id, max_tracks=None)
            data = playlist.to_dict()
        except Exception as e:
            logger.exception(f"Something went wrong with playlist {playlist_id}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Playlist ingestion failed, Error: {str(e)}"
            )
    trackVector = []
    for playlist_track in data.get('tracks') or []: # if data.get() yields none then iterate through empty
        track = playlist_track.get('track')
        if not track:
            continue
        
        artist_names = ", ".join(a['name'] for a in track.get('artists', []))
        album_name = track['album']['name'] if track.get('album') else None
        image_url = track['images'][0]['url'] if track.get('images') else None

        trackVector.append(
            {
                "isrc": track['uri'],  # should be isrc but whatever
                "name": track.get('name'),
                "artist": artist_names,
                "album": album_name,
                "duration_ms": track.get('duration_ms'),
                "image_url": image_url,

        })
    if trackVector:
        async with SessionLocal() as db: # pushes tracks into db.
            try:
                for i in range(0, len(trackVector), BATCH_LIMIT):
                    batch = trackVector[i:i + BATCH_LIMIT]
                    await db.execute(
                        insert(TrackModel).values(batch).on_conflict_do_nothing(index_elements=['isrc'])
                    )
                await db.commit()
            except Exception:
                logger.exception(f"Failed to push tracks for playlist {playlist_id}")
                await db.rollback()

        # queue every track in this playlist that's still pending: new ones, plus older ones whose
        # first send failed. Re-requesting a playlist heals it. Duplicates are harmless (the worker's
        # claim drops them), so this runs even if the insert above failed.
        try:
            async with SessionLocal() as db:
                pendingUris = (await db.execute(
                    select(TrackModel.isrc).where(
                        TrackModel.isrc.in_([t["isrc"] for t in trackVector]),
                        TrackModel.embed_status == EmbedStatus.PENDING,
                    )
                )).scalars().all()
            if pendingUris:
                failed = await asyncio.to_thread(send_uris, pendingUris)
                if failed:
                    logger.warning(f"{len(failed)} pending tracks not queued; re-request the playlist or run a sweep")
        except Exception:
            logger.exception("Queueing pending tracks failed; tracks saved but not queued.")
    return {
        'name': data.get('name'),
        'description': data.get('description'),
        'total_tracks': data.get('total_tracks'),
        'share_url': data.get('share_url')
    }

@router.get("/playlist/display")
async def display_playlist(playlist_id: str): # grab all tracks in playlist, up to limit, pull embeddings from db, umap, return
    async with AsyncSpotifyClient() as client:
        try:    
            playlist = await client.get_playlist(playlist_id, max_tracks=None)
            data = playlist.to_dict()
        except Exception as e:
            logger.exception(f"Something went wrong with playlist {playlist_id}")
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Playlist ingestion failed, Error: {str(e)}"
            )
    trackArr = []
    for playlist_track in data.get('tracks') or []: # if data.get() yields none then iterate through empty
        track = playlist_track.get('track')
        if track and track.get('uri'):
            trackArr.append(track['uri'])
    trackArr = list(dict.fromkeys(trackArr))  # playlists can repeat a track; keep first occurrence

    # only tracks the worker has already embedded come back; the rest are still pending or have no preview
    async with SessionLocal() as db:
        rows = (await db.execute(
            select(TrackModel.isrc, TrackModel.name, TrackModel.artist, TrackModel.image_url, PreviewEmbedding.embedding)
            .join(PreviewEmbedding, PreviewEmbedding.isrc == TrackModel.isrc)
            .where(TrackModel.isrc.in_(trackArr))
        )).all()

    vectors = np.stack([np.asarray(r.embedding, dtype=np.float32) for r in rows]) if rows else np.empty((0, 512))
    coords, method = await asyncio.to_thread(project, vectors)  # UMAP is CPU-heavy; keep the event loop free

    return {
        'name': data.get('name'),
        'total_tracks': len(trackArr),
        'embedded': len(rows),
        'missing': len(trackArr) - len(rows),
        'method': method,
        'points': [
            {
                'uri': r.isrc,
                'title': r.name,
                'artist': r.artist,
                'image_url': r.image_url,
                'x': float(x),
                'y': float(y),
            }
            for r, (x, y) in zip(rows, coords)
        ],
    }
