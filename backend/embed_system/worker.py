from sqlalchemy import select, func, update, or_, and_
from database import SessionLocal, engine
import os
import tempfile
from datetime import timedelta
from sqlalchemy.dialects.postgresql import insert
from models import Track, PreviewEmbedding, DeadLetterPreview, EmbedStatus
import asyncio
from spotify_scraper import AsyncSpotifyClient
from config import CLAP_CHECKPOINT
from pathlib import Path
from config import setup_logging
import logging
import signal
import sys

logger = logging.getLogger(__name__)
MAX_CLAIM_FAILURES = 8
MAX_ATTEMPTS = 2  # claims per track before it's dead-lettered (attempts is incremented at claim time)
BATCH_LIMIT = 20
model = None
def load_model():
    global model
    if model is None:
        if not Path(CLAP_CHECKPOINT).exists():
            raise RuntimeError(f'CLAP_CHECKPOINT not found at {CLAP_CHECKPOINT}')
        import laion_clap
        m = laion_clap.CLAP_Module(enable_fusion=False, amodel='HTSAT-base')
        m.load_ckpt(CLAP_CHECKPOINT)
        model = m
    return model

CLAIM_TIMEOUT = timedelta(minutes   =10)  # in_progress older than this is assumed abandoned (crash, Spot interruption)

async def claim_jobs(session, limit=BATCH_LIMIT, uris=None):
    """Atomically claim up to `limit` tracks for embedding and return them. Empty list = no work.

    Candidates: pending, or in_progress with a stale claim. If `uris` is given, only those tracks
    (Track.isrc holds the Spotify URI). FOR UPDATE SKIP LOCKED makes concurrent workers skip rows
    another worker is mid-claim on instead of blocking or double-claiming.
    Claimed rows go to in_progress, claimed_at = now(), attempts + 1 (crashes count toward the poison limit).
    Does not embed or set completed/failed; that's the caller's loop.
    """
    stale_before = func.now() - CLAIM_TIMEOUT
    candidates = (
        select(Track.id)
        .where(
            or_(
                Track.embed_status == EmbedStatus.PENDING,
                and_(Track.embed_status == EmbedStatus.IN_PROGRESS, Track.claimed_at < stale_before),
            )
        )
        .order_by(Track.id)
        .limit(limit)
        .with_for_update(skip_locked=True)
    )
    if uris: # stub for later ticket system
        candidates = candidates.where(Track.isrc.in_(uris))

    result = await session.execute(
        update(Track)
        .where(Track.id.in_(candidates))
        .values(
            embed_status=EmbedStatus.IN_PROGRESS,
            claimed_at=func.now(),
            attempts=Track.attempts + 1,
        )
        .returning(Track)
        .execution_options(synchronize_session=False)
    )
    tracks = result.scalars().all()
    await session.commit()
    logger.debug(f'claimed {len(tracks)} tracks')
    return tracks


def owned(track):
    # fencing: only touch the row if it's still our claim. If our claim went stale and another
    # worker reclaimed it, claimed_at changed and our late write must not clobber theirs.
    return and_(
        Track.id == track.id,
        Track.embed_status == EmbedStatus.IN_PROGRESS,
        Track.claimed_at == track.claimed_at,
    )

async def record_preview_failure(track):
    """Retry (back to pending) until MAX_ATTEMPTS, then dead-letter + mark failed in one transaction."""
    async with SessionLocal() as db:
        try:
            if track.attempts >= MAX_ATTEMPTS:
                result = await db.execute(
                    update(Track).where(owned(track))
                    .values(embed_status=EmbedStatus.FAILED, claimed_at=None)
                )
                if result.rowcount == 0:
                    logger.warning(f"lost claim on {track.isrc}, skipping dead-letter")
                    return
                # upsert: a track retried via the admin side door can be dead-lettered again; refresh failed_at instead of violating unique(isrc)
                await db.execute(
                    insert(DeadLetterPreview)
                    .values(isrc=track.isrc, name=track.name, artist=track.artist)
                    .on_conflict_do_update(index_elements=["isrc"], set_={"failed_at": func.now()})
                )
                logger.warning(f"Dead-lettered after {track.attempts} attempts: {track.isrc} , {track.name} , {track.artist}")
            else:
                await db.execute(
                    update(Track).where(owned(track))
                    .values(embed_status=EmbedStatus.PENDING, claimed_at=None)
                )
            await db.commit()
        except Exception as e:
            logger.exception(f"failed to record failure for {track.isrc}: {e}")
            await db.rollback()  # track stays in_progress; reclaimed once the claim goes stale

