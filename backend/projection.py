import numpy as np
import umap
from sklearn.decomposition import PCA

# UMAP needs a decent number of points (n_neighbors < n); below this, PCA gives a steadier layout
UMAP_MIN_POINTS = 15
RANDOM_STATE = 42  # fixed so the same playlist gets the same layout every time


def project(vectors: np.ndarray) -> tuple[np.ndarray, str]:
    """Reduce (n, 512) embeddings to (n, 2) coordinates scaled into [-1, 1].

    Returns (coords, method) where method is "umap", "pca" or "trivial".
    CPU-bound and slow on first call (numba compiles UMAP), so call it via asyncio.to_thread.
    """
    n = len(vectors)
    if n == 0:
        return np.empty((0, 2)), "trivial"
    if n == 1:
        return np.zeros((1, 2)), "trivial"
    if n == 2:
        return np.array([[-1.0, 0.0], [1.0, 0.0]]), "trivial"

    # L2-normalise so distances reflect angle, which is how CLAP embeddings are compared
    x = np.asarray(vectors, dtype=np.float32)
    x = x / np.linalg.norm(x, axis=1, keepdims=True).clip(min=1e-12)

    if n < UMAP_MIN_POINTS:
        coords, method = PCA(n_components=2, random_state=RANDOM_STATE).fit_transform(x), "pca"
    else:
        reducer = umap.UMAP(n_neighbors=min(15, n - 1), metric="cosine", random_state=RANDOM_STATE)
        coords, method = reducer.fit_transform(x), "umap"

    return _scale(coords), method


def _scale(coords: np.ndarray) -> np.ndarray:
    """Centre and scale uniformly into [-1, 1] (same factor on both axes, so shape isn't distorted)."""
    coords = coords - coords.mean(axis=0)
    extent = np.abs(coords).max()
    return coords / extent if extent > 0 else coords
