"""Run facility-type grouping PCA, then build a second-stage park indicator."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "dist" / "data" / "pca-facility-counts.json"
PARK_GEOJSON = ROOT / "dist" / "data" / "industrial-parks.geo.json"
OUTPUT = ROOT / "dist" / "data" / "pca-results.json"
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

    # PCA signs are arbitrary; fix the sign for readable, repeatable tables.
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
    return [
        {
            "component": f"PC{index + 1}",
            "eigenvalue": float(pca["eigenvalues"][index]),
            "explained_pct": float(pca["ratios"][index] * 100),
            "cumulative_pct": float(pca["cumulative"][index] * 100),
        }
        for index in range(len(pca["eigenvalues"]))
    ]


def _varimax(loadings: np.ndarray, tolerance: float = 1e-7, max_iterations: int = 500) -> np.ndarray:
    """Orthogonal Varimax rotation used only to make first-stage groups clearer."""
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
    # Canonicalize signs and order by each component's strongest facility.
    anchors = []
    for component in range(rotated.shape[1]):
        anchor = int(np.argmax(np.abs(rotated[:, component])))
        if rotated[anchor, component] < 0:
            rotated[:, component] *= -1
        anchors.append(anchor)
    order = sorted(range(len(anchors)), key=lambda component: (anchors[component], component))
    return rotated[:, order]


def _stage_payload(pca: dict, matrix: list[dict], n_variables: int) -> dict:
    return {
        "n_variables": int(n_variables),
        "n_active_variables": int(n_variables),
        "transform": "log1p(count)",
        "standardization": "표본 표준편차 기준 z 점수; 상관행렬 PCA",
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
    source_status = {facility["id"]: facility.get("source_status", "분류 가능") for facility in facilities}
    eligibility = np.asarray(
        [source_rows[key] > 0 and source_status[key] != "미분류" for key in facility_ids], dtype=bool
    )
    if not eligibility.any():
        raise ValueError("The specified POI source contains no classified requested facility types")

    pca_input = counts[:, eligibility]
    first = _pca(pca_input)
    active_positions = np.flatnonzero(eligibility)
    active_with_variance = active_positions[first["active_mask"]]
    first_loadings_active = first["loadings"]

    retained_loadings = first_loadings_active[:, : first["retained"]]
    rotated = _varimax(retained_loadings)
    assignment = np.argmax(np.abs(rotated), axis=1)

    # Drop empty rotated columns and compact group labels while preserving the
    # deterministic order returned by _varimax.
    used_groups = sorted(set(int(group) for group in assignment))
    group_id_by_rotated = {old: new for new, old in enumerate(used_groups, start=1)}
    grouped_facilities: dict[int, list[int]] = {new: [] for new in group_id_by_rotated.values()}
    rotated_loading_by_facility: dict[int, float] = {}
    pca_group_by_facility: dict[int, int] = {}
    for active_row, facility_index in enumerate(active_with_variance):
        old_group = int(assignment[active_row])
        new_group = group_id_by_rotated[old_group]
        grouped_facilities[new_group].append(int(facility_index))
        rotated_loading_by_facility[int(facility_index)] = float(rotated[active_row, old_group])
        pca_group_by_facility[int(facility_index)] = new_group

    groups = []
    group_counts = np.zeros((len(park_ids), len(grouped_facilities)), dtype=float)
    group_col = 0
    for group_id, member_indices in grouped_facilities.items():
        group_key = f"group_{group_id}"
        member_ids = [facility_ids[index] for index in member_indices]
        group_counts[:, group_col] = counts[:, member_indices].sum(axis=1)
        groups.append(
            {
                "id": group_key,
                "name": f"PCA유형 {group_id}",
                "members": [facilities[index]["name"] for index in member_indices],
                "member_ids": member_ids,
            }
        )
        group_col += 1

    group_pca = _pca(group_counts)
    active_group_positions = np.flatnonzero(group_pca["active_mask"])
    second_matrix = []
    for group_index, group in enumerate(groups):
        loadings = (
            [float(value) for value in group_pca["loadings"][int(np.where(active_group_positions == group_index)[0][0])]]
            if group_index in active_group_positions
            else [None] * len(group_pca["eigenvalues"])
        )
        second_matrix.append(
            {
                "id": group["id"],
                "category": "PCA 통합 시설분류",
                "name": group["name"],
                "members": group["members"],
                "loadings": loadings,
            }
        )

    retained_component_scores = group_pca["z"] @ group_pca["vectors"][:, : group_pca["retained"]]
    total_group_counts = group_counts.sum(axis=1)
    for component in range(group_pca["retained"]):
        correlation = np.corrcoef(retained_component_scores[:, component], total_group_counts)[0, 1]
        if np.isfinite(correlation) and correlation < 0:
            retained_component_scores[:, component] *= -1
            group_pca["vectors"][:, component] *= -1
            group_pca["loadings"][:, component] *= -1
            for row in second_matrix:
                if row["loadings"][component] is not None:
                    row["loadings"][component] *= -1
    component_weights = group_pca["eigenvalues"][: group_pca["retained"]]
    component_weights = component_weights / component_weights.sum()
    score = retained_component_scores @ component_weights
    score_min, score_max = float(score.min()), float(score.max())
    if score_max - score_min <= 1e-12:
        normalized_score = np.full_like(score, 50.0)
    else:
        normalized_score = (score - score_min) / (score_max - score_min) * 100

    geo = json.loads(PARK_GEOJSON.read_text(encoding="utf-8"))
    geo_names = {
        str(feature["properties"].get("id")): str(feature["properties"].get("name", feature["properties"].get("id", "")))
        for feature in geo.get("features", [])
    }
    park_scores = [
        {
            "park_id": park_id,
            "name": str(source_parks[park_id].get("name") or geo_names.get(park_id, park_id)),
            "score": float(normalized_score[index]),
            "pc1_score": float(retained_component_scores[index, 0]),
            "rank": 0,
        }
        for index, park_id in enumerate(park_ids)
    ]
    park_scores.sort(key=lambda item: (-item["score"], item["name"], item["park_id"]))
    for rank, row in enumerate(park_scores, start=1):
        row["rank"] = rank

    first_matrix = []
    active_facility_set = set(active_with_variance.tolist())
    for facility_index, facility in enumerate(facilities):
        if facility_index not in active_facility_set:
            loadings = [None] * len(first["eigenvalues"])
            group_name = None
            group_loading = None
            if source_status[facility["id"]] == "미분류" or not eligibility[facility_index]:
                status = "미분류"
            else:
                status = "변동 없음; PCA 제외"
        else:
            active_row = int(np.where(active_with_variance == facility_index)[0][0])
            loadings = [float(value) for value in first_loadings_active[active_row]]
            group_id = pca_group_by_facility[facility_index]
            group_name = f"PCA유형 {group_id}"
            group_loading = rotated_loading_by_facility[facility_index]
            status = facility.get("source_status", "분류 가능")
        first_matrix.append(
            {
                "id": facility["id"],
                "category": facility["category"],
                "name": facility["name"],
                "life_sphere": facility.get("life_sphere"),
                "status": status,
                "group": group_name,
                "group_loading": group_loading,
                "loadings": loadings,
                "source_rows": source_rows[facility["id"]],
                "source_note": facility.get("source_note", ""),
            }
        )

    first_stage = _stage_payload(first, first_matrix, int(eligibility.sum()))
    first_stage["n_parks"] = len(park_ids)
    first_stage["n_active_variables"] = len(active_with_variance)
    first_stage["grouping_method"] = "PC1–PCk(누적설명분산 80%) Varimax 직교회전; 절대 회전적재량이 가장 큰 성분에 배정"

    second_stage = _stage_payload(group_pca, second_matrix, len(groups))
    second_stage["n_parks"] = len(park_ids)
    second_stage["n_active_variables"] = len(active_group_positions)
    second_stage["score_method"] = "누적 설명분산 80%까지의 PC 점수를 고유값 비율로 가중합; 각 PC 부호를 총 시설수와 양의 상관 방향으로 정한 뒤 최솟값 0, 최댓값 100으로 선형 변환"
    second_stage["score_range"] = [0, 100]
    second_stage["score_component_weights"] = [
        {
            "component": f"PC{index + 1}",
            "weight_pct": float(component_weights[index] * 100),
        }
        for index in range(group_pca["retained"])
    ]
    for index, row in enumerate(second_stage["variance"]):
        row["index_weight_pct"] = float(component_weights[index] * 100) if index < group_pca["retained"] else 0.0
    second_stage["park_scores"] = park_scores

    result = {
        "n_parks": len(park_ids),
        "n_requested_facilities": len(facilities),
        "n_active_facilities": len(active_with_variance),
        "source": raw["source"],
        "unclassified_source_rows": raw.get("unclassified_source_rows", {}),
        "groups": groups,
        "first_stage": first_stage,
        "second_stage": second_stage,
    }
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(
        f"PCA complete: {len(park_ids):,} parks, {len(facilities)} requested types, "
        f"{len(active_with_variance)} active types, {len(groups)} PCA groups"
    )
    print(
        f"Stage 1: {first['retained']} components explain "
        f"{first['cumulative'][first['retained'] - 1] * 100:.2f}%"
    )
    print(
        f"Stage 2: {group_pca['retained']} components explain "
        f"{group_pca['cumulative'][group_pca['retained'] - 1] * 100:.2f}%; "
        f"score range 0-100"
    )


if __name__ == "__main__":
    main()
