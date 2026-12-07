# Геоданные Челябинской области

Снимок данных OpenStreetMap от 31 мая 2026 года. Граница соответствует отношению [77687](https://www.openstreetmap.org/relation/77687). В наборе 806 озёр — замкнутые объекты, помеченные `natural=water` и `water=lake`. Населённые пункты, дороги, реки, пруды и водохранилища в набор не входят.

Источник: [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright). Геоданные распространяются по [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/).

Запросы Overpass:

```text
[out:json][timeout:35];
rel["ISO3166-2"="RU-CHE"];
out geom;
```

```text
[out:json][timeout:100];
area["ISO3166-2"="RU-CHE"]->.region;
wr["natural"="water"]["water"="lake"](area.region);
out geom;
```

Геометрия преобразована через osmtogeojson; озёра обрезаны по границе области с сохранением внутренних колец. Граница упрощена с допуском 0,00012°, озёра — с допуском 0,000025°. Координаты округлены до шести знаков. Положение береговой линии может отличаться от фактического.

`chelyabinsk.json.gz` содержит JSON. Поле `bounds` задаёт прямоугольник области в порядке запад, юг, восток, север. `region` содержит координаты GeoJSON MultiPolygon. Каждый элемент `lakes` хранит идентификатор OSM, название, прямоугольник, внутреннюю точку для перехода по поиску и координаты MultiPolygon.

## Свердловская область

`sverdlovsk.json.gz` использует тот же формат. Граница — отношение OpenStreetMap [79379](https://www.openstreetmap.org/relation/79379). Снимок от 7 декабря 2026 года взят из [выгрузки Geo2Day](https://geo2day.com/russia/ural_federal_district/sverdlovsk_oblast.html). Замкнутые объекты с `natural=water` и `water=lake` собраны Osmium, обрезаны по границе области и упрощены с теми же допусками, что и для Челябинской области. В снимке 1 240 озёр, у 272 есть названия. Данные OpenStreetMap распространяются по ODbL 1.0.
