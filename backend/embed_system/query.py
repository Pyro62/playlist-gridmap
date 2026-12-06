from sqlalchemy import select
from database import SessionLocal, engine
import os
import tempfile
from sqlalchemy.dialects.postgresql import insert
from models import Track, PreviewEmbedding, DeadLetterPreview
from collections import Counter
import asyncio
from spotify_scraper import AsyncSpotifyClient
from config import CLAP_CHECKPOINT
from pathlib import Path
from config import setup_logging
import logging
import signal

logger = logging.getLogger(__name__)

DEAD_LETTER_PREVIEW_THRESHOLD = 2
dead_letters_preview_counter = Counter()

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

async def catalog_dead_letter(deadLetter):
    async with SessionLocal() as db:
        try:
            db.add(deadLetter)
            await db.commit()
        except Exception as e:
            logger.exception(f'failed to catalog deadletter error: {e}')
            await db.rollback()

async def record_preview_failure(track):
    # count a failure; once it hits the threshold, dead-letter it so it stops getting pulled
    dead_letters_preview_counter[track.isrc] += 1
    if dead_letters_preview_counter[track.isrc] >= DEAD_LETTER_PREVIEW_THRESHOLD:
        dead_letter = DeadLetterPreview(isrc=track.isrc, name=track.name, artist=track.artist)
        logger.warning(f"Removing Dead Letter From Queue: {track.isrc} , {track.name} , {track.artist}")
        await catalog_dead_letter(dead_letter)
        del dead_letters_preview_counter[track.isrc]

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
    async with SessionLocal() as db:
        try:
            await db.execute(insert(PreviewEmbedding).values(vectors).on_conflict_do_nothing(index_elements=['isrc']))
            await db.commit()
        except Exception as e:
            logger.exception(f'Failed to push embedded previews {e}')
            await db.rollback()

BATCH_LIMIT = 20
async def get_unembedded_previews():
    tracks = []
    async with SessionLocal() as db:
            try:
                 result = await db.execute(
                        select(Track)
                        .join(PreviewEmbedding, Track.isrc == PreviewEmbedding.isrc, isouter=True)
                        .join(DeadLetterPreview, Track.isrc == DeadLetterPreview.isrc, isouter=True) # Join deadletters
                        .where(PreviewEmbedding.isrc.is_(None))
                        .where(DeadLetterPreview.isrc.is_(None))                             # Filter them out!
                        .limit(BATCH_LIMIT)
                    )
                 tracks = result.scalars().all()
                 logger.debug(f'pulled {len(tracks)} unembedded previews')
            except Exception as e:
                 logger.exception(f"Error handling unembedded preview retrieval: {str(e)}")
                 await db.rollback()
    return tracks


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
    while not stop.is_set():
        previewVectors = []
        previewUnembeddeds = await get_unembedded_previews()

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
        for preview in previewUnembeddeds:
            if stop.is_set(): break
            # per-track temp dir: OS temp folder locally, /tmp in the container; deleted on exit even if embedding fails
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp_dir:
                filepath = await download_preview(preview.isrc, tmp_dir)
                vector = await asyncio.to_thread(embed_track, filepath, model) if filepath else None

            if vector is not None:
                previewVectors.append({
                    'isrc': preview.isrc,
                    'embedding': vector
                })
                dead_letters_preview_counter.pop(preview.isrc, None)
            else: # no file or embed failed, handle deadletter
                await record_preview_failure(preview)

        if previewVectors:
            await catalog_preview_embeds(previewVectors)
            logger.info(f'Embedded and pushed {len(previewVectors)} previews')
    logger.info('Shutdown requested, closing db connections')
    await engine.dispose()
    logger.info('Worker stopped cleanly')



if __name__ == "__main__":
    setup_logging()
    asyncio.run(main())
