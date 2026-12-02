# 대한민국 POI 시설 지도

대한민국 전역의 OpenStreetMap POI 시설을 빨간 점으로, 시도 경계만 선으로 표시하는 정적 Leaflet 앱입니다.

## 실행

`.venv`에 설치한 GeoPandas 환경에서 프로젝트 루트에서 실행합니다.

```powershell
..\.venv\Scripts\python.exe scripts\build_data.py
python -m http.server 8000 --directory .
```

브라우저에서 `http://localhost:8000`을 엽니다. 정적 배포 전에는 `scripts/build_data.py`로 `dist/data`를 생성하고 `index.html`을 `dist/index.html`로 복사합니다.

## 데이터 출처

- POI: Geofabrik OSM points of interest Shapefile, 포함 파일은 `data/poi-osm/`에 있습니다. © OpenStreetMap contributors, ODbL.
- 시도 경계: [southkorea/southkorea-maps](https://github.com/southkorea/southkorea-maps), KOSTAT 2018, GeoJSON. 세부 라이선스는 `data/boundaries/LICENSE.md`를 참고하세요.
