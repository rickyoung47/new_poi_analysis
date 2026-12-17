"""Fit one two-stage PCA to pooled 2015/2024 national-park facility counts."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from build_pca2 import _pca, _stage_payload, _varimax  # noqa: E402

DATA = ROOT / "dist" / "data"
COUNTS_2015 = DATA / "national-pca-2015-boundary-facility-counts.json"
COUNTS_2024 = DATA / "national-pca-2024-boundary-facility-counts.json"
INTERNAL_COUNTS = DATA / "national-pca-internal-facility-counts-2015-2024.json"
OUTPUT = DATA / "national-pca-integrated-2015-2024-results.json"
SCORE_YEARS = (2015, 2024)
TRAINING_YEARS = (2015, 2024)


def _national_parks(raw: dict, expected_ids: list[str] | None = None) -> dict[str, dict]:
    parks = {
        str(park_id): park
        for park_id, park in raw["parks"].items()
        if str(park.get("type", "")) == "1"
    }
    if len(parks) != 65:
        raise ValueError(f"Expected 65 national parks, found {len(parks)}")
    if expected_ids is not None and set(parks) != set(expected_ids):
        raise ValueError("The national industrial park IDs differ between source years")
    return parks


def _require_20_minute_driving_model(raw: dict, year: str) -> None:
    source = raw.get("source", {})
    if int(source.get("travel_time_limit_seconds", 0)) != 1200:
        raise ValueError(f"{year} counts must use the 20-minute travel-time threshold")
    model = str(source.get("travel_time_model", "")).lower()
    if "maxspeed" not in model or "road-class defaults" not in model:
        raise ValueError(f"{year} counts must use OSM maxspeed and road-class default speeds")


def _counts(
    parks: dict[str, dict],
    internal_parks: dict[str, dict],
    park_ids: list[str],
    facility_ids: list[str],
) -> np.ndarray:
    return np.asarray(
        [
            [
                parks[park_id]["counts"].get(facility_id, 0)
                + internal_parks[park_id]["counts"].get(facility_id, 0)
                for facility_id in facility_ids
            ]
            for park_id in park_ids
        ],
        dtype=float,
    )


def _project(counts: np.ndarray, means: np.ndarray, stds: np.ndarray, active: np.ndarray, vectors: np.ndarray, retained: int) -> np.ndarray:
    transformed = np.log1p(counts[:, active])
    standardized = (transformed - means[active]) / stds[active]
    return standardized @ vectors[:, :retained]


def _ranked_scores(
    year: int,
    park_ids: list[str],
    parks: dict[str, dict],
    internal_parks: dict[str, dict],
    counts: np.ndarray,
    scores: np.ndarray,
    pc1_scores: np.ndarray,
) -> list[dict]:
    rows = [
        {
            "park_id": park_id,
            "name": str(parks[park_id].get("name") or park_id),
            "score": float(scores[index]),
            "pc1_score": float(pc1_scores[index]),
            "facility_count": int(counts[index].sum()),
            "internal_facility_count": int(internal_parks[park_id].get("total", 0)),
            "rank": 0,
            "year": year,
        }
        for index, park_id in enumerate(park_ids)
    ]
    rows.sort(key=lambda row: (-row["score"], row["name"], row["park_id"]))
    for rank, row in enumerate(rows, start=1):
        row["rank"] = rank
    return rows


def _comparison_rows(
    left_year: int, right_year: int, by_year: dict[str, list[dict]], sort_key: str
) -> list[dict]:
    left = {str(row["park_id"]): row for row in by_year[str(left_year)]}
    right = {str(row["park_id"]): row for row in by_year[str(right_year)]}
    rows = []
    for park_id, before in left.items():
        after = right[park_id]
        rows.append(
            {
                "park_id": park_id,
                "name": after["name"] or before["name"],
                f"score_{left_year}": before["score"],
                f"score_{right_year}": after["score"],
                "score_delta": after["score"] - before["score"],
                f"facility_count_{left_year}": before["facility_count"],
                f"facility_count_{right_year}": after["facility_count"],
                "facility_delta": after["facility_count"] - before["facility_count"],
                f"internal_count_{left_year}": before["internal_facility_count"],
                f"internal_count_{right_year}": after["internal_facility_count"],
            }
        )
    rows.sort(key=lambda row: (-row[sort_key], row["name"], row["park_id"]))
    return rows


def build_result() -> dict:
    raw_2015 = json.loads(COUNTS_2015.read_text(encoding="utf-8"))
    raw_2024 = json.loads(COUNTS_2024.read_text(encoding="utf-8"))
    _require_20_minute_driving_model(raw_2015, "2015")
    _require_20_minute_driving_model(raw_2024, "2024")
    raw_internal = json.loads(INTERNAL_COUNTS.read_text(encoding="utf-8"))
    facility_ids = [str(row["id"]) for row in raw_2024["facilities"]]
    facility_ids_2015 = [str(row["id"]) for row in raw_2015["facilities"]]
    if facility_ids != facility_ids_2015:
        raise ValueError("Facility identifiers differ between 2015 and 2024 count files")
    if [str(value) for value in raw_internal.get("facility_ids", [])] != facility_ids:
        raise ValueError("Interior facility categories differ from the 2015/2024 count files")

    national_2015 = _national_parks(raw_2015)
    park_ids = list(national_2015)
    national_2024 = _national_parks(raw_2024, park_ids)
    internal_2015 = {str(key): value for key, value in raw_internal["parks"]["2015"].items()}
    internal_2024 = {str(key): value for key, value in raw_internal["parks"]["2024"].items()}
    if set(internal_2015) != set(park_ids) or set(internal_2024) != set(park_ids):
        raise ValueError("Interior facility counts do not cover the same 65 national parks")
    for year, park_source, internal_parks in (
        ("2015", national_2015, internal_2015),
        ("2024", national_2024, internal_2024),
    ):
        mismatches = [
            park_id
            for park_id in park_ids
            if int(park_source[park_id].get("internal_facility_count", 0))
            != int(internal_parks[park_id].get("total", 0))
        ]
        if mismatches:
            raise ValueError(f"{year} interior facility totals do not match the boundary count file: {mismatches}")
    counts_by_year = {
        "2015": _counts(national_2015, internal_2015, park_ids, facility_ids),
        "2024": _counts(national_2024, internal_2024, park_ids, facility_ids),
    }
    train_counts = np.vstack([counts_by_year[str(year)] for year in TRAINING_YEARS])

    source_rows_2015 = {str(row["id"]): int(row.get("source_rows", 0)) for row in raw_2015["facilities"]}
    source_rows_2024 = {str(row["id"]): int(row.get("source_rows", 0)) for row in raw_2024["facilities"]}
    source_status_2015 = {str(row["id"]): row.get("source_status", "\ubbf8\ubd84\ub958") for row in raw_2015["facilities"]}
    source_status_2024 = {str(row["id"]): row.get("source_status", "\ubbf8\ubd84\ub958") for row in raw_2024["facilities"]}
    combined_source_rows = {
        key: source_rows_2015[key] + source_rows_2024[key]
        for key in facility_ids
    }
    eligible = np.asarray(
        [
            combined_source_rows[key] > 0
            and (source_status_2015[key] != "\ubbf8\ubd84\ub958" or source_status_2024[key] != "\ubbf8\ubd84\ub958")
            for key in facility_ids
        ],
        dtype=bool,
    )
    if not eligible.any():
        raise ValueError("No classifiable facility types were found in the 2015/2024 source data")

    first = _pca(train_counts[:, eligible])
    selected_positions = np.flatnonzero(eligible)
    active_positions = selected_positions[first["active_mask"]]
    rotated = _varimax(first["loadings"][:, : first["retained"]])
    assignment = np.argmax(np.abs(rotated), axis=1)
    used_groups = sorted(set(int(group) for group in assignment))
    group_id_by_rotated = {old: new for new, old in enumerate(used_groups, start=1)}
    grouped_facilities = {new: [] for new in group_id_by_rotated.values()}
    group_by_facility: dict[int, int] = {}
    loading_by_facility: dict[int, float] = {}
    for active_row, facility_index in enumerate(active_positions):
        old_group = int(assignment[active_row])
        group_id = group_id_by_rotated[old_group]
        grouped_facilities[group_id].append(int(facility_index))
        group_by_facility[int(facility_index)] = group_id
        loading_by_facility[int(facility_index)] = float(rotated[active_row, old_group])

    groups = []
    for group_id, member_indices in grouped_facilities.items():
        groups.append(
            {
                "id": f"group_{group_id}",
                "name": f"PCA 통합 유형 {group_id}",
                "members": [raw_2024["facilities"][index]["name"] for index in member_indices],
                "member_ids": [facility_ids[index] for index in member_indices],
            }
        )

    def aggregate_groups(count_matrix: np.ndarray) -> np.ndarray:
        grouped = np.zeros((len(count_matrix), len(groups)), dtype=float)
        for column, (group_id, member_indices) in enumerate(grouped_facilities.items()):
            grouped[:, column] = count_matrix[:, member_indices].sum(axis=1)
        return grouped

    train_group_counts = aggregate_groups(train_counts)
    counts_by_year_grouped = {year: aggregate_groups(counts) for year, counts in counts_by_year.items()}
    second = _pca(train_group_counts)
    second_matrix = []
    active_group_positions = np.flatnonzero(second["active_mask"])
    active_group_lookup = {int(position): row for row, position in enumerate(active_group_positions)}
    for group_index, group in enumerate(groups):
        loadings = (
            [float(value) for value in second["loadings"][active_group_lookup[group_index]]]
            if group_index in active_group_lookup
            else [None] * len(second["eigenvalues"])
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

    second_transformed = np.log1p(train_group_counts)
    second_means = second_transformed.mean(axis=0)
    second_stds = second_transformed.std(axis=0, ddof=1)
    training_scores = _project(
        train_group_counts, second_means, second_stds, second["active_mask"], second["vectors"], second["retained"]
    )
    total_group_counts = train_group_counts.sum(axis=1)
    for component in range(second["retained"]):
        correlation = np.corrcoef(training_scores[:, component], total_group_counts)[0, 1]
        if np.isfinite(correlation) and correlation < 0:
            training_scores[:, component] *= -1
            second["vectors"][:, component] *= -1
            second["loadings"][:, component] *= -1
            for row in second_matrix:
                if row["loadings"][component] is not None:
                    row["loadings"][component] *= -1

    component_weights = second["eigenvalues"][: second["retained"]]
    component_weights = component_weights / component_weights.sum()
    projected_by_year = {
        year: _project(
            counts_by_year_grouped[str(year)],
            second_means,
            second_stds,
            second["active_mask"],
            second["vectors"],
            second["retained"],
        )
        for year in SCORE_YEARS
    }
    composites = {year: projected @ component_weights for year, projected in projected_by_year.items()}
    score_min = min(float(scores.min()) for scores in composites.values())
    score_max = max(float(scores.max()) for scores in composites.values())
    if score_max - score_min <= 1e-12:
        normalized_by_year = {year: np.full_like(scores, 50.0) for year, scores in composites.items()}
    else:
        normalized_by_year = {
            year: (scores - score_min) / (score_max - score_min) * 100
            for year, scores in composites.items()
        }

    names = {
        str(row["id"]): str(row["name"])
        for row in raw_2024["facilities"]
    }
    first_matrix = []
    active_set = set(active_positions.tolist())
    for index, facility in enumerate(raw_2024["facilities"]):
        if index in active_set:
            row_index = int(np.where(active_positions == index)[0][0])
            loadings = [float(value) for value in first["loadings"][row_index]]
            group = f"PCA 통합 유형 {group_by_facility[index]}"
            group_loading = loading_by_facility[index]
            status = "분류 가능" if source_status_2024[facility["id"]] != "미분류" and source_status_2015[facility["id"]] != "미분류" else "부분 분류"
        else:
            loadings = [None] * len(first["eigenvalues"])
            group = None
            group_loading = None
            status = "미분류" if combined_source_rows[facility["id"]] == 0 else "분산 없음; PCA 제외"
        first_matrix.append(
            {
                "id": facility["id"],
                "category": facility["category"],
                "name": facility["name"],
                "life_sphere": facility.get("life_sphere"),
                "source_rows": combined_source_rows[facility["id"]],
                "source_note": "2015 app POI and 2024-01-01 OSM POI; estimated vehicle driving time within 20 minutes",
                "status": status,
                "group": group,
                "group_loading": group_loading,
                "loadings": loadings,
            }
        )

    first_payload = _stage_payload(first, first_matrix, int(eligible.sum()), int(first["active_mask"].sum()))
    first_payload["grouping_method"] = "log1p standardized PCA on 130 pooled 2015/2024 park-year observations; Varimax rotation through 80% cumulative variance, then assignment by greatest absolute loading"
    second_payload = _stage_payload(second, second_matrix, len(groups), int(second["active_mask"].sum()))
    second_payload["score_component_weights"] = [
        {"component": f"PC{index + 1}", "weight_pct": float(component_weights[index] * 100)}
        for index in range(second["retained"])
    ]
    for index, row in enumerate(second_payload["variance"]):
        row["index_weight_pct"] = float(component_weights[index] * 100) if index < second["retained"] else 0.0
    second_payload["score_range"] = [0, 100]

    parks_by_year = {
        "2015": national_2015,
        "2024": national_2024,
    }
    scores_by_year = {}
    for year in SCORE_YEARS:
        scores_by_year[str(year)] = _ranked_scores(
            year,
            park_ids,
            parks_by_year[str(year)],
            internal_2015 if year == 2015 else internal_2024,
            counts_by_year[str(year)],
            normalized_by_year[year],
            projected_by_year[year][:, 0],
        )
    second_payload["park_scores"] = scores_by_year["2024"]
    second_payload["park_scores_by_year"] = scores_by_year

    comparisons = {
        "2015-2024": _comparison_rows(2015, 2024, scores_by_year, "score_delta"),
    }
    return {
        "source": {
            "training_years": list(TRAINING_YEARS),
            "score_years": list(SCORE_YEARS),
            "training_observations": len(park_ids) * len(TRAINING_YEARS),
            "baseline_2015": {
                "poi_file": raw_2015["source"].get("poi_file"),
                "poi_rows": raw_2015["source"].get("poi_rows"),
                "road_network": raw_2015["source"].get("road_network"),
            },
            "osm_extracts": {
                "2024": {
                    "date": raw_2024["source"].get("osm_extract_date"),
                    "url": raw_2024["source"].get("osm_source_url"),
                    "md5": raw_2024["source"].get("osm_md5"),
                },
            },
            "travel_time_limit_seconds": raw_2015["source"].get("travel_time_limit_seconds", 1200),
            "travel_time_model": raw_2015["source"].get("travel_time_model"),
            "distance_method": raw_2015["source"].get("distance_method"),
            "boundary_sample_spacing_m": raw_2015["source"].get("boundary_sample_spacing_m", 100),
            "score_model": "one two-stage PCA fitted to pooled 2015 and 2024 observations",
            "score_normalization": "one 0-100 min-max range across 2015 and 2024 projected scores",
            "facility_count_metric": "sum of the 28 facility types after adding all classified points covered by the park polygon to the boundary-sample counts reachable within 20 minutes of estimated vehicle driving time; points inside a park are counted even when outside the road-network catchment",
            "interior_facility_counts": {
                "source_file": "data/national-pca-internal-facility-counts-2015-2024.json (generated from the app's existing 2015 POIs and the exact 2024-01-01 Geofabrik OSM snapshot)",
                "point_rule": raw_internal["source"].get("point_rule"),
                "facility_taxonomy": raw_internal["source"].get("facility_taxonomy"),
            },
        },
        "park_type_filter": "1",
        "n_parks": len(park_ids),
        "n_training_observations": len(park_ids) * len(TRAINING_YEARS),
        "n_requested_facilities": len(facility_ids),
        "n_active_facilities": int(eligible.sum()),
        "groups": groups,
        "first_stage": first_payload,
        "second_stage": second_payload,
        "comparisons": comparisons,
        "score_range": [score_min, score_max],
    }


def main() -> None:
    result = build_result()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(
        f"Fitted one shared 2015/2024 two-stage PCA: {result['n_parks']} parks, "
        f"{result['n_training_observations']} training observations, "
        f"{result['n_active_facilities']} active facility types, {len(result['groups'])} groups"
    )
    print(f"Wrote {OUTPUT}")


if __name__ == "__main__":
    main()
