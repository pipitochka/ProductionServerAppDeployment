# Домашняя работа 7: расширяем Kubernetes

Семинар к лекции «Расширяем Кубернетес»: свои ресурсы для ёлочных украшений.
Путь тот же, что у шарика на лекции: CRD задаёт словарь, Role даёт права,
контроллер приводит кластер к spec.

## Ресурсы

| Ресурс | Поля spec | Кто исполняет |
| --- | --- | --- |
| Ball (`bl`) | `size` 1–100 см, `color` из red, gold, blue, green, silver | контроллер пишет `status.ready` |
| Star (`st`) | `size` 1–100, `glow` (по умолчанию true) | контроллер пишет `status.ready` |
| Garland (`gl`) | `count`, `size`, `colors[]`, `spacing` (метры) | контроллер держит `count` шариков |
| Tree (`tr`) | `height` (метры), `garlands`, `star`, `garlandSize` | контроллер вешает гирлянды и звезду |

Имена короткие в `kubectl`: `bl`, `st`, `gl`, `tr`. Группа API — `newyear.example.com`, версия `v1`, scope Namespaced. Объекты учебные живут в namespace `newyear`.

## Правила

Проверяет API-сервер до записи в etcd, вебхук не нужен.

1. Золотой шарик не бывает меньше 20 см: `size >= 20 || color != gold`. То же на гирлянде, если в `colors` есть `gold`, иначе контроллер создал бы шарик, который Ball не примет.
2. Гирлянда длиннее 10 м на ёлку не влезет. Длина — `count * spacing` в метрах. Шаг 0,25 м выбран так, чтобы 40 шариков давали ровно 10 м.
3. Ёлка без гирлянд и без звезды — не празднично: нужна хотя бы одна гирлянда или звезда. Ёлка только со звездой или только с гирляндами проходит.

Контроллер ёлки режет гирлянду сам: длина `min(10 м, 2 × height)`, шаг 0,25 м. На ёлку 2 м получается гирлянда 4 м, и API её принимает. Золото в цветах появляется только при `garlandSize >= 20`.

Удаление ёлки или гирлянды уносит дочерние объекты: на них стоит ownerReference с controller=true.

## Права

ServiceAccount `ball-controller` в `newyear`. Role в том же namespace: get/list/watch/create/update/patch/delete на четыре ресурса и patch/update на `*/status`. Секреты и права вне namespace не выдаются. Под контроллера запускается с `serviceAccountName: ball-controller`, не с default.

Лекционный цикл только читал шарики и писал status. Здесь та же учётка ещё создаёт детей, поэтому в Role есть create и delete.

## Запуск

Нужны Docker или Podman, kind и kubectl. Из этой директории, когда кластер уже есть:

```bash
bash deploy.sh
```

Скрипт собирает образ `newyear-controller:hw7`, загружает его в kind `c06-mesh` и ждёт Deployment. Другой кластер: `CLUSTER=имя bash deploy.sh`.

Примеры:

```bash
kubectl --context kind-c06-mesh apply -f examples/ball.yaml
kubectl --context kind-c06-mesh apply -f examples/garland.yaml
kubectl --context kind-c06-mesh apply -f examples/tree.yaml
kubectl --context kind-c06-mesh -n newyear get balls,stars,garlands,trees
```

Эти манифесты API отклоняет:

```bash
kubectl --context kind-c06-mesh apply -f examples/ball-size-0.yaml
kubectl --context kind-c06-mesh apply -f examples/ball-purple.yaml
kubectl --context kind-c06-mesh apply -f examples/ball-gold-small.yaml
kubectl --context kind-c06-mesh apply -f examples/garland-too-long.yaml
kubectl --context kind-c06-mesh apply -f examples/tree-bare.yaml
```

Проверка прав:

```bash
kubectl --context kind-c06-mesh auth can-i list balls -n newyear \
  --as=system:serviceaccount:newyear:ball-controller
kubectl --context kind-c06-mesh auth can-i list secrets -n newyear \
  --as=system:serviceaccount:newyear:ball-controller
```

Первая команда отвечает `yes`, вторая `no`.

Фотоотчёт прогона: [REPORT.md](REPORT.md).
