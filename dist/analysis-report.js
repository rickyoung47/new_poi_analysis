(function () {
  const esc = value => String(value ?? "").replace(/[&<>"']/g, c => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  })[c]);
  const fmt = value => Number(value || 0).toLocaleString("ko-KR");
  const pct = value => `${Number(value || 0).toFixed(2)}%`;

  function varianceTable(stage, weighted) {
    const weightHead = weighted ? "<th class=\"num\">지표 가중치 (%)</th>" : "";
    const rows = stage.variance.map(row => `<tr><td>${esc(row.component)}</td><td class="num">${Number(row.eigenvalue).toFixed(4)}</td><td class="num">${pct(row.explained_pct)}</td>${weighted ? `<td class="num">${pct(row.index_weight_pct || 0)}</td>` : ""}<td class="num">${pct(row.cumulative_pct)}</td></tr>`).join("");
    return `<div class="table-wrap"><table class="variance"><thead><tr><th>성분</th><th class="num">고유값</th><th class="num">설명분산 (%)</th>${weightHead}<th class="num">누적설명분산 (%)</th></tr></thead><tbody>${rows}</tbody><tfoot><tr><th>총분산 / 전체</th><td class="num">${Number(stage.total_variance).toFixed(4)}</td><td class="num">100.00%</td>${weighted ? "<td class=\"num\">100.00%</td>" : ""}<td class="num">100.00%</td></tr></tfoot></table></div>`;
  }

  function matrixTable(stage, first) {
    const pcs = stage.variance.map(row => row.component);
    const extra = first ? "<th>생활권</th><th>PCA 통합 유형</th>" : "<th>유형 구성</th>";
    const head = `<thead><tr><th>시설분류</th><th>시설 종류</th>${extra}${pcs.map(pc => `<th class="num">${esc(pc)}</th>`).join("")}</tr></thead>`;
    const rows = stage.matrix.map(row => `<tr><td>${esc(row.category)}</td><td>${esc(row.name)}</td>${first ? `<td>${esc(row.life_sphere || "—")}</td><td>${esc(row.group || row.status)}</td>` : `<td>${esc((row.members || []).join(" · "))}</td>`}${(row.loadings || []).map(value => `<td class="num">${value === null ? "—" : Number(value).toFixed(3)}</td>`).join("")}</tr>`).join("");
    return `<div class="table-wrap"><table class="matrix">${head}<tbody>${rows}</tbody></table></div>`;
  }

  function groupingTable(stage) {
    const sourceCountLabel = stage.source_rows_label || "원자료 POI";
    const rows = stage.matrix.map(row => `<tr><td>${esc(row.category)}</td><td>${esc(row.name)}</td><td>${esc(row.life_sphere || "—")}</td><td class="num">${fmt(row.source_rows)}</td><td>${esc(row.group || row.status)}</td><td class="num">${row.group_loading === null ? "—" : Number(row.group_loading).toFixed(3)}</td><td>${esc(row.status)}</td><td>${esc(row.source_note || "")}</td></tr>`).join("");
    return `<div class="table-wrap"><table><thead><tr><th>시설분류</th><th>시설 종류</th><th>생활권</th><th class="num">${esc(sourceCountLabel)}</th><th>PCA 통합 유형</th><th class="num">회전 적재량</th><th>자료 처리</th><th>분류 근거</th></tr></thead><tbody>${rows}</tbody></table></div>`;
  }

  window.pcaReportHTML = function (title, data) {
    const first = data.first_stage;
    const second = data.second_stage;
    const firstRetained = first.variance[first.retained_components_80pct - 1]?.cumulative_pct || 0;
    const secondRetained = second.variance[second.retained_components_80pct - 1]?.cumulative_pct || 0;
    return `<section class="card report-card">
      <h2>${esc(title)} 2단계 PCA 결과</h2>
      <div class="summary">산업단지 ${fmt(data.n_parks)}곳 · 요청 시설 ${data.n_requested_facilities}종 중 PCA 투입 ${data.n_active_facilities}종 · 통합 유형 ${data.groups.length}개<br>1단계 총분산 <strong>${Number(first.total_variance).toFixed(2)}</strong>, PC1–PC${first.retained_components_80pct} 누적 설명분산 ${pct(firstRetained)} · 2단계 총분산 <strong>${Number(second.total_variance).toFixed(2)}</strong>, PC1–PC${second.retained_components_80pct} 누적 설명분산 ${pct(secondRetained)}</div>
      <h3>1단계 · 시설 유형 그룹화</h3>
      <p class="note">log(1+개수) 변환과 표준화 후 PCA를 적용하고 누적 설명분산 80%까지의 성분을 Varimax 회전했습니다.</p>
      ${groupingTable(first)}
      <h3>1단계 설명분산</h3>${varianceTable(first, false)}
      <h3>1단계 시설분류별 성분행렬</h3>${matrixTable(first, true)}
      <h3>2단계 · 통합 유형별 PCA</h3>
      <p class="note">통합 유형별 개수로 PCA를 다시 수행하고, 보유 성분의 고유값 비율로 점수를 가중했습니다.</p>
      ${varianceTable(second, true)}
      <h3>2단계 통합 시설분류별 성분행렬</h3>${matrixTable(second, false)}
    </section>`;
  };

  // Generated from the local post-2016 industrial park list; IDs are matched by name and park type.
  window.after2016ParkIds = new Set([
    "130010", "136010", "141050", "141060", "143050", "144070", "145050", "145060",
    "147070", "148081", "148082", "148090", "150010", "211030", "226300", "226310",
    "226320", "227160", "228120", "228140", "228150", "229090", "230080", "231200",
    "231210", "231230", "231240", "231270", "231280", "236140", "236150", "236170",
    "241BA0", "241BB0", "241BC0", "241BD0", "241BE0", "241BF0", "241BG0", "241BH0",
    "241BJ0", "241BK0", "241BL0", "241BM0", "241BN0", "241BO0", "241BP0", "241BQ0",
    "241BR0", "241BS0", "241BT0", "241BV0", "241BW0", "241BX0", "241BY0", "241BZ0",
    "241C00", "241C10", "241C30", "241C40", "241C50", "241C60", "241C70", "241C80",
    "241C90", "241CA0", "241CC0", "241CD0", "241CE0", "241CF0", "241CG0", "241CH0",
    "241CI0", "241CJ0", "241CK0", "241CL0", "241CM0", "241CN0", "241CO0", "241CS0",
    "241CT0", "241CU0", "241CV0", "241CW0", "242350", "242390", "242400", "243130",
    "243410", "243632", "243740", "243750", "243760", "243770", "243780", "243800",
    "243810", "243820", "243830", "243840", "243850", "243870", "243880", "243890",
    "243900", "243910", "243920", "243930", "243940", "243950", "243960", "243970",
    "243980", "243990", "243A00", "243A10", "243A20", "243A30", "243A40", "243A50",
    "243A60", "243A70", "243A80", "243AA0", "243AB0", "244130", "244660", "244670",
    "244680", "244690", "244700", "244720", "244730", "244740", "244750", "244770",
    "244780", "244790", "244800", "244810", "244820", "244830", "244840", "244850",
    "244860", "244870", "244880", "244910", "244950", "244970", "245290", "245300",
    "246110", "246250", "246360", "246380", "247310", "247770", "247780", "247790",
    "247810", "247820", "247830", "247840", "247860", "247880", "247890", "247900",
    "247930", "248AK0", "248AM0", "248AN0", "248AQ0", "248AR0", "248AT0", "248AW0",
    "248AY0", "248B00", "248B10", "248B20", "248B30", "248B40", "248B50", "248B60",
    "248B70", "248B80", "248B90", "326050", "327020", "327030", "329020", "330010",
    "330020", "331010", "341040", "341050", "341060", "341070", "341080", "341090",
    "341100", "341110", "341120", "341130", "341140", "341150", "341170", "342050",
    "342060", "344030", "346010", "347020", "348020", "350010", "442450", "442490",
    "442500", "442510", "443450", "443460", "444550", "444980", "444990", "445590",
    "445600", "445610", "446460", "446490", "446670", "446690", "446710", "447710",
    "448860"
  ]);

  window.pcaScoreRows = function (oldData, latestData, parkTypes, nationalOnly) {
    const oldScores = oldData.second_stage.park_scores;
    const latestScores = latestData.second_stage.park_scores;
    const latestById = new Map(latestScores.map(row => [String(row.park_id), row]));
    return oldScores.flatMap(oldRow => {
      const id = String(oldRow.park_id);
      const latest = latestById.get(id);
      if (!latest || (nationalOnly && String(parkTypes.get(id)) !== "1")) return [];
      return [{
        park_id: id,
        name: latest.name || oldRow.name,
        old_score: Number(oldRow.score),
        latest_score: Number(latest.score),
        internal_2015: Number(oldRow.internal_facility_count || 0),
        internal_latest: Number(latest.internal_facility_count || 0),
        delta: Number(latest.score) - Number(oldRow.score),
      }];
    }).sort((a, b) => b.delta - a.delta || a.name.localeCompare(b.name, "ko"));
  };

  window.scoreDifferenceTable = function (rows) {
    return rows.map(row => `<tr><td>${esc(row.name)}</td><td class="num">${row.old_score.toFixed(2)}</td><td class="num">${row.latest_score.toFixed(2)}</td><td class="num delta ${row.delta > 0 ? "up" : row.delta < 0 ? "down" : "flat"}">${row.delta > 0 ? "+" : ""}${row.delta.toFixed(2)}</td></tr>`).join("") || `<tr><td colspan="4" class="empty">표시할 산업단지가 없습니다.</td></tr>`;
  };
})();
