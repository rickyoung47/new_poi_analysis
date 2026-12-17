# 대한민국 산업단지 시설 분석 지도

`data/DAM_DAN/`의 1,363개 산업단지 경계를 지도에 표시합니다. POI 점은 지도에 표시하지 않습니다. `2015시설개수점수` 탭은 기존 시설별 POI 개수 합계를 유지하고, `주성분분석` 탭은 지정한 POI Shapefile을 사용한 2단계 PCA와 산업단지별 시설점수를 보여줍니다.

## 주성분분석

- 시설 자료는 `data/poi-osm/gis_osm_pois_free_1.shp`의 `fclass`, `name`, 위치만 사용합니다. 다른 시점의 POI를 새로 가져오지 않습니다.
- 28개 요청 시설을 원자료의 분류값과 명시적 이름으로 구분합니다. 분류 근거를 찾지 못한 유형은 `미분류`로 표시하고 PCA에서 제외합니다. 학교급·보육시설·의료·복지처럼 이름으로 일부만 구분한 분류와 도서관의 공공·민간 구분 한계는 탭에 표시합니다.
- 각 산업단지 대표점에서 POI와 도로를 연결하는 구간은 30km/h로 환산하고, OSM 제한속도를 우선 적용한 뒤 도로 등급별 기본속도로 추정한 차량 주행시간 20분 이내 시설을 집계합니다.
- 1단계는 시설 개수에 `log(1+x)` 변환과 표준화를 적용한 PCA입니다. 누적 설명분산 80%까지의 성분을 Varimax 회전하고, 각 시설을 절대 회전 적재량이 가장 큰 성분의 유형으로 묶습니다.
- 2단계는 통합 유형별 시설 개수를 다시 PCA에 넣습니다. 누적 설명분산 80%까지의 PC 점수를 고유값 비율로 가중합하고, 각 PC 방향을 총 시설 수와 맞춘 뒤 최솟값 0, 최댓값 100으로 변환해 산업단지별 상대 지표로 표시합니다.
- 도로망 PBF는 거리 산정에만 사용합니다. POI 시설 자료는 위에 지정한 Shapefile만 사용합니다. PCA 점수는 이 POI 자료의 시설 분포를 요약하며 시설의 사회적 중요도를 나타내지는 않습니다.

## 데이터 다시 생성 및 로컬 미리보기

Python 3.11 환경에서 필요한 패키지를 설치하고 프로젝트 루트에서 실행합니다.

```powershell
py -3.11 -m pip install geopandas pyrosm networkx scipy
py -3.11 scripts\build_data.py
py -3.11 scripts\build_industrial_scores.py
py -3.11 scripts\build_pca_counts.py --osm-pbf "$env:TEMP\south-korea-latest.osm.pbf"
py -3.11 scripts\build_pca.py
Copy-Item -Force index.html dist\index.html
python -m http.server 8000 --directory dist
```

도로망 PBF가 없다면 `build_industrial_scores.py`가 Geofabrik에서 최신 한국 OSM 차량 도로망(PBF, 약 280MB)을 시스템 임시 폴더에 내려받습니다. `build_pca_counts.py`는 그 PBF를 거리 계산에만 사용합니다. 브라우저에서 `http://localhost:8000`을 엽니다.

## 데이터 출처

