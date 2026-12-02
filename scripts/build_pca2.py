"""Run two-stage PCA on the latest-POI count matrix and rank industrial parks."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "dist" / "data" / "pca2-facility-counts.json"
PARK_GEOJSON = ROOT / "dist" / "data" / "industrial-parks.geo.json"
OUTPUT = ROOT / "dist" / "data" / "pca2-results.json"
VARIANCE_TARGET = 0.80


def _pca(counts: np.ndarray) -> dict:
    if counts.ndim != 2 or counts.shape[0] < 2 or not np.isfinite(counts).all():
        raise ValueError("PCA requires at least two observations with finite counts")
    transformed = np.log1p(counts)
    means = transformed.mean(axis=0)
    stds = transformed.std(axis=0, ddof=1)
    active = stds > 1e-12
    if not active.any():
        raise ValueError("No variable has non-zero variance")
    z = (transformed[:, active] - means[active]) / stds[active]
    correlation = (z.T @ z) / (len(z) - 1)
    eigenvalues, vectors = np.linalg.eigh(correlation)
    order = np.argsort(eigenvalues)[::-1]
    eigenvalues = np.maximum(eigenvalues[order], 0)
    vectors = vectors[:, order]
    loadings = vectors * np.sqrt(eigenvalues)[None, :]

    for component in range(loadings.shape[1]):
        anchor = int(np.argmax(np.abs(loadings[:, component])))
        if loadings[anchor, component] < 0:
            loadings[:, component] *= -1
            vectors[:, component] *= -1

    total_variance = float(eigenvalues.sum())
    ratios = eigenvalues / total_variance
    cumulative = np.cumsum(ratios)
    retained = int(np.searchsorted(cumulative, VARIANCE_TARGET) + 1)
    return {
        "active_mask": active,
        "z": z,
        "eigenvalues": eigenvalues,
        "vectors": vectors,
        "loadings": loadings,
        "total_variance": total_variance,
        "ratios": ratios,
        "cumulative": cumulative,
        "retained": retained,
    }


def _variance_rows(pca: dict) -> list[dict]:
    retained_values = pca["eigenvalues"][: pca["retained"]]
    retained_total = float(retained_values.sum())
    return [
        {
            "component": f"PC{index + 1}",
            "eigenvalue": float(pca["eigenvalues"][index]),
            "explained_pct": float(pca["ratios"][index] * 100),
            "index_weight_pct": float(pca["eigenvalues"][index] / retained_total * 100)
            if index < pca["retained"]
            else 0.0,
            "cumulative_pct": float(pca["cumulative"][index] * 100),
        }
        for index in range(len(pca["eigenvalues"]))
    ]


def _varimax(loadings: np.ndarray, tolerance: float = 1e-7, max_iterations: int = 500) -> np.ndarray:
    """Orthogonal Varimax rotation to make first-stage facility groups clearer."""
    if loadings.shape[1] <= 1:
        return loadings.copy()
    row_count, component_count = loadings.shape
    rotation = np.eye(component_count)
    previous = 0.0
    for _ in range(max_iterations):
        rotated = loadings @ rotation
        target = loadings.T @ (
            rotated**3
            - (1.0 / row_count) * rotated @ np.diag(np.diag(rotated.T @ rotated))
        )
        left, singular_values, right = np.linalg.svd(target, full_matrices=False)
        rotation = left @ right
        objective = float(singular_values.sum())
        if previous and objective - previous <= tolerance * previous:
            break
        previous = objective
    rotated = loadings @ rotation
    anchors = []
    for component in range(rotated.shape[1]):
        anchor = int(np.argmax(np.abs(rotated[:, component])) )
        if rotated[anchor, component] < 0:
            rotated[:, component] *= -1
        anchors.append(anchor)
    order = sorted(range(len(anchors)), key=lambda component: (anchors[component], component))
    return rotated[:, order]


def _stage_payload(pca: dict, matrix: list[dict], n_variables: int, n_active: int) -> dict:
    return {
        "n_variables": int(n_variables),
        "n_active_variables": int(n_active),
        "transform": "log1p(count)",
        "standardization": "sample-standard-deviation z-score; correlation-matrix PCA",
        "retained_components_80pct": int(pca["retained"]),
        "total_variance": float(pca["total_variance"]),
        "variance": _variance_rows(pca),
        "matrix": matrix,
    }


def main() -> None:
    raw = json.loads(SOURCE.read_text(encoding="utf-8"))
    source_parks = raw["parks"]
    facilities = raw["facilities"]
    park_ids = list(source_parks)
    facility_ids = [facility["id"] for facility in facilities]
    counts = np.asarray(
        [[source_parks[park_id]["counts"].get(key, 0) for key in facility_ids] for park_id in park_ids],
        dtype=float,
    )
    source_rows = {facility["id"]: int(facility.get("source_rows", 0)) for facility in facilities}
    source_status = {facility["id"]: facility.get("source_status", "미분류") for facility in facilities}
    eligible = np.asarray(
        [source_rows[key] > 0 and source_status[key] != "미분류" for key in facility_ids], dtype=bool
    )
    if not eligible.any():
        raise ValueError("The latest POI source contains no classified requested facility types")

    first = _pca(counts[:, eligible])
    selected_positions = np.flatnonzero(eligible)
    active_positions = selected_positions[first["active_mask"]]
    rotated = _varimax(first["loadings"][:, : first["retained"]])
    assignment = np.argmax(np.abs(rotated), axis=1)
    used_groups = sorted(set(int(group) for group in assignment))
    group_id_by_rotated = {old: new for new, old in enumerate(used_groups, start=1)}
    grouped_facilities: dict[int, list[int]] = {new: [] for new in group_id_by_rotated.values()}
    rotated_loading_by_facility: dict[int, float] = {}
    pca_group_by_facility: dict[int, int] = {}
    for active_row, facility_index in enumerate(active_positions):
        old_group = int(assignment[active_row])
        new_group = group_id_by_rotated[old_group]
        grouped_facilities[new_group].append(int(facility_index))
        rotated_loading_by_facility[int(facility_index)] = float(rotated[active_row, old_group])
        pca_group_by_facility[int(facility_index)] = new_group

    groups = []
    group_counts = np.zeros((len(park_ids), len(grouped_facilities)), dtype=float)
    for column, (group_id, member_indices) in enumerate(grouped_facilities.items()):
        group_counts[:, column] = counts[:, member_indices].sum(axis=1)
        groups.append(
            {
                "id": f"group_{group_id}",
                "name": f"PCA 통합 유형 {group_id}",
                "members": [facilities[index]["name"] for index in member_indices],
                "member_ids": [facility_ids[index] for index in member_indices],
            }
        )

    second = _pca(group_counts)
    active_group_positions = np.flatnonzero(second["active_mask"])
    active_group_lookup = {int(position): row for row, position in enumerate(active_group_positions)}
    second_matrix = []
    for group_index, group in enumerate(groups):
        if group_index in active_group_lookup:
            row_index = active_group_lookup[group_index]
            loadings = [float(value) for value in second["loadings"][row_index]]
        else:
            loadings = [None] * len(second["eigenvalues"])
        second_matrix.append(
            {
                "id": group["id"],
                "category": "PCA 통합 시설분류",
                "name": group["name"],
                "members": group["members"],
                "loadings": loadings,
            }
        )

    retained_scores = second["z"] @ second["vectors"][:, : second["retained"]]
    total_group_counts = group_counts.sum(axis=1)
    for component in range(second["retained"]):
        correlation = np.corrcoef(retained_scores[:, component], total_group_counts)[0, 1]
        if np.isfinite(correlation) and correlation < 0:
            retained_scores[:, component] *= -1
            second["vectors"][:, component] *= -1
            second["loadings"][:, component] *= -1
            for row in second_matrix:
                if row["loadings"][component] is not None:
                    row["loadings"][component] *= -1

    component_weights = second["eigenvalues"][: second["retained"]]
    component_weights = component_weights / component_weights.sum()
    composite = retained_scores @ component_weights
    score_min, score_max = float(composite.min()), float(composite.max())
    if score_max - score_min <= 1e-12:
        normalized_score = np.full_like(composite, 50.0)
    else:
        normalized_score = (composite - score_min) / (score_max - score_min) * 100

    with PARK_GEOJSON.open(encoding="utf-8") as stream:
        park_geojson = json.load(stream)
    geo_names = {
        str(feature["properties"].get("id")): str(feature["properties"].get("name") or feature["properties"].get("id", ""))
        for feature in park_geojson.get("features", [])
    }
    park_scores = [
        {
            "park_id": park_id,
            "name": str(source_parks[park_id].get("name") or geo_names.get(park_id, park_id)),
            "score": float(normalized_score[index]),
            "pc1_score": float(retained_scores[index, 0]),
            "rank": 0,
        }
        for index, park_id in enumerate(park_ids)
    ]
    park_scores.sort(key=lambda item: (-item["score"], item["name"], item["park_id"]))
    for rank, row in enumerate(park_scores, start=1):
        row["rank"] = rank

    first_matrix = []
    active_set = set(active_positions.tolist())
    for facility_index, facility in enumerate(facilities):
        if facility_index not in active_set:
            loadings = [None] * len(first["eigenvalues"])
            group_name = None
            group_loading = None
            if source_status[facility["id"]] == "미분류" or not eligible[facility_index]:
                status = "미분류"
            else:
                status = "분산 없음; PCA 제외"
        else:
            active_row = int(np.where(active_positions == facility_index)[0][0])
            loadings = [float(value) for value in first["loadings"][active_row]]
            group_name = f"PCA 통합 유형 {pca_group_by_facility[facility_index]}"
            group_loading = rotated_loading_by_facility[facility_index]
            status = source_status[facility["id"]]
        first_matrix.append(
            {
                "id": facility["id"],
                "category": facility["category"],
                "name": facility["name"],
                "life_sphere": facility.get("life_sphere"),
                "source_rows": source_rows[facility["id"]],
                "source_note": facility.get("source_note", ""),
                "status": status,
                "group": group_name,
                "group_loading": group_loading,
                "loadings": loadings,
            }
        )

    first_payload = _stage_payload(first, first_matrix, int(eligible.sum()), int(first["active_mask"].sum()))
    second_payload = _stage_payload(second, second_matrix, len(groups), int(second["active_mask"].sum()))
    second_payload["park_scores"] = park_scores
    result = {
        "source": raw["source"],
        "n_parks": len(park_ids),
        "n_requested_facilities": len(facilities),
        "n_active_facilities": int(eligible.sum()),
        "groups": groups,
        "first_stage": first_payload,
        "second_stage": second_payload,
        "score_method": {
            "retained_variance_target": 0.80,
            "component_weights": "retained second-stage eigenvalue proportions",
            "score_scale": "min-max 0–100 across parks",
            "orientation": "each retained component sign is set to correlate positively with total facility counts",
        },
        "unclassified_source_rows": {
            facility["id"]: source_rows[facility["id"]]
            for facility in facilities
            if source_status[facility["id"]] == "미분류"
        },
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(
        f"Wrote two-stage latest-POI PCA for {len(park_ids):,} parks, "
        f"{int(eligible.sum())}/{len(facilities)} classified facilities, and {len(groups)} groups to {OUTPUT}",
        flush=True,
    )


if __name__ == "__main__":
    main()
