# Домашняя работа 6: Istio и инженерия хаоса

Практическое задание со стендом `shop-mesh-stand`. Код сервисов не меняется.
Меняются только заготовки в `shop-mesh-stand/fixes/`.

| Файл | Что делает |
| --- | --- |
| `fixes/01-timeout.yaml` | Таймаут 300 мс на вызов recommendations. Сбой ranker перестаёт занимать слоты shop. |
| `fixes/02-retries.yaml` | До двух повторов `gateway-error` на вызов orders. Закрывает 30% обрывов payments. |
| `fixes/03-outlier-detection.yaml` | Outlier detection каталога (`maxEjectionPercent: 25`) и повторы 5xx на GET. |

Протокол с числами и снимками «Пульта»: [REPORT.md](REPORT.md).
Повторный прогон при уже поднятом стенде: `bash hw/run-experiments.sh` из этой
директории (`6. Istio и инженерия хаоса`). Стенд поднимается так:

```bash
cd shop-mesh-stand
bash scripts/setup.sh
```

На macOS со штатным Bash 3.2 скрипт стенда падает: в `$CLUSTER»` многобайтовое
`»` прилипает к имени переменной. Прогон делался `/opt/homebrew/bin/bash`
версии 5. Кластер — kind `c06-mesh` на Podman (`KIND_EXPERIMENTAL_PROVIDER=podman`).