- POI: Geofabrik OSM points of interest Shapefile, `data/poi-osm/`. © OpenStreetMap contributors, ODbL.
- 차량 도로망: [Geofabrik South Korea](https://download.geofabrik.de/asia/south-korea.html). © OpenStreetMap contributors, ODbL.
- 산업단지: `data/DAM_DAN/` 제공 데이터.
- 시도 경계: [southkorea/southkorea-maps](https://github.com/southkorea/southkorea-maps), KOSTAT 2018. 이용 조건은 `data/boundaries/LICENSE.md`를 참고하세요.

## 최신 POI 주성분분석-2

`pca2.html`은 `..\zoning\indcluster data\POI`의 시도별 POI Shapefile 16개를 사용합니다. `poi_cl_dc` 분류코드와 `poi_nm` 명칭을 바탕으로 요청된 28개 시설 유형을 구분하고, OSM 제한속도 우선과 도로 등급별 기본속도를 적용한 차량 주행시간 20분 기준 시설수로 2단계 PCA를 수행합니다. 백화점은 주요 백화점 체인명, 어린이 놀이터는 공원·장소·건물 코드와 명칭을 함께 확인합니다. 보건소는 공중보건의료업 코드(203158000000)로 구분합니다.

```powershell
py -3.11 scripts\build_pca2_counts.py --poi-root "..\zoning\indcluster data\POI" --osm-pbf "$env:LOCALAPPDATA\Temp\south-korea-latest.osm.pbf"
py -3.11 scripts\build_pca2.py
Copy-Item pca2.html dist\pca2.html -Force
Copy-Item index.html dist\index.html -Force
```

결과는 `dist/data/pca2-facility-counts.json`과 `dist/data/pca2-results.json`에 저장합니다.

## 2015·현재 비교와 산업단지 경계 기준 비교

- `compare.html`은 기존 점 기반 2015 PCA와 최신 POI PCA의 산업단지별 점수를 비교합니다. 국가산업단지 스위치를 켜면 산업단지 원자료의 `DANJI_TYPE=1`만 표시합니다.
- `compare2.html`은 산업단지 경계선을 100m 간격으로 표본화하고 OSM 제한속도와 도로 등급별 기본속도로 추정한 차량 주행시간 20분 이내 시설을 집계합니다. 각 산단 경계 내부의 분류 대상 POI는 그 산단 점수에서 제외하고, 제외 대상 전체 개수를 2015·2024 순서로 표에 표시합니다. 이 경계 기준 개수로 각 연도 1·2단계 PCA를 다시 적합합니다.
- `national.html`은 국가산업단지 65곳의 2024년·2025년 시설수를 같은 공통 PCA로 비교합니다. 두 해를 합친 130개 산단-연도 관측치로 1단계 시설 유형 그룹화와 2단계 통합 유형 PCA를 각각 한 번 적합합니다.
- 2024년과 2025년 자료는 Geofabrik의 `south-korea-240101.osm.pbf` 및 `south-korea-250101.osm.pbf` 스냅샷입니다. 각 스냅샷의 POI와 차량도로망을 사용해 100m 경계 표본점 기준 20km 시설수를 다시 집계합니다.
- 2024·2025 점수는 같은 성분행렬, PC 가중치와 0–100 기준을 사용합니다. 2015년 점수는 2024·2025 PCA 모델에 투영하며, 2015·2024·2025 점수에 하나의 정규화 범위를 적용합니다. 페이지에는 2024–2025 시설수·점수 증감표와 2015–2025 점수 비교표를 표시합니다.
- `national-pca-2024-2025-share.html`은 PCA 결과 데이터와 보고서 스크립트를 포함한 단일 HTML 공유 파일입니다. 브라우저에서 직접 열 수 있으며 `py -3.11 scripts\build_national_share_page.py`로 다시 만듭니다.
- 경계 표본점과 도로 노드 및 POI 노드의 연결구간은 30km/h로 환산합니다. 도로망 각 구간은 OSM maxspeed를 우선 적용하고, 제한속도가 없으면 도로 등급별 기본속도를 적용해 추정 주행시간을 합산합니다. POI 분류·개수 데이터는 각 시기의 지정 POI 파일을 사용합니다.

경계 거리 점수와 페이지 자료를 다시 생성하려면 다음을 실행합니다.

```powershell
py -3.11 scripts\build_boundary_counts.py --poi-root "..\zoning\indcluster data\POI" --osm-pbf "$env:LOCALAPPDATA\Temp\south-korea-latest.osm.pbf"
py -3.11 scripts\build_boundary_pca.py --input dist\data\pca-boundary-facility-counts.json --output dist\data\pca-boundary-results.json
py -3.11 scripts\build_boundary_pca.py --input dist\data\pca2-boundary-facility-counts.json --output dist\data\pca2-boundary-results.json
py -3.11 scripts\build_boundary_pca.py --input dist\data\pca-boundary-facility-counts.json --output dist\data\national-pca-boundary-results.json --park-type 1
py -3.11 scripts\build_national_osm_boundary_counts.py --osm-pbf "$env:LOCALAPPDATA\Temp\south-korea-latest.osm.pbf"
py -3.11 scripts\build_boundary_pca.py --input dist\data\national-pca2-boundary-facility-counts.json --output dist\data\national-pca2-boundary-results.json --park-type 1
py -3.11 scripts\build_national_osm_boundary_counts.py --osm-pbf "$env:LOCALAPPDATA\Temp\south-korea-240101.osm.pbf" --output dist\data\national-pca-2024-boundary-facility-counts.json --year 2024 --snapshot-date 2024-01-01 --source-url https://download.geofabrik.de/asia/south-korea-240101.osm.pbf
py -3.11 scripts\build_national_osm_boundary_counts.py --osm-pbf "$env:LOCALAPPDATA\Temp\south-korea-250101.osm.pbf" --output dist\data\national-pca-2025-boundary-facility-counts.json --year 2025 --snapshot-date 2025-01-01 --source-url https://download.geofabrik.de/asia/south-korea-250101.osm.pbf
py -3.11 scripts\build_national_shared_period_pca.py
py -3.11 scripts\build_national_share_page.py
```


## 통합 PCA (2015·2024)

`national-integrated.html`과 `national-integrated-exterior.html`은 앱의 기존 2015년 POI와 Geofabrik 2024-01-01 OSM POI를 사용해 공통 2단계 PCA를 적합합니다. 65개 산업단지의 2015년·2024년, 총 130개 관측치로 1단계 시설 유형을 그룹화하고 2단계 통합 유형 PCA를 적합합니다. 산업단지 경계의 100m 표본점에서 시작해 OSM 제한속도와 도로 등급별 기본속도로 추정한 차량 주행시간 20분 이내의 POI를 집계하며, 통합 PCA에서는 경계 안의 분류 시설도 더합니다. 경계 제외 페이지는 내부 POI를 시설 유형별 집계 및 PCA 입력에서 빼고 별도 표시합니다. 두 연도의 점수는 공통 성분행렬과 0–100 정규화 범위를 사용합니다.

내부 시설 유형별 수를 다시 만들려면 같은 Geofabrik PBF 스냅샷 파일을 제공한 뒤 결과와 공유 파일을 순서대로 생성합니다.

```powershell
python scripts\build_national_internal_facility_counts.py --osm-pbf "$env:TEMP\south-korea-240101.osm.pbf"
python scripts\build_national_integrated_pca.py
python scripts\build_national_integrated_share_page.py
```

내부 유형별 집계는 `dist/data/national-pca-internal-facility-counts-2015-2024.json`, 분석 결과는 `dist/data/national-pca-integrated-2015-2024-results.json`, 앱 페이지는 `national-integrated.html`, 자체 데이터를 포함한 공유 파일은 `national-pca-2015-2024-integrated-share.html`에 저장됩니다. 2015년 시설자료는 앱의 기존 기준자료이고, 2024년은 고정된 2024-01-01 OSM 스냅샷입니다. 출처별 자료 범위 차이를 고려해 점수는 공통 모델에서의 상대 지표로 해석합니다.

### 경계 내부 시설 제외 버전

`national-integrated-exterior.html`은 유형별 PCA 입력을 만들기 전에 국가산단 경계 내부 POI를 제외한 별도 비교 페이지입니다. 기존 2015·2024 경계 집계 JSON은 유형별 `counts`에서 내부 POI를 이미 차감하고 `internal_facility_count`에 별도로 기록하므로, 이 버전은 외부 시설 전용 `counts`만 사용합니다. 기본 `national-integrated.html`은 내부 시설을 유형별로 다시 합산해 PCA 입력과 점수 비교 시설 수에 포함합니다.

```powershell
python scripts\build_national_integrated_exterior_pca.py
python scripts\build_national_integrated_exterior_share_page.py
```

외부 전용 결과 JSON은 `dist/data/national-pca-integrated-exterior-2015-2024-results.json`, 단독 공유 파일은 `national-pca-2015-2024-exterior-share.html`에 생성됩니다. 마지막 비교표에는 경계 외부 시설 수만 표시하고 내부 시설 수 필드는 포함하지 않습니다.

## 국가산업단지-연속수치 PCA

“정주시설분류.xlsx”의 시설분류를 13개 연속수치도 시설분류로 대응해 연도별 국가산업단지 65곳의 시설수를 산출하고, 기존과 같은 2단계 PCA를 적합합니다.

각 연도 원자료를 읽고 결과 JSON을 생성하려면 Python 3와 7-Zip으로 아래 명령을 순서대로 실행합니다.

```powershell
python scripts\build_national_continuous_counts.py
python scripts\build_national_continuous_pca.py
```

집계는 산업단지 경계 바깥의 직선거리 20km 범위를 쓰고 경계 안 시설은 제외합니다. 시설수 집계 범위는 기존 실제 차량 도로망 최단거리와 달라서, 페이지에서 구분해 표시합니다. 파일은 `dist/data/national-continuous-{year}-counts.json`과 `dist/data/national-continuous-{year}-results.json`에 저장됩니다.
## 2015?2024 OSM 20? ?? PCA

`pca2.html`? `compare2.html`? 2015? POI Shapefile ? 2024-01-01 Geofabrik OSM ???? ?????. ?????? ?? 100m ???? POI? ?? ??? ???? ??? ????, OSM `maxspeed`? ?? ?????. ????? ??? ?? ??? ????? ???? ?? ??? 30km/h? ?????. ?? ????? 20? ??? ??? ???? ?? ?? POI? ?????. ??? ????? ???? ????.

? ???? ?? ??? 1?? ?? ?? PCA? 2?? ?? ?? PCA? ?? ?????. 2015?2024 ?? ?? ????? ??? ??????? ?? ? ?? ??? `compare2.html`?? ?????.
