# Новогодний API

CRD и контроллер по `СПЕЦИФИКАЦИЯ.md` из материалов семинара. Группа `newyear.example.com/v1`, namespace `newyear`.

Ball в архиве не было: в спецификации он уже работает и дан как образец. CRD лежит в `crd/ball.yaml` и повторяет таблицу оттуда. Контроллер выставляет ему `status.ready`.

## Что делает контроллер

Раз в 2 секунды:

- у каждого Ball и Star без `status.ready` пишет `ready: true`;
- Garland держит ровно `spec.count` шариков. Имя `<гирлянда>-<i>` с нуля, цвет `colors[i % len(colors)]`, лейблы `app=ball` и `newyear.example.com/garland=<имя>`. Лишние с этим лейблом удаляет. В статус пишет `balls` и `ready` (все на месте и все ready);
- Tree создаёт `spec.garlands` гирлянд `<ёлка>-garland-<i>` (count 5, colors red/gold/blue, size = `garlandSize`) и, если `spec.star`, звезду `<ёлка>-star` цвета gold размером `max(10, height/10)`. Лишнее с лейблом `newyear.example.com/tree=<имя>` удаляет.

Дети находятся по этим лейблам. На каждом стоит `ownerReferences` с `controller: true` и `blockOwnerDeletion: true`, поэтому удаление ёлки забирает гирлянды, шарики и звезду. Объект с `deletionTimestamp` контроллер не трогает, чтобы не создавать детей заново, пока сборщик мусора их убирает. Повторный проход ничего не пишет: роль даёт `create` и `delete`, но не `patch` самого объекта, и желаемый spec совпадает с тем, что уже лежит в API.

Золотой шарик меньше 20 см API не принимает, а гирлянда ёлки из примера просит size 8 и цвет gold. Контроллер в этом случае создаёт золотой шарик размером 20. В spec гирлянды size остаётся 8.

## Права

Один ServiceAccount `newyear-controller` и одна Role в `newyear`:

- get, list, watch на balls, stars, garlands, trees;
- create, delete на balls, stars, garlands (ёлку создаёт человек);
- patch и update только на `*/status`.

Секретов и `*` нет.

## Запуск

Нужен kind. Образ собирается локально и загружается в ноду (`imagePullPolicy: IfNotPresent`).

```bash
bash deploy.sh
kubectl apply -f examples/
kubectl -n newyear get garlands
kubectl -n newyear get trees
```

`CLUSTER=имя bash deploy.sh` — если кластер называется иначе. По умолчанию `c06-mesh`.
