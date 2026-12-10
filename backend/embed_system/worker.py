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
from config import SQS_QUEUE_URL
from sqs import client, receive_messages, delete_messages, message_unpacker

logger = logging.getLogger(__name__)
MAX_CLAIM_FAILURES = 8
MAX_ATTEMPTS = 2  # claims per track before it's dead-lettered (attempts is incremented at claim time)
BATCH_LIMIT = 20  # default for claim_jobs; the SQS loop claims one track per message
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
            return True
        except Exception as e:
            logger.exception(f'Failed to push embedded previews {e}')
            await db.rollback()
            return False

async def nothing_left_to_do(uri):
    async with SessionLocal() as db:
        status = await db.scalar(select(Track.embed_status).where(Track.isrc == uri))
    return status in (None, EmbedStatus.COMPLETED, EmbedStatus.FAILED)



def return_messages(messages):
    """Shutdown: make unprocessed messages visible again now, instead of after the visibility timeout."""
    if messages:
        client().change_message_visibility_batch(QueueUrl=SQS_QUEUE_URL, Entries=[
            {"Id": str(i), "ReceiptHandle": m["ReceiptHandle"], "VisibilityTimeout": 0}
            for i, m in enumerate(messages)])


async def handle_batch(messages, model, stop):
    """Process up to 10 SQS messages. A message is deleted only when the DB says there is nothing left to do for it."""
    finished = []   # messages to delete: embedded and saved, duplicates, or junk
    embedded = []   # (message, vector row) waiting for one DB write
    for i, msg in enumerate(messages):
        if stop.is_set():
            # not claimed yet, so nothing to release in the DB; just hand the messages back
            await asyncio.to_thread(return_messages, messages[i:])
            break
        try:
            uri = message_unpacker(msg["Body"])["uri"]
        except (ValueError, KeyError):
            # no DLQ: a message we can never read would otherwise come back every visibility timeout, forever
            logger.error(f"malformed message, deleting: {msg['Body'][:200]}")
            finished.append(msg)
            continue

        async with SessionLocal() as db:
            claimed = await claim_jobs(db, limit=1, uris=[uri])
        if not claimed:
            if await nothing_left_to_do(uri):
                finished.append(msg)   # duplicate or already done/failed: consume it
            # else: in_progress under another worker; leave it, it comes back after the timeout
            continue

        preview = claimed[0]
        if preview.attempts > MAX_ATTEMPTS:
            # poison: claimed past the limit without ever reaching a failure handler (crashed the worker); don't try again
            logger.warning(f"{preview.isrc} exceeded {MAX_ATTEMPTS} attempts without completing, dead-lettering")
            await record_preview_failure(preview)   # marks failed; the next delivery of this message gets deleted
            continue
        # per-track temp dir: OS temp folder locally, /tmp in the container; deleted on exit even if embedding fails
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
            filepath = await download_preview(preview.isrc, tmp_dir)
            vector = await asyncio.to_thread(embed_track, filepath, model) if filepath else None

        if vector is not None:
            embedded.append((msg, {'isrc': preview.isrc, 'embedding': vector}))
        else:
            # back to pending (or failed at the limit). Message is NOT deleted: SQS redelivers it after
            # the visibility timeout, and that redelivery is the retry.
            await record_preview_failure(preview)

    if embedded and await catalog_preview_embeds([row for _, row in embedded]):
        finished += [msg for msg, _ in embedded]   # delete only after the vectors are committed
        logger.info(f'Embedded and pushed {len(embedded)} previews')
    await asyncio.to_thread(delete_messages, finished)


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
    model = load_model()
    failures = 0
    fatal = False
    while not stop.is_set():
        try:
            # long poll: waits up to 20 s for work, so no sleep/backoff is needed when the queue is empty
            messages = await asyncio.to_thread(receive_messages)
            if messages:
                if stop.is_set():  # a signal arrived while we were waiting
                    await asyncio.to_thread(return_messages, messages)
                    break
                logger.debug(f'received {len(messages)} messages, processing')
                await handle_batch(messages, model, stop)
            failures = 0
        except Exception:
            # SQS or DB unreachable. Undeleted messages come back after the visibility timeout.
            failures += 1
            logger.exception(f"receive/claim failed ({failures}/{MAX_CLAIM_FAILURES})")
            if failures >= MAX_CLAIM_FAILURES:
                logger.critical("SQS or database unreachable, exiting")
                fatal = True
                break
            try:
                await asyncio.wait_for(stop.wait(), timeout=min(2 ** failures, 30))
            except asyncio.TimeoutError:
                pass
    logger.info('Shutting down, closing db connections')
    await engine.dispose()
    if fatal:
        logger.error("Worker exited after repeated receive/claim failures")
        return 1
    logger.info("Worker stopped cleanly")
    return 0



if __name__ == "__main__":
    setup_logging()
    sys.exit(asyncio.run(main()))
