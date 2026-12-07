# playlist-gridmap
music 2d graph thingy
<img width="1227" height="906" alt="gridmap covers 2" src="https://github.com/user-attachments/assets/f5f7122f-e87d-49af-bf67-87844f6e1325" />

Paste a public Spotify playlist and have it displayed as a map. Every song with a preview is a dot, and songs that sound alike sit close and cluster together. Similarity here comes from the audio itself, not genre tags or metadata.

## How it works

1. **Ingestion:** the API scrapes the playlist and stores any unseen tracks as `pending`.
2. **Embedding:** a background worker downloads each track's 30-second preview and runs it through [CLAP](https://github.com/LAION-AI/CLAP), to turn them into 512-dimensional vectors.
3. **Storage:** Said vectors are stored on Postgres with pgvector.
4. **Projection:** On request, the playlist's vectors are reduced to 2D with **UMAP** (cosine distance), or with **PCA** for small playlists under 15 tracks. Layouts are deterministic, so the same playlist always gives the same map.
5. **Rendering:** a React frontend plots the points, with hover cards and highlighting by artist.
   
## Worker
The tracks are embedded by several containerized workers that 'claim' groups of tracks that do not have embeddings yet. We use ``FOR UPDATE SKIP LOCKED``, so that multiple workers can work in conjunction without grabbing the same tracks. The worker also has a stale-claim recovery system when claiming tracks, so in the event of one failing, claimed tracks are released to other workers should they be claimed for a significant period of time without being completed. On shutdown, a worker releases unfinished claims right away. Retries are capped, and tracks that keep failing are marked failed and moved to a dead-letter table so they can't block the pipeline. Two containerized workers cleared a backlog of 4,700 tracks in around half an hour, and optimizations are currently being worked on.

## Stack

FastAPI · SQLAlchemy (async) · Alembic · Postgres + pgvector (Supabase) · PyTorch / LAION-CLAP · UMAP · scikit-learn · React + Vite · Docker · Render · Vercel

## Limitations
- Only tracks with a Spotify preview appear on the map, which currently is around 95% of uploaded tracks.
- The scraper library is unofficial, which is a possible failure point.
- UMAP runs on Render's free tier (512 MB), so extremely large playlists could run it out of memory. 

## Images

<img width="1176" height="896" alt="gridmap  dots 2" src="https://github.com/user-attachments/assets/8b6c0c34-f59c-44e0-932b-2f90b042a3e6" />
<img width="1227" height="906" alt="gridmap covers 2" src="https://github.com/user-attachments/assets/e45dab8e-51e0-410a-a373-34e0848db44e" />
<img width="1198" height="888" alt="gridmap covers" src="https://github.com/user-attachments/assets/28e88772-d931-4c99-a2e5-ffe61f3b58c8" />

