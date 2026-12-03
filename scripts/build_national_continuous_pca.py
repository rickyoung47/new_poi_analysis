"""Run two-stage PCA on the 2015 and 2024 continuous-map facility counts."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VARIANCE_TARGET = 0.80


def _transpose(matrix):
    return [list(column) for column in zip(*matrix)] if matrix else []


def _matmul(left, right):
    if not left or not right:
        return []
    right_t = _transpose(right)
    return [[sum(a * b for a, b in zip(row, column)) for column in right_t] for row in left]


def _identity(size):
    return [[1.0 if row == column else 0.0 for column in range(size)] for row in range(size)]


def _symmetric_eigen(matrix):
    """Jacobi eigensolver for the small symmetric matrices used by this PCA."""
    size = len(matrix)
    values = [list(map(float, row)) for row in matrix]
    vectors = _identity(size)
    if size <= 1:
        return [values[0][0]] if size else [], vectors
    for _ in range(max(1, 100 * size * size)):
        p, q, largest = 0, 1, 0.0
        for row in range(size):
            for column in range(row + 1, size):
                magnitude = abs(values[row][column])
                if magnitude > largest:
                    p, q, largest = row, column, magnitude
        if largest < 1e-13:
            break
        app = values[p][p]
        aqq = values[q][q]
        apq = values[p][q]
        tau = (aqq - app) / (2 * apq)
        sign = 1.0 if tau >= 0 else -1.0
        tangent = sign / (abs(tau) + math.sqrt(1 + tau * tau))
        cosine = 1 / math.sqrt(1 + tangent * tangent)
        sine = tangent * cosine
        values[p][p] = app - tangent * apq
        values[q][q] = aqq + tangent * apq
        values[p][q] = values[q][p] = 0.0
        for index in range(size):
            if index in (p, q):
                continue
            aip = values[index][p]
            aiq = values[index][q]
            values[index][p] = values[p][index] = cosine * aip - sine * aiq
            values[index][q] = values[q][index] = sine * aip + cosine * aiq
        for index in range(size):
            vip = vectors[index][p]
            viq = vectors[index][q]
            vectors[index][p] = cosine * vip - sine * viq
            vectors[index][q] = sine * vip + cosine * viq
    eigenvalues = [values[index][index] for index in range(size)]
    order = sorted(range(size), key=lambda index: eigenvalues[index], reverse=True)
    return [max(0.0, eigenvalues[index]) for index in order], [
        [vectors[row][index] for index in order] for row in range(size)
    ]


def _pca(counts):
    if len(counts) < 2 or not counts or not counts[0]:
        raise ValueError("PCA requires at least two observations and one requested variable")
    transformed = [[math.log1p(value) for value in row] for row in counts]
    column_count = len(transformed[0])
    means = [sum(row[column] for row in transformed) / len(transformed) for column in range(column_count)]
    stds = []
    for column, mean in enumerate(means):
        stds.append(math.sqrt(sum((row[column] - mean) ** 2 for row in transformed) / (len(transformed) - 1)))
    active_positions = [index for index, value in enumerate(stds) if value > 1e-12]
    if not active_positions:
        raise ValueError("No facility type varies across the selected parks")
    z = [
        [(row[column] - means[column]) / stds[column] for column in active_positions]
        for row in transformed
    ]
    z_t = _transpose(z)
    correlation = _matmul(z_t, z)
    denominator = len(z) - 1
    correlation = [[value / denominator for value in row] for row in correlation]
    eigenvalues, vectors = _symmetric_eigen(correlation)
    loadings = [
        [vectors[row][column] * math.sqrt(eigenvalues[column]) for column in range(len(eigenvalues))]
        for row in range(len(vectors))
    ]
    for component in range(len(eigenvalues)):
        anchor = max(range(len(loadings)), key=lambda row: abs(loadings[row][component]))
        if loadings[anchor][component] < 0:
            for row in range(len(loadings)):
                loadings[row][component] *= -1
                vectors[row][component] *= -1
    total = sum(eigenvalues)
    if total <= 1e-12:
        raise ValueError("PCA total variance is zero")
    ratios = [value / total for value in eigenvalues]
    cumulative = []
    running = 0.0
    for ratio in ratios:
        running += ratio
        cumulative.append(running)
    retained = next((index + 1 for index, value in enumerate(cumulative) if value >= VARIANCE_TARGET), len(cumulative))
    return {
        "active_positions": active_positions,
        "z": z,
        "eigenvalues": eigenvalues,
        "vectors": vectors,
        "loadings": loadings,
        "total_variance": total,
        "ratios": ratios,
        "cumulative": cumulative,
        "retained": retained,
    }


def _orthonormal_completion(columns, size):
    """Complete an orthonormal column basis for a square SVD fallback."""
    result = [list(column) for column in columns]
    for seed in range(size):
        vector = [1.0 if index == seed else 0.0 for index in range(size)]
        for basis in result:
            projection = sum(a * b for a, b in zip(vector, basis))
            vector = [a - projection * b for a, b in zip(vector, basis)]
        norm = math.sqrt(sum(value * value for value in vector))
        if norm > 1e-10:
            result.append([value / norm for value in vector])
        if len(result) == size:
            break
    return result[:size]


def _svd_polar_rotation(matrix):
    """Return U @ V.T for the square matrix used in Varimax."""
    size = len(matrix)
    gram = _matmul(_transpose(matrix), matrix)
    eigenvalues, vectors = _symmetric_eigen(gram)
    right_columns = [[vectors[row][column] for row in range(size)] for column in range(size)]
    left_columns = []
    for column, eigenvalue in enumerate(eigenvalues):
        singular = math.sqrt(max(eigenvalue, 0.0))
        if singular > 1e-10:
            vector = [
                sum(matrix[row][inner] * right_columns[column][inner] for inner in range(size)) / singular
                for row in range(size)
            ]
            for basis in left_columns:
                projection = sum(a * b for a, b in zip(vector, basis))
                vector = [a - projection * b for a, b in zip(vector, basis)]
            norm = math.sqrt(sum(value * value for value in vector))
            if norm > 1e-10:
                left_columns.append([value / norm for value in vector])
                continue
        left_columns.append([])
    present = [column for column in left_columns if column]
    completed = _orthonormal_completion(present, size)
    supplemental = completed[len(present) :]
    cursor = 0
    for index, column in enumerate(left_columns):
        if not column:
            left_columns[index] = supplemental[cursor]
            cursor += 1
    left_rows = _transpose(left_columns)
    right_rows = _transpose(right_columns)
    return _matmul(left_rows, _transpose(right_rows))


def _varimax(loadings, tolerance=1e-7, max_iterations=500):
    if not loadings or len(loadings[0]) <= 1:
        return [row[:] for row in loadings]
    row_count = len(loadings)
    component_count = len(loadings[0])
    rotation = _identity(component_count)
    previous = 0.0
    for _ in range(max_iterations):
        rotated = _matmul(loadings, rotation)
        cross = _matmul(_transpose(rotated), rotated)
        varimax_target = [
            [
                rotated[variable][component] ** 3
                - (rotated[variable][component] * cross[component][component] / row_count)
                for component in range(component_count)
            ]
            for variable in range(row_count)
        ]
        target = _matmul(_transpose(loadings), varimax_target)
        polar = _svd_polar_rotation(target)
        rotation = _matmul(rotation, polar)
        rotated_target = _matmul(target, polar)
        objective = sum(rotated_target[index][index] for index in range(component_count))
        if previous and objective - previous <= tolerance * previous:
            break
        previous = objective
    rotated = _matmul(loadings, rotation)
    anchors = []
    for component in range(component_count):
        anchor = max(range(row_count), key=lambda row: abs(rotated[row][component]))
        if rotated[anchor][component] < 0:
            for row in range(row_count):
                rotated[row][component] *= -1
        anchors.append(anchor)
    order = sorted(range(component_count), key=lambda component: (anchors[component], component))
    return [[row[index] for index in order] for row in rotated]


def _variance_rows(pca, weights=None):
    retained_total = sum(pca["eigenvalues"][: pca["retained"]])
    rows = []
    for index, eigenvalue in enumerate(pca["eigenvalues"]):
        rows.append(
            {
                "component": f"PC{index + 1}",
                "eigenvalue": eigenvalue,
                "explained_pct": pca["ratios"][index] * 100,
                "index_weight_pct": (eigenvalue / retained_total * 100)
                if weights is None and index < pca["retained"] and retained_total
                else (weights[index] * 100 if weights is not None and index < len(weights) else 0.0),
                "cumulative_pct": pca["cumulative"][index] * 100,
            }
        )
    return rows


def _stage_payload(pca, matrix, n_variables, n_active, weights=None):
    return {
        "n_variables": int(n_variables),
        "n_active_variables": int(n_active),
        "transform": "log1p(count)",
        "standardization": "sample-standard-deviation z-score; correlation-matrix PCA",
        "retained_components_80pct": int(pca["retained"]),
        "total_variance": float(pca["total_variance"]),
        "variance": _variance_rows(pca, weights),
        "matrix": matrix,
    }


def _pearson(left, right):
    mean_left = sum(left) / len(left)
    mean_right = sum(right) / len(right)
    numerator = sum((a - mean_left) * (b - mean_right) for a, b in zip(left, right))
    denominator = math.sqrt(
        sum((value - mean_left) ** 2 for value in left)
        * sum((value - mean_right) ** 2 for value in right)
    )
    return numerator / denominator if denominator else 0.0


def run_pca(raw):
    parks = raw["parks"]
    park_ids = list(parks)
    if len(park_ids) < 2:
        raise ValueError("PCA requires at least two national industrial parks")
    facilities = raw["facilities"]
    facility_ids = [facility["id"] for facility in facilities]
    counts = [
        [float(parks[park_id]["counts"].get(facility_id, 0)) for facility_id in facility_ids]
        for park_id in park_ids
    ]
    eligible = [index for index, facility in enumerate(facilities) if int(facility.get("source_rows", 0)) > 0]
    if not eligible:
        raise ValueError("No requested facility class occurs in the continuous-map data")
    first = _pca([[row[index] for index in eligible] for row in counts])
    active_positions = [eligible[index] for index in first["active_positions"]]
    retained_loadings = [row[: first["retained"]] for row in first["loadings"]]
    rotated = _varimax(retained_loadings)
    assignments = [max(range(first["retained"]), key=lambda group: abs(row[group])) for row in rotated]
    used_groups = sorted(set(assignments))
    group_id = {old_id: new_id for new_id, old_id in enumerate(used_groups, start=1)}
    grouped_members = {new_id: [] for new_id in group_id.values()}
    rotated_loading_by_facility = {}
    group_by_facility = {}
    for active_row, facility_index in enumerate(active_positions):
        assigned = assignments[active_row]
        new_id = group_id[assigned]
        grouped_members[new_id].append(facility_index)
        rotated_loading_by_facility[facility_index] = rotated[active_row][assigned]
        group_by_facility[facility_index] = new_id

    groups = []
    group_counts = [[0.0 for _ in grouped_members] for _ in park_ids]
    for column, (group_number, members) in enumerate(grouped_members.items()):
        for park_index, row in enumerate(counts):
            group_counts[park_index][column] = sum(row[index] for index in members)
        groups.append(
            {
                "id": f"group_{group_number}",
                "name": f"PCA 통합 유형 {group_number}",
                "members": [facilities[index]["name"] for index in members],
                "member_ids": [facility_ids[index] for index in members],
            }
        )

    second = _pca(group_counts)
    second_active_lookup = {position: row for row, position in enumerate(second["active_positions"])}
    second_matrix = []
    for group_index, group in enumerate(groups):
        if group_index in second_active_lookup:
            row_index = second_active_lookup[group_index]
            loadings = second["loadings"][row_index]
        else:
            loadings = [None] * len(second["eigenvalues"])
        second_matrix.append(
            {
                "id": group["id"],
                "category": "1단계 통합 유형",
                "name": group["name"],
                "members": group["members"],
                "loadings": loadings,
            }
        )

    retained_scores = _matmul(second["z"], [
        [second["vectors"][row][column] for column in range(second["retained"])]
        for row in range(len(second["vectors"]))
    ])
    total_group_counts = [sum(row) for row in group_counts]
    for component in range(second["retained"]):
        component_scores = [row[component] for row in retained_scores]
        if _pearson(component_scores, total_group_counts) < 0:
            for row in retained_scores:
                row[component] *= -1
            for row in second["vectors"]:
                row[component] *= -1
            for row in second["loadings"]:
                row[component] *= -1
            for row in second_matrix:
                if row["loadings"][component] is not None:
                    row["loadings"][component] *= -1
    retained_eigenvalues = second["eigenvalues"][: second["retained"]]
    retained_total = sum(retained_eigenvalues)
    weights = [value / retained_total for value in retained_eigenvalues]
    composite = [
        sum(row[index] * weights[index] for index in range(second["retained"]))
        for row in retained_scores
    ]
    low, high = min(composite), max(composite)
    scores = [50.0] * len(composite) if high - low <= 1e-12 else [
        (value - low) / (high - low) * 100 for value in composite
    ]
    park_scores = [
        {
            "park_id": park_id,
            "name": str(parks[park_id].get("name") or park_id),
            "park_type": str(parks[park_id].get("type") or "1"),
            "score": scores[index],
            "pc1_score": retained_scores[index][0],
            "internal_facility_count": int(parks[park_id].get("internal_facility_count", 0)),
            "rank": 0,
        }
        for index, park_id in enumerate(park_ids)
    ]
    park_scores.sort(key=lambda row: (-row["score"], row["name"], row["park_id"]))
    for rank, row in enumerate(park_scores, start=1):
        row["rank"] = rank

    active_set = set(active_positions)
    first_matrix = []
    active_row_by_position = {position: row for row, position in enumerate(active_positions)}
    for index, facility in enumerate(facilities):
        if index in active_set:
            active_row = active_row_by_position[index]
            loadings = first["loadings"][active_row]
            group = f"PCA 통합 유형 {group_by_facility[index]}"
            group_loading = rotated_loading_by_facility[index]
            status = "포함"
        else:
            loadings = [None] * len(first["eigenvalues"])
            group = None
            group_loading = None
            status = facility.get("source_status", "원자료에서 확인되지 않음")
            if index in eligible:
                status = "국가산단 간 분산 없음; PCA 제외"
        first_matrix.append(
            {
                "id": facility["id"],
                "category": facility["category"],
                "name": facility["name"],
                "life_sphere": None,
                "source_rows": int(facility.get("source_rows", 0)),
                "source_note": facility.get("source_note", ""),
                "status": status,
                "group": group,
                "group_loading": group_loading,
                "loadings": loadings,
            }
        )

    first_payload = _stage_payload(first, first_matrix, len(eligible), len(active_positions))
    second_payload = _stage_payload(second, second_matrix, len(groups), len(second["active_positions"]), weights)
    second_payload["score_component_weights"] = [
        {"component": f"PC{index + 1}", "weight_pct": weights[index] * 100}
        for index in range(second["retained"])
    ]
    second_payload["score_range"] = [0, 100]
    second_payload["park_scores"] = park_scores
    return {
        "source": dict(raw["source"], park_scope="DANJI_TYPE=1 (65 national industrial parks)"),
        "park_type_filter": "1",
        "n_parks": len(park_ids),
        "n_requested_facilities": len(facilities),
        "n_active_facilities": len(eligible),
        "groups": groups,
        "first_stage": first_payload,
        "second_stage": second_payload,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, choices=(2015, 2024), help="Build one year (default: both)")
    args = parser.parse_args()
    years = [args.year] if args.year else [2015, 2024]
    for year in years:
        input_path = ROOT / "dist" / "data" / f"national-continuous-{year}-counts.json"
        raw = json.loads(input_path.read_text(encoding="utf-8"))
        result = run_pca(raw)
        output_path = ROOT / "dist" / "data" / f"national-continuous-{year}-results.json"
        output_path.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(
            f"{year}: {result['n_parks']} parks, {result['n_active_facilities']} eligible facility types, "
            f"{len(result['groups'])} first-stage groups, score data -> {output_path}",
            flush=True,
        )


if __name__ == "__main__":
    main()
