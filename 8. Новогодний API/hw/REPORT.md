# Отчёт: новогодний API

Кластер kind `c06-mesh`, контекст `kind-c06-mesh`. Проверка 15 декабря 2026. Полный вывод команд — `report/verify.txt`.

## Что сдано

CRD Ball, Star, Garland, Tree в группе `newyear.example.com/v1`, Role и ServiceAccount `newyear-controller` в namespace `newyear`, контроллер на Python. Примеры из материалов лежат в `examples/` без правок.

Ball в архиве семинара не было. Его CRD написан по таблице спецификации: size 1–100, color red/gold/blue/green/silver, золото только от 20 см, `status.ready` через subresource.

## Сборка примера

`kubectl apply -f examples/`, один проход контроллера.

```
NAME             COUNT   BALLS   READY
garland-1        5       5       true
main-garland-0   5       5       true
main-garland-1   5       5       true
main-garland-2   5       5       true

NAME   HEIGHT   GARLANDS   STAR   READY
main   200      3          true   true
```

Звезда ёлки `main-star`: size 20 (`max(10, 200/10)`), color gold, glow true, ready true. Отдельная звезда `top` — size 25.

Шарики `main-garland-0`: red/blue размером 8, как `garlandSize` ёлки, золотые — 20. У `garland-1` то же самое при size 10: золотые шарики 20, остальные 10. Иначе API отклоняет Ball, и `READY` у гирлянды и ёлки не станет true. В spec гирлянды size не меняется.

Повторный проход не пишет в API: `resourceVersion` шарика `main-garland-0-1` за 6 секунд остался `23931`.

## Удаление

`kubectl -n newyear delete ball main-garland-0-0 --wait`. Нового объекта с этим именем не было, следующий `get` нашёл его через 0.13 с. Это меньше 5 секунд, интервал контроллера 2 с.

`kubectl -n newyear delete tree main --wait`. Через 0.57 с не осталось ни `main-garland-*`, ни `main-star`, ни их шариков. Остались `garland-1` с пятью шариками, `red-1` и `top`. Их контроллер ёлки не создавал, лейбла `newyear.example.com/tree=main` у них нет.

## Права

`kubectl auth can-i --list -n newyear --as=system:serviceaccount:newyear:newyear-controller`:

- balls, stars, garlands — get, list, watch, create, delete;
- trees — get, list, watch;
- у всех четырёх `*/status` — patch, update.

Секретов в списке нет. Строк с `*` на ресурсы нет. `/api/*` и `/healthz` в этом выводе — discovery, его Kubernetes даёт любому аутентифицированному пользователю, в Role этого нет.

## Что API не принимает

- Ball size 10 color gold — «золотой шарик меньше 20 см не бывает»;
- Garland count 40, size 20, spacing 20 — `40 * (20 + 20) = 1600`, «гирлянда не влезает»;
- Tree height 100, garlands 0, star false — «ёлка без гирлянд и без звезды — не празднично».
