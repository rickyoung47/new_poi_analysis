"""Compute PCA loadings and explained variance from park facility counts."""
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "dist" / "data" / "facility-scores.json"
OUTPUT = ROOT / "dist" / "data" / "pca-results.json"

def main():
    data = json.loads(SOURCE.read_text(encoding="utf-8"))
    facilities = data["facilities"]
    park_rows = list(data["parks"].values())
    x = np.array([[row["counts"].get(f["id"], 0) for f in facilities] for row in park_rows], dtype=float)
    if x.shape[0] < 2 or not np.isfinite(x).all():
        raise ValueError("PCA requires at least two parks with finite facility counts")

    # Counts are right-skewed; log1p limits outlier influence. PCA is then run
    # on the correlation matrix so high-volume facility types do not dominate.
    transformed = np.log1p(x)
    means = transformed.mean(axis=0)
    stds = transformed.std(axis=0, ddof=1)
    active = stds > 1e-12
    if not active.any():
        raise ValueError("All facility count columns have zero variance")
    z = (transformed[:, active] - means[active]) / stds[active]
    correlation = (z.T @ z) / (len(z) - 1)
    eigenvalues, vectors = np.linalg.eigh(correlation)
    order = np.argsort(eigenvalues)[::-1]
    eigenvalues = np.maximum(eigenvalues[order], 0)
    vectors = vectors[:, order]

    # Eigenvector signs are arbitrary. Orient each component deterministically
    # by making its largest absolute loading positive.
    loadings_active = vectors * np.sqrt(eigenvalues)[None, :]
    for j in range(loadings_active.shape[1]):
        anchor = int(np.argmax(np.abs(loadings_active[:, j])))
        if loadings_active[anchor, j] < 0:
            loadings_active[:, j] *= -1

    total_variance = float(eigenvalues.sum())
    ratios = eigenvalues / total_variance
    cumulative = np.cumsum(ratios)
    n_components_80 = int(np.searchsorted(cumulative, .80) + 1)
    loadings = np.zeros((len(facilities), len(eigenvalues)), dtype=float)
    loadings[active, :] = loadings_active

    result = {
        "n_parks": int(x.shape[0]),
        "n_facilities": int(x.shape[1]),
        "n_active_facilities": int(active.sum()),
        "transform": "log1p(count)",
        "standardization": "sample z-score; PCA on correlation matrix",
        "retained_components_80pct": n_components_80,
        "total_variance": total_variance,
        "total_explained_pct": 100.0,
        "variance": [
            {"component": f"PC{j+1}", "eigenvalue": float(eigenvalues[j]),
             "explained_pct": float(ratios[j] * 100), "cumulative_pct": float(cumulative[j] * 100)}
            for j in range(len(eigenvalues))
        ],
        "matrix": [
            {"id": f["id"], "category": f["category"], "name": f["name"],
             "loadings": [float(v) for v in loadings[i]]}
            for i, f in enumerate(facilities)
        ],
        "zero_variance_facilities": [facilities[i]["name"] for i in range(len(facilities)) if not active[i]],
    }
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"PCA: {x.shape[0]} parks × {x.shape[1]} facility types; {n_components_80} PCs explain at least 80%")

if __name__ == "__main__":
    main()
