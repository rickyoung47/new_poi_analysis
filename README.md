# 대한민국 산업단지 시설 분석 지도

`data/DAM_DAN/`의 1,363개 산업단지 경계를 지도에 표시합니다. POI 점은 지도에서 표시하지 않으며, `2015시설개수점수` 탭에서 산업단지를 선택하면 시설 종류별 POI 개수와 합산 점수를 보여줍니다.

## 점수 계산

- Geofabrik의 South Korea OSM 차량 도로망을 기준으로 산업단지 대표점과 POI 좌표를 각각 가장 가까운 도로망 노드에 연결합니다.
- 연결 구간과 차량 도로망 최단거리의 합이 20km 이내인 POI를 셉니다.
- 제시된 표의 기준거리와 고정 시설개수는 사용하지 않고, 표에 적힌 시설 분류와 종류별 개수를 합산합니다.
- OSM의 병원·유치원 등 일부 일반 분류는 세부 종류가 없을 수 있습니다. 이름에서 세부 유형이 명확히 확인되는 경우에만 별도 유형으로 분류합니다.
- PCA 탭은 `log(1+개수)` 변환 후 표준화한 18개 시설 변수를 분석합니다. 성분행렬은 적재량을, 총분산 표는 성분별 고유값·설명분산·누적설명분산을 표시합니다. PCA 적재량은 시설의 사회적 중요도를 뜻하지 않습니다.

## 데이터 다시 생성 및 로컬 미리보기

Python 3.11 환경에서 필요한 패키지를 설치하고 프로젝트 루트에서 실행합니다.

```powershell
py -3.11 -m pip install geopandas pyrosm networkx scipy
py -3.11 scripts\build_data.py
py -3.11 scripts\build_industrial_scores.py
Copy-Item -Force index.html dist\index.html
python -m http.server 8000 --directory dist
```

도로망 파일이 없으면 분석 스크립트가 Geofabrik에서 최신 한국 OSM 도로 데이터(PBF, 약 280MB)를 시스템 임시 폴더에 내려받습니다. 브라우저에서 `http://localhost:8000`을 엽니다.

## 데이터 출처

- POI: Geofabrik OSM points of interest Shapefile, `data/poi-osm/`. © OpenStreetMap contributors, ODbL.
- 차량 도로망: [Geofabrik South Korea](https://download.geofabrik.de/asia/south-korea.html). © OpenStreetMap contributors, ODbL.
- 산업단지: `data/DAM_DAN/` 제공 데이터.
- 시도 경계: [southkorea/southkorea-maps](https://github.com/southkorea/southkorea-maps), KOSTAT 2018. 이용 조건은 `data/boundaries/LICENSE.md`를 참고하세요.