async def release_claims(tracks):
    """Shutdown: hand unprocessed claims back as pending and refund the attempt they never used."""
    if not tracks:
        return
    async with SessionLocal() as db:
        try:
            released = 0
            for track in tracks:
                result = await db.execute(
                    update(Track).where(owned(track))
                    .values(embed_status=EmbedStatus.PENDING, claimed_at=None, attempts=Track.attempts - 1)
                )
                released += result.rowcount
            await db.commit()
            logger.info(f"released {released} unprocessed claims")
        except Exception as e:
            logger.exception(f"failed to release claims: {e}")  # they'll be reclaimed once stale
            await db.rollback()

async def download_preview(uri: str, dest: str):
        try:
            async with AsyncSpotifyClient() as client:
                track = await client.get_track(uri)
                filename = uri[14:]
                preview_path = await client.download_preview(entity=track, dest=dest, filename=f"{filename}.mp3")
                logger.debug(f"downloaded preview for {track.name}")
                if os.path.exists(preview_path):
                    return preview_path
        except Exception as e:
            logger.warning(f"No preview downloaded for {uri}, error: {e}")
            return None

def embed_track(filepath, model):
    try:
        embedding = model.get_audio_embedding_from_filelist([filepath], use_tensor=False)
        vector = embedding[0].tolist()
        return vector
    except Exception as e:
        logger.exception(f"Error generating embedding for {filepath}: {e}")
        return None


async def catalog_preview_embeds(vectors):
    # embeddings + completed in one transaction: never 'completed' without a vector.
    # On failure tracks stay in_progress and get reclaimed once stale.
    async with SessionLocal() as db:
        try:
            await db.execute(insert(PreviewEmbedding).values(vectors).on_conflict_do_nothing(index_elements=['isrc']))
            # no ownership fence here: the vector exists, so completed is correct whoever holds the claim
            await db.execute(
                update(Track)
                .where(Track.isrc.in_([v['isrc'] for v in vectors]))
                .values(embed_status=EmbedStatus.COMPLETED, claimed_at=None)
            )
            await db.commit()
        except Exception as e:
            logger.exception(f'Failed to push embedded previews {e}')
            await db.rollback()




max_sleep = 10
sleep_time = 2
async def main():
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    def request_stop():
        if stop.is_set():
            logger.warning("Second signal received, forcing exit")
            os._exit(1)
        logger.info("Stop requested, finishing current track")
        stop.set()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, request_stop)
        except NotImplementedError:
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(request_stop))
    global sleep_time
    model = load_model()
    claimFailures = 0
    fatal = False
    while not stop.is_set():
        previewVectors = []
        try:
            async with SessionLocal() as db:
                previewUnembeddeds = await claim_jobs(db)
            claimFailures = 0
        except Exception:
            claimFailures+=1
            logger.exception(f"claim failed ({claimFailures}/{MAX_CLAIM_FAILURES})")
            if claimFailures >= MAX_CLAIM_FAILURES:
                logger.critical("Database unreachable, exiting")
                fatal = True
                break
            try:
                await asyncio.wait_for(stop.wait(), timeout=min(2 ** claimFailures, 30))
            except asyncio.TimeoutError:
                pass
            continue
        if not previewUnembeddeds:
            logger.debug('pulled no unembeddeds, sleeping.')
            try:
                await asyncio.wait_for(stop.wait(), timeout=sleep_time)
            except asyncio.TimeoutError:
                pass
            sleep_time = min(sleep_time * 2, max_sleep) # if theres no work, sleep longer every check
            continue

        sleep_time = 2
        logger.debug('pulled previews, processing')
        for i, preview in enumerate(previewUnembeddeds):
            if stop.is_set():
                await release_claims(previewUnembeddeds[i:])
                break
            if preview.attempts > MAX_ATTEMPTS:
                # poison: claimed past the limit without ever reaching a failure handler (crashed the worker); don't try again
                logger.warning(f"{preview.isrc} exceeded {MAX_ATTEMPTS} attempts without completing, dead-lettering")
                await record_preview_failure(preview)
                continue
            # per-track temp dir: OS temp folder locally, /tmp in the container; deleted on exit even if embedding fails
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
                filepath = await download_preview(preview.isrc, tmp_dir)
                vector = await asyncio.to_thread(embed_track, filepath, model) if filepath else None

            if vector is not None:
                previewVectors.append({
                    'isrc': preview.isrc,
                    'embedding': vector
                })
            else: # no file or embed failed, handle deadletter
                await record_preview_failure(preview)

        if previewVectors:
            await catalog_preview_embeds(previewVectors)
            logger.info(f'Embedded and pushed {len(previewVectors)} previews')
    logger.info('Shutting down, closing db connections')
    await engine.dispose()
    if fatal:
        logger.error("Worker exited after repeated claim failures")
        return 1
    logger.info("Worker stopped cleanly")
    return 0



if __name__ == "__main__":
    setup_logging()
    sys.exit(asyncio.run(main()))
