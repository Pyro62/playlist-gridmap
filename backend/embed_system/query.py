from sqlalchemy import select
from database import SessionLocal
import laion_clap
import os
from sqlalchemy.dialects.postgresql import insert
from models import Track, PreviewEmbedding, DeadLetterPreview
from collections import Counter
import asyncio
from spotify_scraper import AsyncSpotifyClient


os.makedirs('tmp', exist_ok=True)

model = laion_clap.CLAP_Module(enable_fusion=False, amodel='HTSAT-base')
model.load_ckpt('music_audioset_epoch_15_esc_90.14.pt')

DEAD_LETTER_PREVIEW_THRESHOLD = 2
dead_letters_preview_counter = Counter()

async def catalog_dead_letter(deadLetter):
    async with SessionLocal() as db:
        try:
            db.add(deadLetter)
            await db.commit()
        except Exception as e:
            print(f'failed to catalog deadletter error: {e}')
            await db.rollback()

async def record_preview_failure(track):
    # count a failure; once it hits the threshold, dead-letter it so it stops getting pulled
    dead_letters_preview_counter[track.isrc] += 1
    if dead_letters_preview_counter[track.isrc] >= DEAD_LETTER_PREVIEW_THRESHOLD:
        dead_letter = DeadLetterPreview(isrc=track.isrc, name=track.name, artist=track.artist)
        print(f"Removing Dead Letter From Queue: {track.isrc} , {track.name} , {track.artist}")
        await catalog_dead_letter(dead_letter)
        del dead_letters_preview_counter[track.isrc]

async def download_preview(uri: str):
        try:
            async with AsyncSpotifyClient() as client:
                track = await client.get_track(uri)
                filename = uri[14:]
                preview_path = await client.download_preview(entity=track, dest='tmp',filename=f"{filename}.mp3")
                print(f"downloading preview for {track.name}")
                if os.path.exists(preview_path):
                    return preview_path
        except Exception as e:
            print(f"Failed preview download for {uri}, error: {e}")
            return None

def embed_track(filepath):
    try:
        embedding = model.get_audio_embedding_from_filelist([filepath], use_tensor=False)
        vector = embedding[0].tolist()
        return vector
    except Exception as e:
        print(f"Error generating embedding for {filepath}: {e}")
        return None
    finally:
        if os.path.exists(filepath):
            os.remove(filepath)


async def catalog_preview_embeds(vectors):
    async with SessionLocal() as db:
        try:
            await db.execute(insert(PreviewEmbedding).values(vectors).on_conflict_do_nothing(index_elements=['isrc']))
            await db.commit()
        except Exception as e:
            print(f'Failed to push embedded previews {e}')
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
                 print(f'pulled {len(tracks)} unembedded previews')
            except Exception as e:
                 print(f"Error handling unembedded preview retrieval: {str(e)}")
                 await db.rollback()
    return tracks

max_sleep = 10
sleep_time = 2
async def main():
    global sleep_time
    while True:
        previewVectors = []
        previewUnembeddeds = await get_unembedded_previews()

        if not previewUnembeddeds:
            print('pulled no unembeddeds, sleeping.')
            await asyncio.sleep(sleep_time)
            sleep_time = min(sleep_time * 2, max_sleep) # if theres no work, sleep longer every check
            continue

        sleep_time = 2
        print('pulled previews, processing')
        for preview in previewUnembeddeds:
            filepath = await download_preview(preview.isrc)
            vector = await asyncio.to_thread(embed_track, filepath) if filepath else None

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
            print(f'Embedded and pushed {len(previewVectors)} previews')


if __name__ == "__main__":
    asyncio.run(main())
