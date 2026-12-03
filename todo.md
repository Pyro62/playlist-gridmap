# TODO

Scope: preview-only embeddings, playlist links only (no Spotify OAuth, no yt-dlp full tracks).

Flow: user dumps playlist link -> /playlist/ingest pushes tracks to Tracks table -> embed worker (embed_system/query.py) embeds previews as it goes -> status check for whether all isrcs in the playlist are embedded -> after enough are embedded, pass to umap -> return coords to frontend and display.

- TLDR
    - Finish /playlist/display: pull preview embeddings for playlist isrcs, run UMAP (embed_system/projection.py), return coords
    - Status endpoint: how many tracks in a playlist are embedded vs total
    - Frontend scatter plot of the returned coords
    - Later: global UMAP over the whole DB, and transform() to place single tracks onto it
