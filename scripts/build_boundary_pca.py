"""Run the same two-stage PCA on boundary-distance counts, optionally by park type."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from build_pca2 import _pca, _stage_payload, _varimax  # noqa: E402

VARIANCE_TARGET = 0.80


def _pca_result(raw: dict, park_type: str) -> dict:
    all_parks = raw["parks"]
    park_ids = [
        park_id for park_id, park in all_parks.items()
        if park_type == "all" or str(park.get("type")) == park_type
    ]
    if len(park_ids) < 2:
        raise ValueError(f"PCA requires at least two parks; selected {len(park_ids)}")
    source_parks = {park_id: all_parks[park_id] for park_id in park_ids}
    facilities = raw["facilities"]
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
        raise ValueError("No classifiable requested POI facility types")

    first = _pca(counts[:, eligible])
    selected_positions = np.flatnonzero(eligible)
    active_positions = selected_positions[first["active_mask"]]
    rotated = _varimax(first["loadings"][:, : first["retained"]])
    assignment = np.argmax(np.abs(rotated), axis=1)
    used_groups = sorted(set(int(group) for group in assignment))
    group_id_by_rotated = {old: new for new, old in enumerate(used_groups, start=1)}
    grouped_facilities = {new: [] for new in group_id_by_rotated.values()}
    rotated_loading_by_facility = {}
    pca_group_by_facility = {}
    for active_row, facility_index in enumerate(active_positions):
        old_group = int(assignment[active_row])
        new_group = group_id_by_rotated[old_group]
        grouped_facilities[new_group].append(int(facility_index))
        rotated_loading_by_facility[int(facility_index)] = float(rotated[active_row, old_group])
        pca_group_by_facility[int(facility_index)] = new_group

    groups = []
    group_counts = np.zeros((len(park_ids), len(grouped_facilities)), dtype=float)
    for column, (group_id, members) in enumerate(grouped_facilities.items()):
        group_counts[:, column] = counts[:, members].sum(axis=1)
        groups.append(
            {
                "id": f"group_{group_id}",
                "name": f"PCA 통합 유형 {group_id}",
                "members": [facilities[index]["name"] for index in members],
                "member_ids": [facility_ids[index] for index in members],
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
    weights = second["eigenvalues"][: second["retained"]]
    weights = weights / weights.sum()
    composite = retained_scores @ weights
    low, high = float(composite.min()), float(composite.max())
    scores = np.full_like(composite, 50.0) if high - low <= 1e-12 else (composite - low) / (high - low) * 100

    park_scores = [
        {
            "park_id": park_id,
            "name": str(source_parks[park_id].get("name") or park_id),
            "park_type": str(source_parks[park_id].get("type") or ""),
            "score": float(scores[index]),
            "pc1_score": float(retained_scores[index, 0]),
            "internal_facility_count": int(source_parks[park_id].get("internal_facility_count", 0)),
            "rank": 0,
        }
        for index, park_id in enumerate(park_ids)
    ]
    park_scores.sort(key=lambda row: (-row["score"], row["name"], row["park_id"]))
    for rank, row in enumerate(park_scores, start=1):
        row["rank"] = rank

    active_set = set(active_positions.tolist())
    first_matrix = []
    for index, facility in enumerate(facilities):
        if index in active_set:
            row_index = int(np.where(active_positions == index)[0][0])
            loadings = [float(value) for value in first["loadings"][row_index]]
            group = f"PCA 통합 유형 {pca_group_by_facility[index]}"
            group_loading = rotated_loading_by_facility[index]
            status = source_status[facility["id"]]
        else:
            loadings = [None] * len(first["eigenvalues"])
            group = None
            group_loading = None
            status = "미분류" if not eligible[index] else "분산 없음; PCA 제외"
        first_matrix.append(
            {
                "id": facility["id"],
                "category": facility["category"],
                "name": facility["name"],
                "life_sphere": facility.get("life_sphere"),
                "source_rows": source_rows[facility["id"]],
                "source_note": facility.get("source_note", ""),
                "status": status,
                "group": group,
                "group_loading": group_loading,
                "loadings": loadings,
            }
        )

    first_payload = _stage_payload(first, first_matrix, int(eligible.sum()), int(first["active_mask"].sum()))
    first_payload["grouping_method"] = "PC1–PCk 누적 설명분산 80%의 Varimax 회전; 절대 회전 적재량 최대 성분 배정"
    second_payload = _stage_payload(second, second_matrix, len(groups), int(second["active_mask"].sum()))
    second_payload["score_component_weights"] = [
        {"component": f"PC{index + 1}", "weight_pct": float(weights[index] * 100)}
        for index in range(second["retained"])
    ]
    for index, row in enumerate(second_payload["variance"]):
        row["index_weight_pct"] = float(weights[index] * 100) if index < second["retained"] else 0.0
    second_payload["score_range"] = [0, 100]
    second_payload["park_scores"] = park_scores
    source = dict(raw["source"])
    source["park_scope"] = "all industrial parks" if park_type == "all" else f"DANJI_TYPE={park_type}"
    return {
        "source": source,
        "park_type_filter": park_type,
        "n_parks": len(park_ids),
        "n_requested_facilities": len(facilities),
        "n_active_facilities": int(eligible.sum()),
        "groups": groups,
        "first_stage": first_payload,
        "second_stage": second_payload,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--park-type", default="all", help="all or the industrial-park DANJI_TYPE code")
    args = parser.parse_args()
    raw = json.loads(args.input.read_text(encoding="utf-8"))
    result = _pca_result(raw, args.park_type)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    retained_first = result["first_stage"]["retained_components_80pct"]
    retained_second = result["second_stage"]["retained_components_80pct"]
    first_pct = result["first_stage"]["variance"][retained_first - 1]["cumulative_pct"]
    second_pct = result["second_stage"]["variance"][retained_second - 1]["cumulative_pct"]
    print(
        f"PCA {result['source']['year']}: {result['n_parks']} parks, {result['n_active_facilities']} active facility types, "
        f"{len(result['groups'])} groups; stage-1 {first_pct:.2f}%, stage-2 {second_pct:.2f}%"
    )
    print(f"Wrote {args.output}")


if __name__ == "__main__":
    main()
